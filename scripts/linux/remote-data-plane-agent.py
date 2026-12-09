#!/usr/bin/env python3
"""Remote MINA data-plane agent.

Polls the Control Plane, downloads assigned packages, reconciles desired
instances, starts/stops local runtime workers, and reports health/log tails.
"""
import configparser, json, os, shlex, shutil, signal, ssl, subprocess, sys, time, urllib.error, urllib.request, zipfile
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
BASE = os.environ.get("CONTROL_PLANE_URL", cp.get("control_plane_url", f"http://{cp.get('host','127.0.0.1')}:{cp.get('port','19080')}" )).rstrip("/")
KEY = os.environ.get("MINA_AGENT_KEY") or dp.get("agent_key") or os.environ.get("ADMIN_KEY", cp.get("admin_key", ""))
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

def call(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(BASE + path, data=data, method=method, headers={"X-Admin-Key": KEY, "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30, context=SSL_CONTEXT) as response:
        return response.read()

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

def stop(deployment_id, force=False):
    state = workers.pop(deployment_id, None)
    if not state: return
    for worker in state["processes"]:
        if worker.poll() is None:
            # The runtime starts Java/JCo bridge children. Terminating only
            # the Python parent leaves those children orphaned and the SAP
            # Program ID remains owned after an application stop. Every
            # worker is started in its own process group so the full runtime
            # tree can be cleaned up safely.
            if os.name == "posix":
                try: os.killpg(worker.pid, signal.SIGKILL if force else signal.SIGTERM)
                except ProcessLookupError: pass
            else:
                worker.kill() if force else worker.terminate()
            try: worker.wait(timeout=8)
            except subprocess.TimeoutExpired:
                if os.name == "posix":
                    try: os.killpg(worker.pid, signal.SIGKILL)
                    except ProcessLookupError: pass
                else:
                    worker.kill()
                worker.wait(timeout=5)

def is_raw_python_package(package_dir):
    """Return true for a direct-Python archive exported by Studio.

    The original Control Plane archive has ``application/project.json`` and
    the first Python archive format has ``application/python/project.py``.
    Direct Python archives intentionally contain neither: their executable
    entry point is ``application/main.py``.
    """
    return (package_dir / "application" / "main.py").is_file()

def raw_python_command(package_dir, environment):
    """Build the command for a direct-Python archive.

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
    stop(deployment_id)
    try:
        _start_instances(deployment)
    except Exception:
        stop(deployment_id)
        raise

def _start_instances(deployment):
    deployment_id = deployment["id"]
    package_dir = APP_ROOT / deployment_id
    has_legacy_descriptor = (package_dir / "application" / "project.json").is_file() or (package_dir / "application" / "python" / "project.py").is_file()
    if not has_legacy_descriptor and not is_raw_python_package(package_dir):
        blob = call("GET", f"/api/data-planes/{PLANE}/agent/deployments/{deployment_id}/package")
        if package_dir.exists(): __import__("shutil").rmtree(package_dir)
        safe_zip_extract(blob, package_dir)
    processes = []
    enabled = json.dumps([key for key, value in (deployment.get("starterStates") or {}).items() if value != "STOPPED"])
    workers[deployment_id] = {"processes": processes, "package": package_dir, "generation": deployment.get("runtimeGeneration")}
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

def reconcile(deployments):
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
            ):
                start(deployment)
            if deployment.get("state") in {"STOPPED","UNDEPLOYED"}: stop(deployment["id"], bool(deployment.get("forceStop")))
            report(deployment)
        except Exception as exc:
            report(deployment, str(exc))
        try:
            ship_activity_metrics(deployment)
        except (OSError, ValueError, KeyError) as exc:
            print(f"Activity metrics upload failed for {deployment['id']}: {exc}", file=sys.stderr, flush=True)

def main():
    if not PLANE or not KEY: raise SystemExit("Set [data-plane] id and [control-plane] admin_key in the INI")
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
        for deployment_id in list(workers):
            stop(deployment_id)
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
    except KeyboardInterrupt: [stop(key) for key in list(workers)]
