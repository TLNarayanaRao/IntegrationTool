#!/usr/bin/env python3
"""Remote MINA data-plane agent.

Polls the Control Plane, downloads assigned packages, reconciles desired
instances, starts/stops local runtime workers, and reports health/log tails.
"""
import configparser, errno, hashlib, hmac, json, os, shlex, shutil, signal, ssl, subprocess, sys, time, urllib.error, urllib.request, zipfile
from pathlib import Path

try:
    import fcntl
except ImportError:  # The remote agent runs on Linux; keep source importable elsewhere.
    fcntl = None

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
from administrator.app.activity_metric_wire import MAX_BATCHES_PER_LOG, read_batch
from administrator.app.compat import worker_environment
from administrator.app.deployment_health import check_workers, prepare_worker_heartbeat

CONFIG = Path(os.environ.get("MINA_CONFIG_FILE", HERE / "mina-control-plane.ini"))
cfg = configparser.ConfigParser(interpolation=None); cfg.read(CONFIG, encoding='utf-8-sig')
TEAM_MAPPING = dict(cfg["data-teams"]) if "data-teams" in cfg else {}
cp = cfg["control-plane"]; dp = cfg["data-plane"]; runtime_cfg = cfg["runtime"] if "runtime" in cfg else {}
setup_cfg = cfg["setup"] if "setup" in cfg else {}
def _enabled(value):
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}

BASE = os.environ.get("CONTROL_PLANE_URL", cp.get("control_plane_url", f"https://{cp.get('host','127.0.0.1')}:{cp.get('port','19080')}" )).rstrip("/")
# Plain HTTP exposes the agent key and package secrets on the network. It is
# refused unless explicitly allowed (--allow-insecure-http, the
# MINA_ALLOW_INSECURE_HTTP=1 variable, or allow_insecure_http=true in the INI).
ALLOW_INSECURE_HTTP = _enabled(os.environ.get("MINA_ALLOW_INSECURE_HTTP")) or _enabled(cp.get("allow_insecure_http"))
# The data-plane agent authenticates with its own agent key. Falling back to
# the Technology Team admin key is a legacy migration path only; it must be
# enabled explicitly here and on the Control Plane
# (MINA_ADMIN_ALLOW_ADMIN_KEY_FOR_AGENTS=1).
ALLOW_ADMIN_KEY = _enabled(os.environ.get("MINA_AGENT_ALLOW_ADMIN_KEY")) or _enabled(dp.get("allow_admin_key"))
AGENT_KEY = os.environ.get("MINA_AGENT_KEY") or dp.get("agent_key") or ""
KEY = AGENT_KEY or (os.environ.get("ADMIN_KEY", cp.get("admin_key", "")) if ALLOW_ADMIN_KEY else "")
SSL_CONTEXT = ssl.create_default_context(cafile=cp.get('ca_bundle') or None)
PLANE = os.environ.get("DATA_PLANE_ID", dp.get("id", "")); NAMESPACE = os.environ.get("DATA_PLANE_NAMESPACE", dp.get("namespace", "default"))
INTERVAL = int(os.environ.get("HEARTBEAT_SECONDS", dp.get("heartbeat_seconds", "30")))
CAPACITY = int(os.environ.get("AVAILABLE_CAPACITY", dp.get("available_capacity", "20")))
VERSION = os.environ.get("AGENT_VERSION", dp.get("agent_version", "1.0.0"))
INSTALL_ROOT = Path(os.environ.get("MINA_INSTALL_ROOT", setup_cfg.get("install_root", str(HERE.parent.parent)))).expanduser()
ROOT = Path(os.environ.get("MINA_AGENT_ROOT", str(INSTALL_ROOT / "agent" / PLANE)))
APP_ROOT = ROOT / "applications"; LOG_ROOT = ROOT / "logs"; APP_ROOT.mkdir(parents=True, exist_ok=True); LOG_ROOT.mkdir(parents=True, exist_ok=True)
COMMAND = os.environ.get("MINA_RUNTIME_COMMAND", cp.get("runtime_command", ""))
# Generated Python archives keep their application source isolated below the
# agent directory.  Native SAP/JMS/JDBC activities still share one platform
# Java bridge, which lives beside ``runtime`` at the MINA installation root.
# Preserve an explicit operator override, but otherwise make that shared
# bridge discoverable by every worker the agent starts.
DEFAULT_JAVA_BRIDGE_HOME = INSTALL_ROOT / "java-bridge" / "build"
DEFAULT_DRIVER_HOME = INSTALL_ROOT / "drivers"
workers = {}
_cpu_sample = None

