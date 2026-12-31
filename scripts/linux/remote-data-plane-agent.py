#!/usr/bin/env python3
"""Remote MINA data-plane agent.

Polls the Control Plane, downloads assigned packages, reconciles desired
instances, starts/stops local runtime workers, and reports health/log tails.
"""
import configparser, errno, hashlib, hmac, http.client, json, os, shlex, shutil, signal, ssl, subprocess, sys, time, urllib.error, urllib.request, zipfile
from datetime import datetime, timezone
from pathlib import Path

try:
    import fcntl
except ImportError:  # The remote agent runs on Linux; keep source importable elsewhere.
    fcntl = None

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
from administrator.app.activity_metric_wire import MAX_BATCHES_PER_LOG, read_batch
from administrator.app import api_policy_wire
from administrator.app.compat import worker_environment
from administrator.app.deployment_health import check_workers, prepare_worker_heartbeat, worker_phase
from administrator.app import worker_shutdown
from administrator.app import live_starters, log_files
from administrator.app.linux_agent_ops import LinuxAgentOps
# Imported once here: an import that a stop signal interrupts inside a report lost the signal.
try:
    from administrator.app.worker_process import process_usage, psutil
except ImportError:
    process_usage = psutil = None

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
API_ROOT = ROOT / "api-management"  # per deployment: api-policy.json (when configured) and api-usage/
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

# A worker that exits is restarted with exponential backoff (2, 4, 8 ... s, at
# most MAX_RESTART_DELAY_SECONDS), like the Python agent. After
# MAX_CRASH_RESTARTS consecutive crashes the deployment is reported FAILED and
# that generation is not started again; an operator start (new generation or
# package) gets a new budget. A worker that ran STABLE_WORKER_SECONDS resets it.
try:
    MAX_CRASH_RESTARTS = max(1, int(os.environ.get("MINA_AGENT_MAX_RESTARTS", dp.get("max_restarts", "5")) or 5))
except ValueError:
    MAX_CRASH_RESTARTS = 5
MAX_RESTART_DELAY_SECONDS = 300
STABLE_WORKER_SECONDS = 300
crashes = {}      # deployment id -> consecutive crashes
restart_at = {}   # deployment id -> monotonic time of the scheduled restart
gave_up = {}      # deployment id -> ((generation, package revision), message)
_monotonic = time.monotonic

# Telemetry must never compete with the runtime for memory.  Runtime logs can
# grow indefinitely, so do not use Path.read_text() and then slice the result:
# that still reads the complete file into memory.
MAX_TELEMETRY_LOGS = 8
MAX_TELEMETRY_LOG_BYTES = 256 * 1024
MAX_REPORT_LOG_BYTES = 128 * 1024
STATUS_ROOT, MAX_STATUS_BYTES = ROOT / "status", 1024 * 1024
# Worker logs keep their name across restarts; keep one previous log, as the
# Python agent does, instead of appending to the same file forever.
try:
    MAX_WORKER_LOG_BYTES = max(1, int(os.environ.get("MINA_AGENT_MAX_LOG_MB", dp.get("max_log_mb", "50")) or 50)) * 1024 * 1024
except ValueError:
    MAX_WORKER_LOG_BYTES = 50 * 1024 * 1024


def rotate_worker_log(path):
    try:
        if path.stat().st_size > MAX_WORKER_LOG_BYTES:
            path.replace(path.with_name(path.name + ".1"))
    except FileNotFoundError:
        pass
    except OSError as exc:
        print(f"Could not rotate {path.name}: {exc}", file=sys.stderr, flush=True)

def prepare_worker_logs(log, runtime_logging, application_dir):
    """Apply the deployment's log limits (Control Plane: log file size in MB, files kept).

    Returns the stdout/stderr capture file and the worker's log environment. An
    engine that rotates its own log writes <instance>.log and stdout goes to
    <instance>.stdout; older engines write stdout to the log, rotated here at start.
    Without limits (an older Control Plane) the previous behaviour stays."""
    limits = log_files.normalize(runtime_logging)
    if limits is None:
        rotate_worker_log(log)
        return log, {}
    engine = log_files.engine_rotates(application_dir)
    size = log_files.max_bytes(limits)
    try:
        log_files.rotate_at_start(log, size, limits["maxFiles"])
        if engine:
            log_files.rotate_at_start(log_files.console_path(log), size, 2)
    except OSError as error:
        print(f"Could not rotate {log}: {error}", file=sys.stderr)
    if not engine:
        return log, {}
    return log_files.console_path(log), log_files.engine_environment(log, limits)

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
    # Split on "\n" only: splitlines() also splits on U+2028/U+0085 that JSON
    # records keep inside logged values, so a value could pose as a record.
    text = payload.decode("utf-8", errors="replace")
    return [line.removesuffix("\r") for line in text.removesuffix("\n").split("\n")][-line_count:] if text else []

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

def _is_shell(pid):
    try:
        return Path(f"/proc/{int(pid)}/comm").read_text(encoding="utf-8", errors="replace").strip() in worker_shutdown.SHELLS
    except (OSError, TypeError, ValueError):
        return False

def signal_worker(worker, force=False):
    """SIGTERM (drain) to the worker or SIGKILL to its process group; whether it was sent.

    The runtime starts Java/JCo bridge children and external commands. A running
    job still needs them, so SIGTERM goes to the worker only ("leader") and what
    is left of its group is ended after the worker (WorkerStop.sweep): an orphaned
    bridge keeps the SAP Program ID. A shell does not pass signals on, so a
    worker started by one gets SIGTERM for the whole group."""
    try:
        if os.name == "posix" and not force and not _is_shell(worker.pid):
            os.kill(worker.pid, signal.SIGTERM)
            return "leader"
        if os.name == "posix":
            os.killpg(worker.pid, signal.SIGKILL if force else signal.SIGTERM)
        else:
            worker.kill() if force else worker.terminate()
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return True

class AgentWorkerStop(worker_shutdown.WorkerStop):
    """A worker stop whose signals go through signal_worker."""
    def interrupt(self):
        self.snapshot()
        sent = signal_worker(self.process, False)
        self.asked = sent == "leader"  # sweep() ends the rest of the group later
        return sent is not False
    def kill(self):
        self.forced = True
        signal_worker(self.process, True)

def stop_many(requests):
    """Stop the workers of several deployments ({id: force}) in parallel.

    Workers drain on SIGTERM: in-flight jobs get MINA_SHUTDOWN_GRACE_SECONDS
    (default 30) to finish; the group is killed after that grace period plus a
    margin (administrator/app/worker_shutdown.py). This used to send SIGKILL
    after 8 s. A worker that ignores SIGKILL is reported, never raised."""
    graceful, forced = [], []
    for deployment_id, force in requests.items():
        state = workers.pop(deployment_id, None)
        if state:
            (forced if force else graceful).extend(AgentWorkerStop(worker, state.get("grace")) for worker in state["processes"])
    launch["draining"] += 1
    try:
        for stuck in worker_shutdown.stop_workers(forced, True) + worker_shutdown.stop_workers(graceful):
            print(f"Runtime worker {stuck.pid} did not exit after SIGKILL", file=sys.stderr, flush=True)
    finally:
        launch["draining"] -= 1
    if requests:
        record_workers()
    if launch["exit"] and not launch["draining"]:
        raise SystemExit(0)  # the agent was asked to stop while it waited for these workers

# Workers run in their own sessions, so they outlive an agent that is killed
# (SIGKILL, OOM, host tooling) or crashes. A restarted agent did not know them
# and started a second set beside them: duplicate consumers, a busy HTTP port
# and a second SAP Program ID registration. Their pids (with the process start
# time, so a reused pid is never signalled) are recorded here and stopped when
# the next agent process starts.
WORKERS_FILE = ROOT / "workers.json"

def _process_start(pid):
    """Start time of a running process (clock ticks since boot), or None."""
    try:
        stat = Path(f"/proc/{int(pid)}/stat").read_text(encoding="ascii", errors="replace")
        return int(stat.rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError, TypeError):
        return None

class RecordedWorker:
    """A worker started by an earlier agent process (pid and start time)."""
    def __init__(self, pid, start):
        self.pid, self.start, self.returncode = int(pid), start, None
    def poll(self):
        if self.returncode is None and _process_start(self.pid) != self.start:
            self.returncode = 0  # exited (or the pid now belongs to another process)
        return self.returncode
    def _signal(self, number):
        if self.poll() is None:
            try: os.kill(self.pid, number)
            except OSError: pass
    def terminate(self):
        self._signal(signal.SIGTERM)
    def kill(self):
        self._signal(getattr(signal, "SIGKILL", signal.SIGTERM))