# Telemetry must never compete with the runtime for memory.  Runtime logs can
# grow indefinitely, so do not use Path.read_text() and then slice the result:
# that still reads the complete file into memory.
MAX_TELEMETRY_LOGS = 8
MAX_TELEMETRY_LOG_BYTES = 256 * 1024
MAX_REPORT_LOG_BYTES = 128 * 1024

def tail_log_lines(path, line_count, byte_limit):
    """Return a bounded UTF-8 tail of a log without loading its full contents."""
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - byte_limit))
            payload = handle.read(byte_limit)
    except OSError:
        return []
    # A partial first line is expected when reading from the middle of a file.
    return payload.decode("utf-8", errors="replace").splitlines()[-line_count:]

def acquire_agent_lock():
    """Allow only one reconciliation agent for a data plane on this host."""
    if fcntl is None:
        return None
    ROOT.mkdir(parents=True, exist_ok=True)
    handle = (ROOT / ".data-plane-agent.lock").open("a+", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        raise SystemExit(f"A data-plane agent is already running for {PLANE}; stop it before starting another one.")
    handle.seek(0); handle.truncate(); handle.write(str(os.getpid())); handle.flush()
    return handle

def call_response(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(BASE + path, data=data, method=method, headers={"X-Control-Plane-Key": KEY, "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30, context=SSL_CONTEXT) as response:
        return response.read(), response.headers

def call(method, path, body=None):
    return call_response(method, path, body)[0]

def download_package(deployment_id):
    """Download a deployment package and verify the digest the Control Plane sent."""
    blob, headers = call_response("GET", f"/api/data-planes/{PLANE}/agent/deployments/{deployment_id}/package")
    digest = (headers.get("x-mina-package-sha256") or "").strip().lower()
    if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
        raise RuntimeError("The Control Plane did not send a valid package digest")
    if not hmac.compare_digest(hashlib.sha256(blob).hexdigest(), digest):
        raise RuntimeError("Deployment package digest mismatch")
    return blob

def check_transport(argv=None):
    """Refuse plain HTTP and admin-key fallback unless explicitly allowed."""
    arguments = sys.argv[1:] if argv is None else argv
    insecure_allowed = ALLOW_INSECURE_HTTP or "--allow-insecure-http" in arguments
    admin_key_allowed = ALLOW_ADMIN_KEY or "--allow-admin-key" in arguments
    scheme = BASE.split("://", 1)[0].lower() if "://" in BASE else ""
    if scheme not in {"http", "https"}:
        raise SystemExit(f"control_plane_url must start with https:// (got {BASE!r})")
    if scheme == "http" and not insecure_allowed:
        raise SystemExit("Refusing to send the agent key over plain HTTP. Use an https:// control_plane_url, "
                         "or pass --allow-insecure-http (MINA_ALLOW_INSECURE_HTTP=1) for an isolated test network.")
    key = AGENT_KEY or (os.environ.get("ADMIN_KEY", cp.get("admin_key", "")) if admin_key_allowed else "")
    if not AGENT_KEY and key:
        print("WARNING: authenticating with the Technology admin key (legacy). Issue a data-plane agent key and set [data-plane] agent_key.",
              file=sys.stderr, flush=True)
    return key

def json_call(method, path, body=None): return json.loads(call(method, path, body).decode())

def system_telemetry():
    """Collect Linux host capacity without requiring a third-party package."""
    global _cpu_sample
    memory = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, value = line.split(":", 1); memory[key] = int(value.strip().split()[0]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    cpu_percent = None
    try:
        values = [int(value) for value in Path("/proc/stat").read_text().splitlines()[0].split()[1:]]
        total_ticks, idle_ticks = sum(values), values[3] + (values[4] if len(values) > 4 else 0)
        if _cpu_sample:
            total_delta, idle_delta = total_ticks - _cpu_sample[0], idle_ticks - _cpu_sample[1]
            if total_delta > 0: cpu_percent = round((1 - idle_delta / total_delta) * 100, 2)
        _cpu_sample = (total_ticks, idle_ticks)
    except (OSError, ValueError, IndexError):
        pass
    total = memory.get("MemTotal", 0); available = memory.get("MemAvailable", memory.get("MemFree", 0)); used = max(0, total - available)
    disk = shutil.disk_usage(ROOT)
    try: load = round(os.getloadavg()[0], 2)
    except (AttributeError, OSError): load = None
    return {"cpuPercent": cpu_percent, "memoryPercent": round(used * 100 / total, 2) if total else None, "memoryUsedBytes": used, "memoryAvailableBytes": available, "memoryTotalBytes": total, "diskPercent": round((disk.used * 100 / disk.total), 2) if disk.total else None, "diskFreeBytes": disk.free, "loadAverage": load, "processCount": sum(1 for state in workers.values() for process in state["processes"] if process.poll() is None)}

def execution_telemetry():
    """Summarize runtime JSON logs for project, task, and activity observability."""
    tasks, activities = {}, {}
    try:
        logs = sorted(LOG_ROOT.glob("*.log"), key=lambda log: log.stat().st_mtime, reverse=True)[:MAX_TELEMETRY_LOGS]
    except OSError:
        logs = []
    for log in logs:
        lines = tail_log_lines(log, 4000, MAX_TELEMETRY_LOG_BYTES)
        for line in lines:
            try: event = json.loads(line)
            except (json.JSONDecodeError, TypeError): continue
            if event.get("kind") != "activity": continue
            task_name = str(event.get("taskId") or "runtime"); activity_name = str(event.get("activityName") or event.get("activityType") or "activity")
            message = str(event.get("message") or "").lower(); failed = "failed" in message; completed = "completed" in message
            for name, target in ((task_name, tasks), (activity_name, activities)):
                bucket = target.setdefault(name, {"total": 0, "completed": 0, "failed": 0})
                if completed or failed: bucket["total"] += 1
                if completed: bucket["completed"] += 1
                if failed: bucket["failed"] += 1
    values = lambda source: [{"name": name, **counts} for name, counts in sorted(source.items(), key=lambda item: -item[1]["total"])[:12]]
    return {"tasks": values(tasks), "activities": values(activities)}

def heartbeat():
    system = system_telemetry()
    return json_call("POST", f"/api/data-planes/{PLANE}/heartbeat", {"agentVersion": VERSION, "availableCapacity": CAPACITY, **system, "telemetry": {"system": system, "execution": execution_telemetry()}})

def safe_zip_extract(blob, destination):
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(__import__("io").BytesIO(blob)) as archive:
        for member in archive.infolist():
            target = (destination / member.filename).resolve()
            if destination.resolve() not in target.parents and target != destination.resolve(): raise RuntimeError("Unsafe package path")
        archive.extractall(destination)

STOP_GRACE_SECONDS = 8.0

def signal_worker(worker, force=False):
    # The runtime starts Java/JCo bridge children. Terminating only
    # the Python parent leaves those children orphaned and the SAP
    # Program ID remains owned after an application stop. Every
    # worker is started in its own process group so the full runtime
    # tree can be cleaned up safely.
    try:
        if os.name == "posix":
            os.killpg(worker.pid, signal.SIGKILL if force else signal.SIGTERM)
        else:
            worker.kill() if force else worker.terminate()
    except (ProcessLookupError, OSError):
        pass

def stop_processes(processes, force=False):
    """Signal every worker first, then wait once for all of them.

    Stopping one worker at a time took up to 13 s each, so the setup script's
    30 s stop wait failed with a few workers; a worker that ignored SIGKILL
    also raised and left the remaining workers running."""
    running = [worker for worker in processes if worker.poll() is None]
    for worker in running:
        signal_worker(worker, force)
    deadline = time.monotonic() + STOP_GRACE_SECONDS
    for worker in running:
        try: worker.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            signal_worker(worker, True)
    deadline = time.monotonic() + 5
    for worker in running:
        try: worker.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            print(f"Runtime worker {worker.pid} did not exit after SIGKILL", file=sys.stderr, flush=True)

def stop(deployment_id, force=False):
    state = workers.pop(deployment_id, None)
    if not state: return
    stop_processes(state["processes"], force)

def stop_all():
    processes = [worker for deployment_id in list(workers) for worker in workers.pop(deployment_id)["processes"]]
    stop_processes(processes)

def is_raw_python_package(package_dir):
    """Return true for an Engine Python archive exported by Studio.

    The original Control Plane archive has ``application/project.json`` and
    the first Python archive format has ``application/python/project.py``.
    Engine Python archives use a bundled runtime. Their executable
    entry point is ``application/main.py``.
    """
    return (package_dir / "application" / "main.py").is_file()

def raw_python_command(package_dir, environment):
    """Build the command for an Engine Python archive.

    Prefer the runtime virtual environment beside the agent root so the
    generated application gets the same connector dependencies as a normal
    deployment.  An explicit MINA_PYTHON_EXECUTABLE remains available for
    installations that keep their runtime elsewhere.
    """
    runtime_python = INSTALL_ROOT / "runtime" / ".venv" / "bin" / "python"
    executable = os.environ.get("MINA_PYTHON_EXECUTABLE") or (str(runtime_python) if runtime_python.is_file() else sys.executable)
    return [executable, "-m", "application.main", "--environment", str(environment)]

def start(deployment):
    deployment_id = deployment["id"]
    # Download (the only Control Plane call) before stopping anything: a
    # network or Control Plane failure must leave the current workers running.
    blob = package_update(deployment)
    stop(deployment_id)
    try:
        if blob is not None:
            install_package(deployment, blob)
        _start_instances(deployment)
    except Exception:
        stop(deployment_id)
        raise

def package_update(deployment):
    """Return the package to install, or None when the staged copy is current."""
    deployment_id = deployment["id"]
    package_dir = APP_ROOT / deployment_id
    has_legacy_descriptor = (package_dir / "application" / "project.json").is_file() or (package_dir / "application" / "python" / "project.py").is_file()
    expected_revision = deployment.get("packageRevision")
    marker = APP_ROOT / f".{deployment_id}.package-revision"
    try:
        installed_revision = marker.read_text(encoding="utf-8").strip()
    except OSError:
        installed_revision = None
    # Download again when the Control Plane reports a different package
    # revision (re-uploaded package or edited environment profile). Older
    # Control Planes send no revision; then keep an already staged package.
    stale = bool(expected_revision) and installed_revision != expected_revision
    if stale or (not has_legacy_descriptor and not is_raw_python_package(package_dir)):
        return download_package(deployment_id)
    return None

def install_package(deployment, blob):
    """Extract into a staging directory and swap it in only when complete, so
    an interrupted extraction (full disk, crash) is never started later."""
    deployment_id = deployment["id"]
    package_dir = APP_ROOT / deployment_id
    staging = APP_ROOT / f".{deployment_id}.staging"
    marker = APP_ROOT / f".{deployment_id}.package-revision"
    if staging.exists(): shutil.rmtree(staging)
    marker.unlink(missing_ok=True)
    try:
        safe_zip_extract(blob, staging)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    if package_dir.exists(): shutil.rmtree(package_dir)
    staging.rename(package_dir)
    if deployment.get("packageRevision"):
        marker.write_text(str(deployment["packageRevision"]), encoding="utf-8")

def _start_instances(deployment):
    deployment_id = deployment["id"]
    package_dir = APP_ROOT / deployment_id
    expected_revision = deployment.get("packageRevision")
    processes = []
    enabled = json.dumps([key for key, value in (deployment.get("starterStates") or {}).items() if value != "STOPPED"])
    workers[deployment_id] = {"processes": processes, "package": package_dir, "generation": deployment.get("runtimeGeneration"),
                              "packageRevision": expected_revision}
    for ordinal in range(int(deployment.get("desiredInstances", 1))):
        instance_id = f"{deployment_id[:8]}-{ordinal + 1}"; log = LOG_ROOT / f"{instance_id}.log"
        environment = deployment.get("environment", "local")
        if is_raw_python_package(package_dir):
            command_parts = raw_python_command(package_dir, environment)
        elif COMMAND:
            command = COMMAND.replace("{application}", str(package_dir / "application")).replace("{package}", str(package_dir)).replace("{environment}", str(environment)).replace("{deployment_id}", deployment_id).replace("{instance_id}", instance_id)
            command_parts = shlex.split(command)
        else:
            command_parts = [str(INSTALL_ROOT / "runtime/mina-runtime"), "--application", str(package_dir / "application"), "--environment", str(environment)]
        env = worker_environment(); env.update({"MINA_DEPLOYMENT_ID": deployment_id, "MINA_INSTANCE_ID": instance_id, "MINA_ENVIRONMENT": deployment.get("environment", "local"), "MINA_ENABLED_STARTERS": enabled, "PYTHONUNBUFFERED": "1"})
        if not env.get("MINA_JAVA_BRIDGE_HOME") and DEFAULT_JAVA_BRIDGE_HOME.is_dir():
            env["MINA_JAVA_BRIDGE_HOME"] = str(DEFAULT_JAVA_BRIDGE_HOME)
        if not env.get("MINA_DRIVER_HOME") and DEFAULT_DRIVER_HOME.is_dir():
            env["MINA_DRIVER_HOME"] = str(DEFAULT_DRIVER_HOME)
        env.update({str(k): str(v) for k, v in (deployment.get("secrets") or {}).items()})
        env.update(prepare_worker_heartbeat(log))
        # Older exported archives still consume the original launch contract.
        for key in ('DEPLOYMENT_ID', 'INSTANCE_ID', 'ENVIRONMENT', 'ENABLED_STARTERS'):
            env['FABRIC_' + key] = env['MINA_' + key]
        handle = log.open("ab")
        try:
            process = subprocess.Popen(
                command_parts, cwd=package_dir, env=env,
                stdout=handle, stderr=subprocess.STDOUT,
                start_new_session=(os.name == "posix"),
            )
        finally:
            # The child owns the duplicated descriptor; the agent must not
            # keep every worker log file open for its entire lifetime.
            handle.close()
        processes.append(process)

def report(deployment, error=None):
    state = workers.get(deployment["id"]); instances=[]; logs=[]; checks=[]
    if state:
        for index, process in enumerate(state["processes"], 1):
            code = process.poll(); alive = code is None; instance_id=f"{deployment['id'][:8]}-{index}"; log=LOG_ROOT / f"{instance_id}.log"
            if not alive and error is None:
                error = f"Remote runtime instance {instance_id} exited with status {code}"
            checks.append((instance_id, alive, log))
            usage = {}
            if alive:
                try:
                    from administrator.app.worker_process import process_usage, psutil
                    usage = process_usage(psutil.Process(process.pid), threads=True, thread_limit=16)
                except (ImportError, OSError, ValueError):
                    pass
                except psutil.Error:
                    pass
            instances.append({"id":instance_id,"ordinal":index,"pid":process.pid,"state":"RUNNING" if alive else "FAILED", **usage})
            logs.append({"instanceId":instance_id,"lines":tail_log_lines(log, 200, MAX_REPORT_LOG_BYTES)})
    health = check_workers(checks) if state else {"status":"PENDING", "message":"Remote runtime pending"}
    desired = ("FAILED" if health["status"] == "UNHEALTHY" else "RUNNING") if state else deployment.get("state", "DEPLOYED")
    if error: desired="FAILED"
    json_call("POST", f"/api/data-planes/{PLANE}/agent/deployments/{deployment['id']}/report", {"state":desired,"runtimeGeneration":deployment.get("runtimeGeneration"),"instances":instances,"message":error or health["message"],"lastError":error,"health":health,"logs":logs})

def ship_activity_metrics(deployment):
    cursors = deployment.get('activityMetricOffsets')
    if cursors is None:
        return
    deployment_id = deployment['id']
    endpoint = f'/api/data-planes/{PLANE}/agent/deployments/{deployment_id}/activity-metrics'
    for path in LOG_ROOT.glob(f'{deployment_id[:8]}-*.log'):
        for _ in range(MAX_BATCHES_PER_LOG):
            batch = read_batch(path, path.stem, cursors)
            if batch is None:
                break
            cursors[batch['source']] = json_call('POST', endpoint, batch)['offset']

def is_transient(exc):
    """Control Plane, network or full-disk problems are not application failures.

    Reporting them as FAILED turned a Control Plane restart during a package
    download into a permanently FAILED deployment that was never retried."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code >= 500 or exc.code in (408, 429)
    if isinstance(exc, OSError) and getattr(exc, "errno", None) == errno.ENOSPC:
        return True
    return isinstance(exc, (urllib.error.URLError, TimeoutError, ConnectionError))

def report_transient(deployment, exc):
    """Note the problem in health without changing the deployment state."""
    message = f"Agent reconciliation error (will retry): {type(exc).__name__}: {exc}"[:2000]
    json_call("POST", f"/api/data-planes/{PLANE}/agent/deployments/{deployment['id']}/report",
              {"message": message, "runtimeGeneration": deployment.get("runtimeGeneration"),
               "health": {"status": "DEGRADED", "message": message, "source": "agent-reconcile"}})

def reconcile(deployments):
    # The listing decides which workers live. A body that is not a list of
    # identified deployments (proxy page, error object) must never be read as
    # "nothing is assigned" and stop every workload.
    if not isinstance(deployments, list) or not all(
            isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"] for item in deployments):
        raise ValueError("The Control Plane returned an invalid desired-state listing; keeping current workloads")
    wanted={item["id"]:item for item in deployments}
    for deployment_id in list(workers):
        desired = wanted.get(deployment_id, {})
        if not desired or desired.get("state") in {"STOPPED", "UNDEPLOYED"}:
            stop(deployment_id, bool(desired.get("forceStop")))
    for deployment in deployments:
        try:
            state = workers.get(deployment["id"])
            if deployment.get("state") == "RUNNING" and (
                not state or state["generation"] != deployment.get("runtimeGeneration")
                or state.get("packageRevision") != deployment.get("packageRevision")
            ):
                start(deployment)
            if deployment.get("state") in {"STOPPED","UNDEPLOYED"}: stop(deployment["id"], bool(deployment.get("forceStop")))
            report(deployment)
        except Exception as exc:
            if is_transient(exc):
                report_transient(deployment, exc)
            else:
                report(deployment, str(exc))
        try:
            ship_activity_metrics(deployment)
        except (OSError, ValueError, KeyError) as exc:
            print(f"Activity metrics upload failed for {deployment['id']}: {exc}", file=sys.stderr, flush=True)

def main():
    global KEY
    KEY = check_transport()
    if not PLANE or not KEY: raise SystemExit("Set [data-plane] id and [data-plane] agent_key (issued when the data plane is registered) in the INI")
    agent_lock = acquire_agent_lock()
    stopping = False

    # Runtime workers are started in their own process groups.  Without an
    # explicit signal handler, stopping the agent can orphan a Python worker
    # and its Java bridge; an orphaned SAP bridge retains the Program ID lock.
    def shutdown(_signum, _frame):
        nonlocal stopping
        if stopping:
            return
        stopping = True
        print("Remote data-plane agent stopping; terminating managed runtime workers.", flush=True)
        stop_all()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    print(f"Remote data-plane agent started: {PLANE}/{NAMESPACE} -> {BASE}; data teams: {', '.join(TEAM_MAPPING.values()) or 'all assigned teams'}", flush=True)
    while True:
        stage = "heartbeat"
        try:
            heartbeat()
            stage = "deployment polling"
            deployments = json_call("GET", f"/api/data-planes/{PLANE}/agent/deployments")
            stage = "deployment reconciliation"
            reconcile(deployments)
        except Exception as exc:
            # Some network exceptions have an empty str(), which previously
            # produced an unhelpful "agent cycle failed:" line. Include the
            # exception class and repr so operators can act on the cause.
            print(f"agent cycle failed during {stage} [{type(exc).__name__}]: {exc!r}", file=sys.stderr, flush=True)
        time.sleep(INTERVAL)

if __name__ == "__main__":
    try: main()
    except KeyboardInterrupt: stop_all()