def record_workers():
    """Persist the pids of the running workers (see WORKERS_FILE)."""
    rows = {}
    for deployment_id, state in workers.items():
        for process in state.get("processes", []):
            start = _process_start(getattr(process, "pid", None))
            if start is not None:
                rows.setdefault(deployment_id, []).append({"pid": process.pid, "start": start, "grace": state.get("grace")})
    try:
        temporary = WORKERS_FILE.with_suffix(".tmp")
        temporary.write_text(json.dumps(rows), encoding="utf-8")
        temporary.replace(WORKERS_FILE)
    except OSError as exc:
        print(f"Could not record runtime worker pids: {exc}", file=sys.stderr, flush=True)

def stop_recorded_orphans():
    """Stop workers left running by an earlier agent process; return how many."""
    try:
        rows = json.loads(WORKERS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    stops = []
    for deployment_id, entries in (rows.items() if isinstance(rows, dict) else ()):
        for entry in entries if isinstance(entries, list) else ():
            try:
                orphan = RecordedWorker(entry["pid"], entry["start"])
            except (KeyError, TypeError, ValueError):
                continue
            if entry["start"] is not None and orphan.poll() is None and orphan.pid not in tracked_pids():
                print(f"Stopping orphaned runtime worker {orphan.pid} of {deployment_id} left by an earlier agent", flush=True)
                stops.append(AgentWorkerStop(orphan, entry.get("grace")))
    for stuck in worker_shutdown.stop_workers(stops):
        print(f"Runtime worker {stuck.pid} did not exit after SIGKILL", file=sys.stderr, flush=True)
    record_workers()
    return len(stops)

def tracked_pids():
    return {getattr(process, "pid", None) for state in workers.values() for process in state.get("processes", [])}

def stop(deployment_id, force=False):
    stop_many({deployment_id: force})

def stop_all():
    stop_many({deployment_id: False for deployment_id in list(workers)})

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
    if blob is not None:
        try:
            stage_package(deployment, blob)
        except Exception as exc:
            if not is_transient(exc):  # a damaged package; a full disk keeps the current workers running
                stop(deployment_id)
            raise
    stop(deployment_id)
    try:
        if blob is not None:
            install_package(deployment)
        _start_instances(deployment)
    except Exception:
        stop(deployment_id)
        raise
    record_workers()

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

def stage_package(deployment, blob):
    """Extract beside the installed package, while its workers still run."""
    staging = APP_ROOT / f".{deployment['id']}.staging"
    if staging.exists(): shutil.rmtree(staging)
    try:
        safe_zip_extract(blob, staging)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

def install_package(deployment):
    """Swap in the completely extracted package, so an interrupted extraction
    (full disk, crash) is never started later."""
    deployment_id = deployment["id"]
    package_dir = APP_ROOT / deployment_id
    staging = APP_ROOT / f".{deployment_id}.staging"
    marker = APP_ROOT / f".{deployment_id}.package-revision"
    marker.unlink(missing_ok=True)
    if package_dir.exists(): shutil.rmtree(package_dir)
    staging.rename(package_dir)
    if deployment.get("packageRevision"):
        marker.write_text(str(deployment["packageRevision"]), encoding="utf-8")

# A stop signal between starting a worker and listing it would leave that worker
# running without an agent; the signal handler waits for the end of this step.
launch = {"active": False, "signal": None, "draining": 0, "exit": False}

def application_variables(deployment, instance_id):
    """The environment of the application, for its workers and for a single job."""
    env = worker_environment()
    env.update({"MINA_DEPLOYMENT_ID": deployment["id"], "MINA_INSTANCE_ID": instance_id, "MINA_ENVIRONMENT": deployment.get("environment", "local"), "PYTHONUNBUFFERED": "1"})
    if not env.get("MINA_JAVA_BRIDGE_HOME") and DEFAULT_JAVA_BRIDGE_HOME.is_dir():
        env["MINA_JAVA_BRIDGE_HOME"] = str(DEFAULT_JAVA_BRIDGE_HOME)
    if not env.get("MINA_DRIVER_HOME") and DEFAULT_DRIVER_HOME.is_dir():
        env["MINA_DRIVER_HOME"] = str(DEFAULT_DRIVER_HOME)
    env.update({str(k): str(v) for k, v in (deployment.get("secrets") or {}).items()})
    # Older exported archives still consume the original launch contract.
    for key in ('DEPLOYMENT_ID', 'INSTANCE_ID', 'ENVIRONMENT'):
        env['FABRIC_' + key] = env['MINA_' + key]
    return env

def _start_instances(deployment):
    deployment_id = deployment["id"]
    package_dir = APP_ROOT / deployment_id
    expected_revision = deployment.get("packageRevision")
    processes = []
    starters = live_starters.enabled_of(deployment.get("starterStates"))
    enabled = json.dumps(starters)
    workers[deployment_id] = {"processes": processes, "package": package_dir, "generation": live_starters.base_generation(deployment), "starters": starters,
                              "packageRevision": expected_revision, "startedAt": _monotonic()}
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
        env = application_variables(deployment, instance_id)
        env["MINA_ENABLED_STARTERS"] = env["FABRIC_ENABLED_STARTERS"] = enabled
        env.update(ops.worker_variables(deployment_id))
        env.update(prepare_worker_heartbeat(log))
        env.update(live_starters.prepare(log, starters))
        env["MINA_RUNTIME_STATUS_FILE"] = str(new_status_file(instance_id))
        env.update(api_policy_wire.worker_variables(API_ROOT / deployment_id))
        workers[deployment_id]["grace"] = worker_shutdown.shutdown_grace(env.get(worker_shutdown.GRACE_VARIABLE))
        capture, log_environment = prepare_worker_logs(log, deployment.get("runtimeLogging"), package_dir / "application")
        env.update(log_environment)
        handle = capture.open("ab")
        launch["active"] = True
        try:
            process = subprocess.Popen(
                command_parts, cwd=package_dir, env=env,
                stdout=handle, stderr=subprocess.STDOUT,
                start_new_session=(os.name == "posix"),
            )
            processes.append(process)
            workers[deployment_id].setdefault("startTimes", {})[process.pid] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        finally:
            launch["active"] = False
            # The child owns the duplicated descriptor; the agent must not
            # keep every worker log file open for its entire lifetime.
            handle.close()
        if launch["signal"] is not None:
            signal.raise_signal(launch["signal"])

def report(deployment, error=None, pending=None):
    """Report workers to the Control Plane. ``pending`` reports a scheduled crash restart (RUNNING, DEGRADED)."""
    state = workers.get(deployment["id"]); instances=[]; logs=[]; checks=[]
    if state:
        for index, process in enumerate(state["processes"], 1):
            code = process.poll(); alive = code is None; instance_id=f"{deployment['id'][:8]}-{index}"; log=LOG_ROOT / f"{instance_id}.log"
            if not alive and error is None and pending is None:
                error = f"Remote runtime instance {instance_id} exited with status {code}"
            checks.append((instance_id, alive, log))
            usage = {}
            if alive and psutil is not None:
                try:
                    usage = process_usage(psutil.Process(process.pid), threads=True, thread_limit=16)
                except (psutil.Error, OSError, ValueError):
                    pass
            instances.append({"id":instance_id,"ordinal":index,"pid":process.pid,"state":"RUNNING" if alive else "FAILED",
                              "startedAt": (state.get("startTimes") or {}).get(process.pid), **usage})
            logs.append({"instanceId":instance_id,"lines":log_files.tail_lines(log, MAX_REPORT_LOG_BYTES)[-200:]})  # continues in the rotated files
            console = log_files.tail_lines(log_files.console_path(log), MAX_REPORT_LOG_BYTES)[-200:]
            if any(line.strip() for line in console):
                logs.append({"instanceId":f"{instance_id} console","lines":console})
    health = live_starters.with_errors(check_workers(checks), [log for _id, _alive, log in checks]) if state else {"status":"PENDING", "message":"Remote runtime pending"}
    desired = ("FAILED" if health["status"] == "UNHEALTHY" else "RUNNING") if state else deployment.get("state", "DEPLOYED")
    if pending and not error:
        desired = "RUNNING"
        health = {"status": "DEGRADED", "message": pending, "source": "agent-supervisor"}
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
    return isinstance(exc, (urllib.error.URLError, TimeoutError, ConnectionError,
                            http.client.HTTPException, ssl.SSLError))  # a download that was cut off

def report_transient(deployment, exc):
    """Note the problem in health without changing the deployment state."""
    message = f"Agent reconciliation error (will retry): {type(exc).__name__}: {exc}"[:2000]
    json_call("POST", f"/api/data-planes/{PLANE}/agent/deployments/{deployment['id']}/report",
              {"message": message, "runtimeGeneration": deployment.get("runtimeGeneration"),
               "health": {"status": "DEGRADED", "message": message, "source": "agent-reconcile"}})

def forget_crashes(deployment_id):
    crashes.pop(deployment_id, None); restart_at.pop(deployment_id, None); gave_up.pop(deployment_id, None)

def supervise_crash(deployment):
    """A worker of a running deployment exited: restart it after a backoff.

    Returns the message to report while the restart waits, None once the
    workers were restarted. Raises RuntimeError after MAX_CRASH_RESTARTS
    consecutive crashes (the workers are stopped and the generation is not
    started again until the Control Plane sends a new one)."""
    deployment_id = deployment["id"]
    state = workers[deployment_id]
    clock = _monotonic()
    if deployment_id not in restart_at:
        stable = clock - state.get("startedAt", clock) >= STABLE_WORKER_SECONDS
        count = 1 if stable else crashes.get(deployment_id, 0) + 1
        crashes[deployment_id] = count
        if count > MAX_CRASH_RESTARTS:
            codes = [process.poll() for process in state["processes"] if process.poll() is not None]
            stop(deployment_id)
            message = (f"Workers crashed {count} times in a row (exit codes {codes}); automatic restarts stopped. "
                       "Fix the application and start it again.")
            forget_crashes(deployment_id)
            gave_up[deployment_id] = ((deployment.get("runtimeGeneration"), deployment.get("packageRevision")), message)
            raise RuntimeError(message)
        restart_at[deployment_id] = clock + min(MAX_RESTART_DELAY_SECONDS, 2 ** count)
    if clock < restart_at[deployment_id]:
        wait = int(restart_at[deployment_id] - clock + 0.999)
        return f"Worker exited; restart {crashes[deployment_id]} of {MAX_CRASH_RESTARTS} in {wait} s"
    restart_at.pop(deployment_id, None)
    print(f"Restarting crashed workers of {deployment_id} (restart {crashes[deployment_id]} of {MAX_CRASH_RESTARTS})", flush=True)
    start(deployment)  # the installed package is current: no download
    return None

last_listing = []  # what the Control Plane last asked for, used while it cannot be reached
orphans = {"stopped": False}
offline_retry = set()  # stopped workers whose restart met a passing problem, such as a full disk

def check_listing(deployments):
    # The listing decides which workers live. A body that is not a list of
    # identified deployments (proxy page, error object) must never be read as
    # "nothing is assigned" and stop every workload.
    if not isinstance(deployments, list) or not all(
            isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"] for item in deployments):
        raise ValueError("The Control Plane returned an invalid desired-state listing; keeping current workloads")

def accept_listing(deployments):
    """Remember a valid listing. The first one also ends the workers of an agent that was killed or
    crashed: they keep working while the Control Plane is down and are replaced once it answers."""
    check_listing(deployments)
    if not orphans["stopped"]:
        stop_recorded_orphans()
        orphans["stopped"] = True
    last_listing[:] = deployments
    offline_retry.clear()  # reconcile starts whatever is missing

def supervise_offline():
    """The Control Plane cannot be reached: still restart workers that crashed."""
    for deployment in last_listing:
        state = workers.get(deployment["id"])
        if not state and deployment["id"] in offline_retry:
            try:
                start(deployment)
                offline_retry.discard(deployment["id"])
            except Exception as exc:
                if not is_transient(exc):
                    offline_retry.discard(deployment["id"])
                print(f"Could not restart the workers of {deployment['id']}: {exc}", file=sys.stderr, flush=True)
            continue
        if (deployment.get("state") != "RUNNING" or not state or state["generation"] != live_starters.base_generation(deployment)
                or all(process.poll() is None for process in state["processes"])):
            continue
        try:
            supervise_crash(deployment)
        except Exception as exc:  # reported when the Control Plane answers again
            if is_transient(exc) and deployment["id"] not in workers:
                offline_retry.add(deployment["id"])
            print(f"Could not restart the workers of {deployment['id']}: {exc}", file=sys.stderr, flush=True)

def switch_starters(deployment, state):
    """Apply a changed choice of Starter Tasks in the running workers; False when they have to restart for it."""
    enabled = live_starters.enabled_of(deployment.get("starterStates"))
    if sorted(state.get("starters") or []) == sorted(enabled):
        return True
    logs = [LOG_ROOT / f"{deployment['id'][:8]}-{index}.log" for index in range(1, len(state["processes"]) + 1)]
    answer = live_starters.switch(logs, enabled, state.get("grace"), 3)  # the next cycle looks again when jobs still run
    if answer == "done":
        state["starters"] = enabled
    return answer != "restart"

def reconcile(deployments):
    check_listing(deployments)
    wanted={item["id"]:item for item in deployments}
    stopping = {}
    for deployment_id in list(workers):
        desired = wanted.get(deployment_id, {})
        if not desired or desired.get("state") in {"STOPPED", "UNDEPLOYED"}:
            stopping[deployment_id] = bool(desired.get("forceStop"))
            forget_crashes(deployment_id)
    if stopping:
        stop_many(stopping)  # workers drain in parallel, not one deployment after another
    for deployment in deployments:
        try:
            api_policy_wire.sync_policy(API_ROOT / deployment["id"], deployment)  # before any worker starts
            state = workers.get(deployment["id"])
            pending = None
            if deployment.get("state") == "RUNNING" and (
                not state or state["generation"] != live_starters.base_generation(deployment)
                or state.get("packageRevision") != deployment.get("packageRevision")
                or (all(process.poll() is None for process in state["processes"]) and not switch_starters(deployment, state))
            ):
                marker = (deployment.get("runtimeGeneration"), deployment.get("packageRevision"))
                if deployment["id"] in gave_up and gave_up[deployment["id"]][0] == marker:
                    raise RuntimeError(gave_up[deployment["id"]][1])  # same generation: stays FAILED
                forget_crashes(deployment["id"])  # new configuration or operator start: new crash budget
                start(deployment)
            elif deployment.get("state") == "RUNNING" and any(process.poll() is not None for process in state["processes"]):
                pending = supervise_crash(deployment)
            if deployment.get("state") in {"STOPPED","UNDEPLOYED"}:
                stop(deployment["id"], bool(deployment.get("forceStop")))
                forget_crashes(deployment["id"])
            report(deployment, pending=pending)
        except Exception as exc:
            try:
                if is_transient(exc):
                    report_transient(deployment, exc)
                else:
                    report(deployment, str(exc))
            except Exception as refused:  # one refused report must not stop the applications after it
                print(f"Report of {deployment['id']} failed: {refused!r} (after {exc!r})", file=sys.stderr, flush=True)
        try:
            ship_activity_metrics(deployment)
        except (OSError, ValueError, KeyError) as exc:
            print(f"Activity metrics upload failed for {deployment['id']}: {exc}", file=sys.stderr, flush=True)
        try:
            ship_api_usage(deployment)
        except (OSError, ValueError, KeyError) as exc:
            print(f"API usage upload failed for {deployment['id']}: {type(exc).__name__}", file=sys.stderr, flush=True)

def ship_api_usage(deployment):
    """Upload API usage files written by workers (API management), then remove them."""
    files = api_policy_wire.pending_usage(API_ROOT / deployment["id"])
    if files:
        json_call("POST", f"/api/data-planes/{PLANE}/agent/deployments/{deployment['id']}/api-usage",
                  {"files": [document for _path, document in files]})
        api_policy_wire.forget_usage(files)

def job_command(deployment):
    """How a job of an installed application runs (replay, run now), or ValueError when it cannot."""
    package_dir = APP_ROOT / deployment["id"]
    if not is_raw_python_package(package_dir):
        raise ValueError("Jobs on demand need an application exported as a Python package, and it must have been started on this data plane")
    environment = deployment.get("environment", "local")
    return raw_python_command(package_dir, environment), package_dir, application_variables(deployment, f"{deployment['id'][:8]}-job")

ops = LinuxAgentOps(ROOT / "runtime-ops", PLANE, lambda *request: json_call(*request), job_command)

def new_status_file(instance_id):
    """Where a worker writes the live state of its Starter Tasks; without the state of the worker before it."""
    path = STATUS_ROOT / f"{instance_id}.json"
    try:
        STATUS_ROOT.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
    except OSError as exc:
        print(f"Could not prepare {path}: {exc}", file=sys.stderr, flush=True)
    return path

def ship_runtime_status():
    """Send what the Starter Tasks do now: jobs in progress, last and next run, lost connections, circuit breakers."""
    for deployment_id, state in list(workers.items()):
        instances = []
        for index, process in enumerate(state.get("processes", []), 1):
            path = STATUS_ROOT / f"{deployment_id[:8]}-{index}.json"
            try:
                if process.poll() is None and path.stat().st_size <= MAX_STATUS_BYTES:
                    instances.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue  # not written yet, or an application of an older Studio
        instances = [value for value in instances if isinstance(value, dict)]
        if instances:
            try:
                json_call("POST", f"/api/data-planes/{PLANE}/agent/ops/deployments/{deployment_id}/status", {"instances": instances[:100]})
            except urllib.error.HTTPError as exc:  # deleted meanwhile: the other applications still report
                print(f"Runtime status of {deployment_id} was refused: HTTP {exc.code}", file=sys.stderr, flush=True)

def runtime_ops_sync(deployments=()):
    """Exchange intake controls, failed jobs, commands (replay, run now) and the live state with the Control Plane."""
    ops.sync(list(deployments), list(workers))
    if ops.supported:
        ship_runtime_status()

noticed = set()  # local events that already ended a wait early, so that none is acted on twice

def starting_deployments():
    """Deployments with a worker that has not reported ready yet."""
    return {deployment_id for deployment_id, state in workers.items()
            if any(process.poll() is None and worker_phase(LOG_ROOT / f"{deployment_id[:8]}-{index}.log") in ("launching", "starting")
                   for index, process in enumerate(state.get("processes", []), 1))}

def local_events(starting):
    """What happened on this host since the last cycle: exits, due restarts, finished starts."""
    clock = _monotonic()
    events = {("exited", deployment_id, process.pid) for deployment_id, state in workers.items() if deployment_id not in restart_at
              for process in state.get("processes", []) if process.poll() is not None}
    events |= {("restart", deployment_id, due) for deployment_id, due in restart_at.items() if clock >= due}
    return events | {("started", deployment_id, clock) for deployment_id in starting - starting_deployments()}

def wait_for_next_cycle(sleep=time.sleep):
    """Sleep for the poll interval, but act at once on something that happened on this host.

    With a 30 second interval a crashed worker was noticed up to 30 seconds late,
    its restart "in 2 s" took 30, and a started application stayed PENDING."""
    starting, end = starting_deployments(), _monotonic() + INTERVAL
    known = {process.pid for state in workers.values() for process in state.get("processes", [])}
    noticed.intersection_update({event for event in noticed if event[2] in known or event[2] == restart_at.get(event[1])})
    while (left := end - _monotonic()) > 0:
        sleep(min(1, left))
        fresh = local_events(starting) - noticed
        if fresh:
            noticed.update(fresh)
            return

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
        if launch["active"]:
            launch["signal"] = _signum
            return
        stopping = True
        print("Remote data-plane agent stopping; terminating managed runtime workers.", flush=True)
        if not orphans["stopped"]:
            stop_recorded_orphans()  # still running because the Control Plane never answered
        ops.shutdown()
        stop_all()
        if launch["draining"]:
            launch["exit"] = True  # stop_many still waits for workers that were already stopping
            return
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
            accept_listing(deployments)
            reconcile(deployments)
            stage = "runtime operations"
            runtime_ops_sync(deployments)
        except Exception as exc:
            # Some network exceptions have an empty str(), which previously
            # produced an unhelpful "agent cycle failed:" line. Include the
            # exception class and repr so operators can act on the cause.
            print(f"agent cycle failed during {stage} [{type(exc).__name__}]: {exc!r}", file=sys.stderr, flush=True)
            if stage != "runtime operations":
                supervise_offline()
        wait_for_next_cycle()

if __name__ == "__main__":
    try: main()
    except KeyboardInterrupt: stop_all()
