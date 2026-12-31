"""MINA self-hosted control plane."""
from __future__ import annotations

import asyncio
import base64
import contextvars
import copy
import hashlib
import hmac
import io
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from collections import Counter, OrderedDict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from .time_utils import log_timestamp
from .compat import env_value, application_environment, worker_environment
from . import access, activity_metric_wire, activity_metrics, library_catalog, live_starters, log_files, prod_common
from . import admin_account, sandbox_access, section_access
from .deployment_health import check_workers, prepare_worker_heartbeat, worker_phase
from .worker_process import owned_worker, process_usage, psutil, stop_recovered_worker
from .worker_shutdown import GRACE_VARIABLE, WorkerStop, shutdown_grace, stop_workers

def administrator_version() -> str:
    override = env_value("MINA_ADMIN_VERSION", "").strip()
    if override:
        return override
    bundle_root = Path(getattr(sys, "_MEIPASS", Path(__file__).parents[1]))
    for candidate in (bundle_root / "build_info.json", Path(__file__).parents[1] / "build_info.json"):
        try:
            value = json.loads(candidate.read_text(encoding="utf-8-sig"))
            if str(value.get("version") or "").strip():
                return str(value["version"]).strip()
        except (OSError, ValueError, AttributeError):
            continue
    return "development"


ADMIN_VERSION = administrator_version()
RUN_ID = uuid4().hex
STARTED_AT = time.time()
DATA_DIR = Path(env_value("MINA_ADMIN_DATA_DIR", Path(__file__).parents[1] / "data")).expanduser().resolve()
PACKAGES_DIR, STAGING_DIR, LOGS_DIR = DATA_DIR / "packages", DATA_DIR / "staging", DATA_DIR / "logs"
DEPLOYMENTS_FILE, PACKAGES_FILE = DATA_DIR / "deployments.json", DATA_DIR / "packages.json"
MACHINES_FILE, SECRETS_FILE, AUDIT_FILE, KEY_FILE = DATA_DIR / "machines.json", DATA_DIR / "secrets.json", DATA_DIR / "audit.json", DATA_DIR / ".secret.key"
CAPABILITIES_FILE, RESOURCES_FILE, PRINCIPALS_FILE = DATA_DIR / "capabilities.json", DATA_DIR / "resources.json", DATA_DIR / "principals.json"
TEAMS_FILE, TOKENS_FILE = DATA_DIR / "teams.json", DATA_DIR / "access-tokens.json"
REVISIONS_FILE = DATA_DIR / "revisions.json"
ALERTS_FILE = DATA_DIR / "alerts.json"
PROCESS_STATES_FILE = DATA_DIR / "process-states.json"
TELEMETRY_FILE = DATA_DIR / "telemetry-history.json"
TECHNOLOGY_TEAM_ID = "technology-team"
MAX_PACKAGE_BYTES = int(env_value("MINA_ADMIN_MAX_PACKAGE_MB", "250")) * 1024 * 1024
MAX_EXPANDED_BYTES = int(env_value("MINA_ADMIN_MAX_EXPANDED_MB", "1024")) * 1024 * 1024
MAX_MEMBERS = int(env_value("MINA_ADMIN_MAX_PACKAGE_FILES", "10000"))
RUNTIME_COMMAND = env_value("MINA_ADMIN_RUNTIME_COMMAND", "").strip()
API_KEY = env_value("MINA_ADMIN_API_KEY", "").strip()
ALLOW_LOCAL_OWNER = os.environ.get("MINA_ADMIN_ALLOW_LOCAL_OWNER", "").strip() == "1"
# Migration only: older Linux installs run the data-plane agent with the
# Technology admin key. Agent routes accept only the plane's own agent key
# unless an operator explicitly re-enables the legacy behavior.
ALLOW_ADMIN_KEY_FOR_AGENTS = env_value("MINA_ADMIN_ALLOW_ADMIN_KEY_FOR_AGENTS", "").strip() == "1"
# The localhost data plane runs workers as the Control Plane OS user, so a
# delivery team's code could read Control Plane data. Delivery teams may use it
# only when the operator explicitly accepts that shared-trust model.
ALLOW_DELIVERY_TEAMS_ON_LOCALHOST = env_value("MINA_ADMIN_ALLOW_DELIVERY_TEAMS_ON_LOCALHOST", "").strip() == "1"
TEAM_TOKEN_DEFAULT_DAYS = max(1, int(env_value("MINA_ADMIN_TEAM_TOKEN_DAYS", "90")))
ROLLOUT_STALE_SECONDS = 30 * 60
STATE_LOCK = threading.RLock()
METRICS_LOCK = threading.Lock()  # guards REQUEST_METRICS only; held for microseconds


def locked(function):
    """Run a synchronous read-modify-write route under STATE_LOCK."""
    import functools

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        with STATE_LOCK:
            return function(*args, **kwargs)
    return wrapper
PROCESS_HANDLES: dict[str, subprocess.Popen] = {}
LOCAL_SYSTEM_SAMPLE: dict[str, Any] = {}
HEALTH_INTERVAL_SECONDS = max(5, int(env_value("MINA_ADMIN_HEALTH_INTERVAL_SECONDS", "30")))
AGENT_HEALTH_STALE_SECONDS = max(15, int(env_value("MINA_ADMIN_AGENT_HEALTH_STALE_SECONDS", "180")))
HEALTH_HISTORY_LIMIT = 30
HEALTH_ATTENTION_STATUSES = {"UNHEALTHY", "UNRESPONSIVE", "DEGRADED", "STALE"}

class ConsoleJSON(JSONResponse):
    """JSON that also carries half an emoji (a lone surrogate).

    An error message that was cut in the middle of an emoji reaches the server through an agent report.
    UTF-8 cannot hold it, so one such message answered every list that contains it with HTTP 500."""

    def render(self, content: Any) -> bytes:
        try:
            return super().render(content)
        except UnicodeEncodeError:
            return json.dumps(content, allow_nan=False, separators=(",", ":")).encode("ascii")


app = FastAPI(title="MINA Control Plane", version=ADMIN_VERSION, default_response_class=ConsoleJSON)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, error: RequestValidationError):
    """422 also when the refused value itself (1e999, a lone surrogate) cannot be written back as JSON."""
    try:
        return await request_validation_exception_handler(request, error)
    except RecursionError:
        # Newer Python parsers read a body nested thousands of levels deep; older ones refuse it with this answer.
        return JSONResponse(status_code=400, content={"detail": "There was an error parsing the body"})
    except ValueError:
        detail = [{"type": item.get("type"), "loc": [part if isinstance(part, int) else ascii(part)[1:-1] for part in item.get("loc", ())],
                   "msg": str(item.get("msg")).encode("ascii", "replace").decode()} for item in error.errors()]
        return JSONResponse(status_code=422, content={"detail": detail})


@app.exception_handler(StarletteHTTPException)
async def refused_request(request: Request, error: StarletteHTTPException):
    """A refusal that names the refused value (a lone surrogate in an unknown id) stays a refusal, not HTTP 500."""
    try:
        return await http_exception_handler(request, error)
    except UnicodeEncodeError:
        return ConsoleJSON({"detail": error.detail}, status_code=error.status_code, headers=getattr(error, "headers", None))


REQUEST_METRICS = {"startedAt": log_timestamp(), "total": 0, "errors": 0, "routes": {}, "recentErrors": []}


def now() -> str:
    return log_timestamp()


def plain_json(payload: Any) -> Any:
    """Send large plain-JSON inventories without FastAPI's recursive
    jsonable_encoder walk (two thirds of the request at 3,000 deployments).
    The bytes are identical; anything json.dumps cannot encode as is keeps
    the framework path."""
    try:
        return ConsoleJSON(payload)
    except (TypeError, ValueError, OverflowError):
        return payload


def state_backup_path(path: Path) -> Path:
    return path.with_name(f".{path.name}.bak")


def read_json(path: Path, default: Any) -> Any:
    with STATE_LOCK:
        value = read_json_file(path, default)
        if path == MACHINES_FILE and isinstance(value, list):
            merge_pending_heartbeats(path, value)
        return value


def read_json_file(path: Path, default: Any) -> Any:
    with STATE_LOCK:
        if not path.exists():
            return default
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            # A torn or corrupt state file must never silently become an empty
            # inventory: the next write would erase every deployment, plane or
            # secret. Keep the damaged bytes and fall back to the last good copy.
            logger = logging.getLogger(__name__)
            try:
                # Named after the damaged file's own time: a file that is only read stays damaged, and one copy is
                # enough. A copy for every read filled the disk.
                damaged = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
                quarantine = path.with_name(f"{path.name}.corrupt-{damaged:%Y%m%dT%H%M%S%f}")
                if not quarantine.exists():
                    shutil.copy2(path, quarantine)
            except OSError:
                quarantine = None
            backup = state_backup_path(path)
            try:
                value = json.loads(backup.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                logger.error("State file %s is unreadable (%s) and has no usable backup; copy kept at %s",
                             path, error, quarantine)
                return default
            logger.error("State file %s is unreadable (%s); recovered the previous version. Damaged copy kept at %s",
                         path, error, quarantine)
            return value


def write_json(path: Path, value: Any) -> None:
    with STATE_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{uuid4().hex}.tmp")
        # Large state files (deployments, revisions, telemetry) are rewritten
        # often: the indented encoder is pure Python and several times slower.
        body = json.dumps(value, separators=(",", ":"))
        if len(body) < 65536:
            body = json.dumps(value, indent=2)
        try:
            with temporary.open("wb") as stream:
                stream.write(body.encode("utf-8"))
                stream.flush()
                os.fsync(stream.fileno())  # survive power loss after the rename
            if path.exists():
                # Keep the previous version (a hard link, no copy) for recovery.
                backup = state_backup_path(path)
                try:
                    backup.unlink(missing_ok=True)
                    os.link(path, backup)
                except OSError:
                    pass
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        try:
            path.chmod(0o600)
        except OSError:
            pass
        if path == MACHINES_FILE:
            forget_written_heartbeats(path, value)


# ------------------------------------------------------------ heartbeat state
# Agents send a heartbeat every few seconds. Rewriting (and fsyncing) the whole
# machines.json for each one serialized every API call behind STATE_LOCK.
# Liveness and telemetry that changed nothing else are kept in memory
# (HEARTBEAT_STATE) and merged into every read of machines.json; the file is
# written when something meaningful changes (status, versions, capacity ...),
# at least every HEARTBEAT_PERSIST_SECONDS per plane, by any other inventory
# write, before a state backup and at shutdown.
HEARTBEAT_PERSIST_SECONDS = max(0, int(env_value("MINA_ADMIN_HEARTBEAT_PERSIST_SECONDS", "60") or 60))
VOLATILE_MACHINE_FIELDS = frozenset({"lastHeartbeat", "telemetry", "cpuPercent", "memoryPercent", "memoryUsedBytes",
                                     "memoryAvailableBytes", "memoryTotalBytes", "diskPercent", "diskFreeBytes",
                                     "loadAverage", "processCount"})
HEARTBEAT_STATE: dict[str, Any] = {}


def heartbeat_state(path: Path, create: bool = False) -> dict[str, Any] | None:
    """Pending heartbeats of the inventory at ``path`` (another data folder never sees them)."""
    if HEARTBEAT_STATE.get("path") != str(path):
        if not create:
            return None
        HEARTBEAT_STATE.clear()
        HEARTBEAT_STATE.update(path=str(path), pending={}, persisted={})
    return HEARTBEAT_STATE


def merge_pending_heartbeats(path: Path, machines: list) -> None:
    state = heartbeat_state(path)
    if not state or not state["pending"]:
        return
    for machine in machines:
        if isinstance(machine, dict) and machine.get("id") in state["pending"]:
            machine.update(copy.deepcopy(state["pending"][machine["id"]]))


def forget_written_heartbeats(path: Path, machines: Any) -> None:
    state = heartbeat_state(path)
    if not state or not isinstance(machines, list):
        return
    written = {machine.get("id"): machine for machine in machines if isinstance(machine, dict)}
    for plane_id, fields in list(state["pending"].items()):
        machine = written.get(plane_id)
        if machine is None or all(machine.get(key) == value for key, value in fields.items()):
            state["pending"].pop(plane_id, None)


def flush_heartbeats() -> None:
    """Write heartbeats kept in memory (shutdown, state backup)."""
    with STATE_LOCK:
        state = heartbeat_state(MACHINES_FILE)
        if state and state["pending"]:
            write_json(MACHINES_FILE, read_json(MACHINES_FILE, []))


def persist_heartbeat(plane_id: str, before: dict | None, after: dict) -> bool:
    """True when the heartbeat changed more than liveness/telemetry or the persist interval elapsed."""
    state = heartbeat_state(MACHINES_FILE, create=True)
    if before is None or any(before.get(key) != after.get(key) for key in set(before) | set(after)
                             if key not in VOLATILE_MACHINE_FIELDS):
        return True
    written = state["persisted"].get(plane_id)
    return written is None or time.monotonic() - written >= HEARTBEAT_PERSIST_SECONDS


def record_heartbeat_write(plane_id: str, persisted: bool, machine: dict) -> None:
    state = heartbeat_state(MACHINES_FILE, create=True)
    if persisted:
        state["persisted"][plane_id] = time.monotonic()
        state["pending"].pop(plane_id, None)
    else:
        state["pending"][plane_id] = copy.deepcopy({key: machine[key] for key in VOLATILE_MACHINE_FIELDS if key in machine})


def remove_stale_temporary_files() -> None:
    """Delete temporary files left by a write interrupted by a crash."""
    for directory in (DATA_DIR, DATA_DIR / "remote-logs"):
        for candidate in directory.glob(".*.tmp"):
            if re.fullmatch(r"\.[0-9a-f]{32}\.tmp", candidate.name):
                candidate.unlink(missing_ok=True)


def safe(value: str) -> str:
    result = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value)).strip("-")
    if not result or result in {".", ".."}:
        raise HTTPException(400, "Invalid identifier")
    return result


CURRENT_IDENTITY: contextvars.ContextVar[dict | None] = contextvars.ContextVar("mina_current_identity", default=None)


def audit(action: str, target: str = "administrator", outcome: str = "success", detail: str = "", *, actor: str = "administrator", team_id: str = TECHNOLOGY_TEAM_ID) -> None:
    current = CURRENT_IDENTITY.get()
    if actor == "administrator" and current and current.get("sessionId"):
        # Directory (LDAP) sign-ins: record the real person, not the generic owner label.
        actor = str(current.get("name") or actor)
    with STATE_LOCK:
        events = read_json(AUDIT_FILE, [])
        events.append({"id": str(uuid4()), "time": now(), "actor": actor, "teamId": team_id, "action": action, "target": target, "outcome": outcome, "detail": detail})
        write_json(AUDIT_FILE, events[-5000:])
        for listener in AUDIT_LISTENERS:  # e.g. the hash-chained ledger (production.py)
            listener(events[-1])


AUDIT_LISTENERS: list = []
WORKER_ENV_HOOKS: list = []  # callables (deployment, instance_id) -> extra localhost worker environment (runtime_ops.py)
# governance.py: service-account credentials, secret version history and team quotas.
IDENTITY_RESOLVERS: list = []  # callables (presented credential) -> identity dict | None
SECRET_HOOKS: list = []  # callables (deployment_id, previous encrypted entry, new plaintext values); STATE_LOCK held
SECRETS_REMOVED_HOOKS: list = []  # callables (deployment_id) after undeploy/delete removed its secrets; STATE_LOCK held
DEPLOYMENT_GUARDS: list = []  # callables (team_id, deployment | None, instances | None); raise HTTPException to refuse
PACKAGE_GUARDS: list = []  # callables (team_id) before a new package version is stored; STATE_LOCK held; raise to refuse
AGENT_RECORD_HOOKS: list = []  # callables (agent deployment record) that may add fields, e.g. apiPolicy (api_management.py)
# callables (plane_id, deployment_id, stored deployment | None, normalized payload, accepted); STATE_LOCK held,
# must be fast and must not raise (runtime_residue.py records reports a stopped deployment still receives).
AGENT_REPORT_HOOKS: list = []


def notify_agent_report(plane_id: str, deployment_id: str, item: dict | None, payload: dict, accepted: bool) -> None:
    for hook in AGENT_REPORT_HOOKS:
        try:
            hook(plane_id, deployment_id, item, payload, accepted)
        except Exception:
            logging.getLogger(__name__).exception("Agent report hook failed")


def run_deployment_guards(team_id: str, item: dict | None, instances: int | None) -> None:
    for guard in DEPLOYMENT_GUARDS:
        guard(team_id, item, instances)


def record_revision(asset_type: str, asset_id: str, action: str, snapshot: dict, *, actor: str, team_id: str, detail: str = "") -> dict:
    with STATE_LOCK:
        values = read_json(REVISIONS_FILE, [])
        # The retained history is capped. Its length is not a revision counter.
        previous = max((item.get("revision", 0) for item in values
                        if item.get("assetType") == asset_type and item.get("assetId") == asset_id), default=0)
        revision = {
            "id": str(uuid4()), "revision": previous + 1,
            "time": now(), "assetType": asset_type, "assetId": asset_id, "teamId": team_id,
            "action": action, "actor": actor, "detail": detail, "snapshot": snapshot,
        }
        values.append(revision); write_json(REVISIONS_FILE, values[-10000:])
        return revision


def operator_process_instances(deployments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    values = read_json(PROCESS_STATES_FILE, {})
    output = []
    for deployment in deployments:
        for instance in deployment.get("instances", []):
            instance_id = str(instance.get("id"))
            state = values.get(instance_id, {}) if isinstance(values, dict) else {}
            output.append({"id": instance_id, "deploymentId": deployment.get("id"), "application": deployment.get("application"), "taskId": state.get("taskId", "runtime"), "status": instance.get("state", "UNKNOWN"), "startedAt": instance.get("startedAt"), "durationMs": state.get("durationMs"), "correlationId": state.get("correlationId"), "input": state.get("input"), "output": state.get("output"), "fault": state.get("fault"), "dataPlaneId": deployment.get("dataPlaneId") or deployment.get("machine"), "namespace": deployment.get("namespace", "default")})
    return output


def token_hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def technology_identity() -> dict[str, Any]:
    return {"principalId":"local-owner", "name":"Technology Team Owner", "teamId":TECHNOLOGY_TEAM_ID, "teamKind":"technology", "controlPlaneAccess":True, "roles":["Owner"]}


def token_expiry(value: str) -> datetime:
    expires = datetime.fromisoformat(value)
    if expires.tzinfo is None: raise ValueError('Token expiry must include a timezone')
    try: return expires.astimezone(timezone.utc)
    except OverflowError as error: raise ValueError('Token expiry is outside the supported dates') from error


def local_owner_request(request: Request) -> bool:
    # Peer address, never Host/X-Forwarded-For, controls credential-free access.
    try:
        if not request.client or not ipaddress.ip_address(request.client.host).is_loopback: return False
    except ValueError: return False
    if any(header in request.headers for header in ('forwarded', 'x-forwarded-for', 'x-forwarded-host')): return False
    if request.headers.get('sec-fetch-site') == 'cross-site': return False
    origin = request.headers.get('origin')
    try:
        expected = urlsplit(str(request.base_url))
        if expected.hostname != 'localhost' and not ipaddress.ip_address(expected.hostname or '').is_loopback: return False
        if origin:
            supplied = urlsplit(origin)
            if (supplied.scheme, supplied.hostname, supplied.port or (443 if supplied.scheme == 'https' else 80)) != (expected.scheme, expected.hostname, expected.port or (443 if expected.scheme == 'https' else 80)): return False
    except ValueError: return False
    return True


def resolve_identity(request: Request) -> dict[str, Any] | None:
    presented = (request.headers.get("x-control-plane-key") or request.headers.get("x-admin-key") or "").strip()
    # Compare bytes: compare_digest raises TypeError for non-ASCII str (HTTP 500).
    if API_KEY and presented and hmac.compare_digest(presented.encode("utf-8", "surrogatepass"),
                                                     API_KEY.encode("utf-8", "surrogatepass")):
        return technology_identity()
    if presented:
        if admin_account.refuses(presented): return None
        digest = token_hash(presented)
        token = next((item for item in read_json(TOKENS_FILE, []) if item.get("tokenHash") == digest and item.get("status") == "ACTIVE"), None)
        if token:
            expires = token.get("expiresAt")
            if expires:
                try:
                    if token_expiry(expires) <= datetime.now(timezone.utc): return None
                except (ValueError, TypeError): return None
            team = next((item for item in read_json(TEAMS_FILE, []) if item.get("id") == token.get("teamId") and item.get("status") == "ACTIVE"), None)
            if team:
                return {"principalId":token.get("principalId"), "name":token.get("principalName") or token.get("name"), "teamId":team["id"], "teamKind":team.get("kind"), "controlPlaneAccess":bool(team.get("controlPlaneAccess")), "roles":token.get("roles") or ["Application Manager"], "tokenId":token.get("id")}
            return None
        for resolver in IDENTITY_RESOLVERS:  # scoped service accounts (governance.py), directory sessions (realms.py)
            found = resolver(presented)
            if found:
                # Multi-team directory users: the console's team switcher picks the active team.
                return access.select_active_team(found, (request.headers.get("x-mina-team") or "").strip())
        return None
    # Once the Admin account exists, nobody is let in without signing in.
    return technology_identity() if ALLOW_LOCAL_OWNER and not API_KEY and local_owner_request(request) and not admin_account.exists() else None


def identity(request: Request) -> dict[str, Any]:
    value = getattr(request.state, "identity", None)
    if not value: raise HTTPException(401, "A valid Control Plane credential is required")
    return value


def require_technology(request: Request) -> dict[str, Any]:
    value = identity(request)
    if value.get("teamId") != TECHNOLOGY_TEAM_ID or not value.get("controlPlaneAccess"):
        raise HTTPException(403, "Control Plane governance is restricted to the Technology Team")
    return value


AGENT_ROUTE = re.compile(r"^/api/data-planes/([^/]+)/(heartbeat|agent/deployments(?:/[^/]+/(?:package|report|activity-metrics|api-usage))?"
                         r"|agent/ops/(?:sync|commands/[^/]+/result|deployments/[^/]+/(?:failed-jobs|status)))$")  # runtime_ops.py


def agent_identity(request: Request) -> dict | None:
    route = AGENT_ROUTE.fullmatch(request.url.path)
    if not route:
        return None
    key = (request.headers.get("x-control-plane-key") or request.headers.get("x-admin-key") or "").strip()
    if not key.startswith("mina-agent_"):
        return None
    plane_id = route[1]
    digest = token_hash(key)
    if any(plane.get("id") == plane_id and hmac.compare_digest(plane.get("agentKeyHash") or "", digest)
           for plane in read_json(MACHINES_FILE, [])):
        return {"planeId": plane_id, "name": f"Agent {plane_id}", "teamKind": "agent"}
    return None


def require_runtime_agent(request: Request, plane_id: str) -> None:
    caller = getattr(getattr(request, "state", None), "identity", None) or {}
    if caller.get("planeId") == plane_id:
        return
    if ALLOW_ADMIN_KEY_FOR_AGENTS:
        # Legacy migration path; see ALLOW_ADMIN_KEY_FOR_AGENTS.
        require_technology(request)
        return
    if plane_id != "localhost" and caller.get("teamId") == TECHNOLOGY_TEAM_ID:
        # Upgrade path: planes registered before per-plane agent keys existed
        # have no agentKeyHash and their agents still send the Technology key.
        # Keep them working (with a warning) until a key is issued; once a
        # plane has an agent key, only that key is accepted.
        plane = next((value for value in read_json(MACHINES_FILE, []) if value.get("id") == plane_id), None)
        if plane is not None and not plane.get("agentKeyHash"):
            require_technology(request)
            if plane_id not in LEGACY_AGENT_WARNED:
                LEGACY_AGENT_WARNED.add(plane_id)
                logging.getLogger(__name__).warning(
                    "Data plane %s authenticates its agent with the Technology admin key. Issue an agent key "
                    "(POST /api/data-planes/%s/agent-key) and configure MINA_AGENT_KEY on the agent.", plane_id, plane_id)
            return
    raise HTTPException(403, "Data-plane agent routes require this data plane's agent key")


LEGACY_AGENT_WARNED: set[str] = set()
LEGACY_AGENT_KEY_WARNING = ("This data plane has no agent key, so its agent uses the Technology admin key. "
                            "Issue an agent key and configure MINA_AGENT_KEY on the agent host.")


REPORTED_HEALTH_STATUSES = {"HEALTHY", "DEGRADED", "UNHEALTHY", "UNRESPONSIVE", "UNKNOWN", "PENDING", "STALE"}
REPORTED_WORKER_STATES = {"RUNNING", "STOPPED", "FAILED", "PENDING", "STARTING", "RESTART_PENDING", "SUSPENDED", "UNKNOWN"}
REPORTED_STARTER_STATES = {"STARTED", "STOPPED", "RUNNING", "FAILED", "UNKNOWN"}
REPORTED_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}")
REPORTED_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}")


def reported_number(value: Any) -> int | float | None:
    """Agents are untrusted inputs: telemetry values must be finite numbers."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def reported_text(value: Any, limit: int = 2000) -> str | None:
    return None if value is None else str(value)[:limit]


def reported_enum(value: Any, allowed: set[str], fallback: str = "UNKNOWN") -> str:
    text = str(value or fallback).upper()
    return text if text in allowed else fallback


def reported_health(value: dict) -> dict:
    output: dict[str, Any] = {"status": reported_enum(value.get("status"), REPORTED_HEALTH_STATUSES),
                              "message": reported_text(value.get("message")) or ""}
    if isinstance(value.get("source"), str) and REPORTED_TOKEN.fullmatch(value["source"]):
        output["source"] = value["source"]
    for key in ("readyInstances",):
        if reported_number(value.get(key)) is not None: output[key] = reported_number(value[key])
    if isinstance(value.get("checks"), list):
        output["checks"] = [{"instanceId": reported_text(row.get("instanceId"), 160) or "",
                             "status": reported_enum(row.get("status"), REPORTED_HEALTH_STATUSES),
                             **({"source": row["source"]} if isinstance(row.get("source"), str) and REPORTED_TOKEN.fullmatch(row["source"]) else {}),
                             **({"lastSignalAt": row["lastSignalAt"][:64]} if isinstance(row.get("lastSignalAt"), str) else {})}
                            for row in value["checks"][:100] if isinstance(row, dict)]
    return output


def reported_instance(row: dict) -> dict:
    output: dict[str, Any] = {"id": row["id"], "state": reported_enum(row.get("state"), REPORTED_WORKER_STATES)}
    for key in ("pid", "ordinal", "rssBytes", "threadCount", "averageCpuPercent", "processCreatedAt"):
        if reported_number(row.get(key)) is not None: output[key] = reported_number(row[key])
    for key in ("startedAt", "stoppedAt"):
        if isinstance(row.get(key), str): output[key] = row[key][:64]
    if isinstance(row.get("threads"), list):
        output["threads"] = [{key: reported_number(thread.get(key)) for key in ("pid", "id", "cpuSeconds")}
                             for thread in row["threads"][:128] if isinstance(thread, dict)]
    if isinstance(row.get("childPids"), list):
        output["childPids"] = [value for value in row["childPids"][:64] if isinstance(value, int) and not isinstance(value, bool)]
    return output


def reported_logs(values: list) -> list[dict]:
    return [{"instanceId": reported_text(group.get("instanceId"), 160) or "",
             "lines": [str(line)[:4000] for line in group.get("lines", [])[-200:]] if isinstance(group.get("lines"), list) else []}
            for group in values[-40:] if isinstance(group, dict)]  # a log and a console tail per worker


def reported_telemetry(value: dict) -> dict:
    system = value.get("system") or {}
    output: dict[str, Any] = {"system": {str(key)[:64]: reported_number(number) for key, number in list(system.items())[:64]
                                         if reported_number(number) is not None}}
    execution = value.get("execution")
    if isinstance(execution, dict):
        output["execution"] = {name: [{"name": reported_text(row.get("name"), 200) or "unknown",
                                       **{key: int(reported_number(row.get(key)) or 0) for key in ("total", "completed", "failed")}}
                                      for row in execution.get(name, [])[:50] if isinstance(row, dict)]
                               for name in ("tasks", "activities") if isinstance(execution.get(name), list)}
    return output


def team_record(team_id: str) -> dict[str, Any]:
    item = next((value for value in read_json(TEAMS_FILE, []) if value.get("id") == team_id and value.get("status") == "ACTIVE"), None)
    if not item: raise HTTPException(404, "Team not found")
    return item


def request_method(request: Any) -> str:
    return str(getattr(request, "method", "GET") or "GET")


def requested_asset_team(request: Request, requested: str | None = None) -> str:
    caller = identity(request)
    team_id = safe(requested or caller["teamId"])
    allowed = access.caller_teams(caller, request_method(request))
    if allowed is not None and team_id not in allowed:
        raise HTTPException(403, "A delivery team cannot create or access another team's assets")
    team_record(team_id)
    return team_id


def guard_target_environment(request: Request, environment: str, plane_id: str | None, action: str) -> None:
    """Freeze calendar and protected-environment policy for the environment a change moves a deployment into."""
    if getattr(request.state, "approved_change", False) is True:
        return  # an executed change request passed both checks for this environment
    from . import change_control, governance
    governance.require_target_scopes(request, environment, ("deploy",), action)
    change_control.guard_environment_change(request, environment, plane_id, action)


def require_application_manager(request: Request) -> dict[str, Any]:
    caller = identity(request)
    if caller.get("teamId") != TECHNOLOGY_TEAM_ID and "Application Manager" not in caller.get("roles", []):
        raise HTTPException(403, "Application Viewer access is read-only")
    return caller


def visible_assets(request: Request, values: list[dict], requested: str | None = None) -> list[dict]:
    caller = identity(request)
    allowed = access.caller_teams(caller, request_method(request))
    if allowed is None:
        return [item for item in values if not requested or item.get("teamId", TECHNOLOGY_TEAM_ID) == requested]
    if requested:
        allowed = allowed & {requested}
    return [item for item in values if item.get("teamId", TECHNOLOGY_TEAM_ID) in allowed]


def require_asset(request: Request, item: dict) -> dict:
    caller = identity(request)
    allowed = access.caller_teams(caller, request_method(request))
    if allowed is not None and item.get("teamId", TECHNOLOGY_TEAM_ID) not in allowed:
        # Use 404 so asset identifiers cannot be probed across teams.
        raise HTTPException(404, "Asset not found")
    return item


def require_application_write(request: Request, item: dict) -> dict:
    require_asset(request, item); caller = identity(request)
    if not access.can(caller, item.get("teamId", TECHNOLOGY_TEAM_ID), "write"):
        raise HTTPException(403, "Application Viewer access is read-only")
    return item


def team_can_use_namespace(team_id: str, data_plane_id: str, namespace: str) -> bool:
    if team_id == TECHNOLOGY_TEAM_ID: return True
    if data_plane_id == "localhost" and not ALLOW_DELIVERY_TEAMS_ON_LOCALHOST:
        # Fail closed even for scopes saved before this restriction existed.
        return False
    team = team_record(team_id)
    return any(scope.get("dataPlaneId") in (data_plane_id, "*") and scope.get("namespace") in (namespace, "*") for scope in team.get("namespaceScopes", []))


# Credential guessing: after FAILED_AUTH_LIMIT *different* wrong keys from one
# client address within the window, that address gets 429 for every keyed
# request (a right key included, so a guesser cannot test candidates). A
# revoked key that a console or agent keeps presenting counts once, so it never
# locks out other users behind the same address. Requests without a key are
# not counted. MINA_ADMIN_AUTH_FAILURE_LIMIT=0 disables the throttle.
FAILED_AUTH_LIMIT = max(0, int(env_value("MINA_ADMIN_AUTH_FAILURE_LIMIT", "30")))
FAILED_AUTH_WINDOW_SECONDS = 300
FAILED_AUTH: dict[str, dict[str, float]] = {}  # address -> {key fingerprint: monotonic time}; METRICS_LOCK


def auth_retry_after(client: str) -> float:
    """Seconds until ``client`` may present credentials again (0 when allowed)."""
    if not FAILED_AUTH_LIMIT:
        return 0
    with METRICS_LOCK:
        current = time.monotonic()
        recent = {key: stamp for key, stamp in FAILED_AUTH.get(client, {}).items() if current - stamp < FAILED_AUTH_WINDOW_SECONDS}
        if recent:
            FAILED_AUTH[client] = recent
        else:
            FAILED_AUTH.pop(client, None)
        return FAILED_AUTH_WINDOW_SECONDS - (current - min(recent.values())) if len(recent) >= FAILED_AUTH_LIMIT else 0


def record_auth_failure(client: str, credential: str) -> None:
    if not FAILED_AUTH_LIMIT:
        return
    with METRICS_LOCK:
        if len(FAILED_AUTH) > 10000 and client not in FAILED_AUTH:
            FAILED_AUTH.clear()  # bounded memory under an address-spraying attack
        FAILED_AUTH.setdefault(client, {})[hashlib.sha256(credential.encode()).hexdigest()[:24]] = time.monotonic()


# Routes that must answer without a credential: the health probe and the
# directory sign-in form (realms.py throttles failed sign-ins by itself).
PUBLIC_API_PATHS = frozenset({"/api/health", "/api/auth/login", "/api/auth/realms"})
# The console is plain static files with inline event handlers, so scripts and
# styles need 'unsafe-inline'. The policy still blocks every external script,
# style, frame, plugin and form target, and stops other sites from framing it.
CONSOLE_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
               "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; object-src 'none'; "
               "frame-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")


@app.middleware("http")
async def authenticate(request: Request, call_next):
    if sandbox_access.covers(request.url.path):
        # Sandbox deployments need no sign-in when the Admin allows them; nothing else skips it.
        refused = await asyncio.to_thread(sandbox_access.refusal, request)
        if refused is not None:
            return refused
    elif request.url.path.startswith("/api/") and request.url.path not in PUBLIC_API_PATHS:
        credential = (request.headers.get("x-control-plane-key") or request.headers.get("x-admin-key") or "").strip()
        presented = bool(credential)
        client = request.client.host if request.client else "unknown"
        wait = auth_retry_after(client) if presented else 0
        if wait:
            return JSONResponse(status_code=429, content={"detail": "Too many failed sign-in attempts from this address; retry later"},
                                headers={"Retry-After": str(max(1, math.ceil(wait)))})
        # Identity lookups read state files under STATE_LOCK. Run them in a
        # worker thread so a long lock holder never stalls the event loop.
        request.state.identity = await asyncio.to_thread(lambda: agent_identity(request) or resolve_identity(request))
        if not request.state.identity:
            if presented and await asyncio.to_thread(admin_account.refuses, credential):
                return JSONResponse(status_code=401, content={"detail": admin_account.TEAM_KEYS_OFF})
            if presented:
                record_auth_failure(client, credential)
            return JSONResponse(status_code=401, content={"detail": "A valid Control Plane credential is required"})
        if request.state.identity.get("teamKind") == "delivery":
            teams = await asyncio.to_thread(read_json, TEAMS_FILE, [])
            request.state.identity, refusal = section_access.authorize(request.state.identity, request.method, request.url.path, teams)
            if refusal:
                return JSONResponse(status_code=403, content={"detail": refusal})
        CURRENT_IDENTITY.set(request.state.identity)  # audit() records directory users by name
    response = await call_next(request)
    if not request.url.path.startswith("/api/") and "content-security-policy" not in response.headers:
        response.headers["Content-Security-Policy"] = CONSOLE_CSP
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
    if request.url.path.startswith("/api/"):
        with METRICS_LOCK:  # never STATE_LOCK on the event loop
            REQUEST_METRICS["total"] += 1
            if response.status_code >= 400:
                REQUEST_METRICS["errors"] += 1
                REQUEST_METRICS["recentErrors"].append({"time": now(), "method": request.method, "path": request.url.path, "status": response.status_code})
                REQUEST_METRICS["recentErrors"] = REQUEST_METRICS["recentErrors"][-200:]
            # Count by route template: concrete paths (one key per deployment
            # id, or per probed URL) made this map grow without bound.
            route = request.scope.get("route")
            key = f"{request.method} {getattr(route, 'path', None) or '(unmatched)'}"
            REQUEST_METRICS["routes"][key] = REQUEST_METRICS["routes"].get(key, 0) + 1
    return response


def secret_cipher() -> Fernet:
    with STATE_LOCK:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        configured = env_value("MINA_ADMIN_SECRET_KEY", "").encode()
        if configured:
            return Fernet(base64.urlsafe_b64encode(hashlib.sha256(configured).digest()))
        if not KEY_FILE.exists():
            KEY_FILE.write_bytes(Fernet.generate_key())
            try:
                KEY_FILE.chmod(0o600)
            except OSError:
                pass
        return Fernet(KEY_FILE.read_bytes().strip())


def package_environments(manifest: dict) -> list[str]:
    values = manifest.get("environments") or ([manifest.get("environment")] if manifest.get("environment") else [])
    return [str(value) for value in values if value]


def required_secrets(manifest: dict, environment: str) -> list[str]:
    grouped = manifest.get("secretKeysByEnvironment") or {}
    values = grouped.get(environment) if isinstance(grouped, dict) else None
    return sorted(set(values if isinstance(values, list) else manifest.get("secretKeys") or []))


def checked_name(name: str) -> str:
    normalized = str(PurePosixPath(name.replace("\\", "/")))
    path = PurePosixPath(normalized)
    if normalized in ('', '.') or normalized.startswith("/") or ".." in path.parts or re.match(r"^[A-Za-z]:", normalized):
        raise ValueError(f"Unsafe package path: {name}")
    for component in path.parts:
        if (component.endswith((' ', '.')) or any(ord(char) < 32 or char in ':<>"|?*' for char in component)
                or component.split('.')[0].upper() in {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)), *(f'LPT{i}' for i in range(1, 10))}):
            raise ValueError(f"Unsafe package path: {name}")
    return normalized


def validate_manifest(manifest: Any, names: set[str]) -> dict:
    if not isinstance(manifest, dict) or manifest.get("format") != "mina-deployment":
        raise ValueError("manifest.json is not a MINA deployment descriptor")
    # Studio 2.x deployment archives use manifest format version 2. The
    # archive layout and required descriptor files remain compatible with the
    # Administrator's version-1 validator, so reject only unknown versions.
    if int(manifest.get("formatVersion", 0)) not in (1, 2):
        raise ValueError(f"Unsupported package formatVersion {manifest.get('formatVersion')!r}")
    for field in ("artifact", "version", "applicationName", "target"):
        if not str(manifest.get(field, "")).strip():
            raise ValueError(f"manifest.json is missing {field}")
    if manifest["target"] not in {"on-prem", "cloud"}:
        raise ValueError("target must be on-prem or cloud")
    python_source = manifest.get("pythonSource")
    if python_source is not None:
        if not isinstance(python_source, dict) or python_source.get("entrypoint") not in {"application/python/project.py", "application/main.py"}:
            raise ValueError("Python source package has an invalid entrypoint")
        entrypoint = python_source["entrypoint"]
        if entrypoint not in names:
            raise ValueError(f"Python source package is missing {entrypoint}")
        if entrypoint == "application/main.py":
            if python_source.get("formatVersion") != 2 or manifest.get("runtime") != "python-async-standalone":
                raise ValueError("Raw Python package has invalid runtime metadata")
            forbidden = [name for name in names if name.startswith("application/") and not name.endswith(".py")]
            if forbidden:
                raise ValueError(f"Raw Python application contains non-Python files: {', '.join(forbidden[:3])}")
            required_files = ("application/__init__.py", "application/project.py", "application/engine/models.py", "application/engine/runtime.py") if python_source.get('mode') == 'engine' else ("application/__init__.py", "application/config.py", "application/core.py", "application/registry.py")
            for required in required_files:
                if required not in names: raise ValueError(f"Raw Python package is missing {required}")
        task_inventory = manifest.get("taskInventory")
        if not isinstance(task_inventory, list):
            raise ValueError("Python source package is missing taskInventory")
        known_task_ids = {str(task.get("id") or "") for task in task_inventory if isinstance(task, dict)}
        missing = [task_id for task_id in manifest.get("includedTaskIds") or [] if task_id not in known_task_ids]
        if missing: raise ValueError(f"Python source task inventory is missing: {', '.join(missing)}")
    elif "application/project.json" not in names:
        raise ValueError("application/project.json is missing")
    environments = package_environments(manifest)
    if not environments:
        raise ValueError("The package does not declare an environment profile")
    if python_source is None:
        missing = [task_id for task_id in manifest.get("includedTaskIds") or [] if f"application/tasks/{task_id}.json" not in names]
        if missing:
            raise ValueError(f"Task artifacts are missing: {', '.join(missing)}")
    manifest["environments"] = environments
    manifest["secretKeysByEnvironment"] = {environment: required_secrets(manifest, environment) for environment in environments}
    return manifest


def inspect_archive(body: bytes) -> tuple[dict, list[tuple[str, bytes]]]:
    if len(body) > MAX_PACKAGE_BYTES: raise ValueError('Package exceeds the configured upload limit')
    entries: list[tuple[str, bytes]] = []
    expanded = 0
    names = set()
    def unique(name):
        canonical = name.casefold()
        if canonical in names: raise ValueError(f'Duplicate package path: {name}')
        names.add(canonical)
    memory = io.BytesIO(body)
    if body[:2] == b"PK":
        with zipfile.ZipFile(memory) as archive:
            members = [entry for entry in archive.infolist() if not entry.is_dir()]
            if len(members) > MAX_MEMBERS:
                raise ValueError("Package contains too many files")
            for member in members:
                name = checked_name(member.filename)
                unique(name)
                if (member.external_attr >> 16) & 0o170000 == 0o120000:
                    raise ValueError(f'Package contains a prohibited symbolic link: {name}')
                expanded += member.file_size
                if expanded > MAX_EXPANDED_BYTES:
                    raise ValueError("Expanded package exceeds the configured limit")
                entries.append((name, archive.read(member)))
    else:
        with tarfile.open(fileobj=memory, mode="r|*") as archive:
            for count, member in enumerate(archive, start=1):
                if count > MAX_MEMBERS:
                    raise ValueError("Package contains too many files")
                if member.issym() or member.islnk() or member.isdev():
                    raise ValueError(f"Package contains a prohibited entry: {member.name}")
                if member.isfile():
                    name = checked_name(member.name)
                    unique(name)
                    expanded += member.size
                    if expanded > MAX_EXPANDED_BYTES:
                        raise ValueError("Expanded package exceeds the configured limit")
                    source = archive.extractfile(member)
                    entries.append((name, source.read() if source else b""))
    names = [name for name, _ in entries]
    if len(names) != len(set(names)):
        raise ValueError("Package contains duplicate file paths")
    descriptor = next((value for name, value in entries if name == "manifest.json"), None)
    if descriptor is None:
        raise ValueError("manifest.json is missing")
    return validate_manifest(json.loads(descriptor), set(names)), entries


def package_inventory() -> list[dict]:
    with STATE_LOCK:
        return _package_inventory()


def _package_inventory() -> list[dict]:
    values = read_json(PACKAGES_FILE, [])
    changed = False
    for value in values:
        if not value.get("teamId"): value["teamId"] = TECHNOLOGY_TEAM_ID; changed = True
        if not value.get("storagePath"):
            artifact, version = str(value.get("packageId", ":")).split(":", 1)
            value["storagePath"] = str(Path(artifact) / version); changed = True
    known = {(value.get("teamId"), value.get("packageId")) for value in values}
    discovered = False
    # Only package roots are deployable. Embedded assets can also contain manifests.
    teams = {team["id"] for team in read_json(TEAMS_FILE, [])} | {TECHNOLOGY_TEAM_ID}
    indexed = {Path(value["storagePath"]) for value in values}
    # Discovering package folders copied in by hand walked and stat-ed the
    # whole package store on every call (most API requests and agent polls).
    # Scan when the index or team list changed, and otherwise at most every
    # PACKAGE_SCAN_SECONDS.
    scan_key = (str(PACKAGES_DIR), file_signature(PACKAGES_FILE), file_signature(TEAMS_FILE))
    scan = scan_key != PACKAGE_SCAN.get("key") or time.monotonic() - PACKAGE_SCAN.get("at", 0) >= PACKAGE_SCAN_SECONDS
    for pattern in ("*/*/manifest.json", "*/*/*/manifest.json") if scan else ():
        for descriptor in PACKAGES_DIR.glob(pattern):
            relative = descriptor.parent.relative_to(PACKAGES_DIR)
            if relative in indexed or not descriptor.is_file():
                continue
            team_id = relative.parts[0] if len(relative.parts) == 3 else TECHNOLOGY_TEAM_ID
            if team_id not in teams or (len(relative.parts) == 3 and (descriptor.parent.parent / "manifest.json").is_file()):
                continue
            manifest = read_json(descriptor, {})
            if not isinstance(manifest, dict) or manifest.get("format") != "mina-deployment":
                continue
            artifact, version = relative.parts[-2:]
            package_id = f"{artifact}:{version}"
            if (team_id, package_id) in known:
                continue
            known.add((team_id, package_id))
            manifest.update(packageId=package_id, teamId=team_id, storagePath=str(relative), receivedAt=datetime.fromtimestamp(descriptor.stat().st_mtime, timezone.utc).isoformat(), status="VALIDATED", environments=package_environments(manifest))
            values.append(manifest)
            discovered = True
    if discovered or changed:
        write_json(PACKAGES_FILE, values)
    if scan:
        PACKAGE_SCAN.update(key=(str(PACKAGES_DIR), file_signature(PACKAGES_FILE), file_signature(TEAMS_FILE)), at=time.monotonic())
    return sorted(values, key=lambda value: value.get("receivedAt", ""), reverse=True)


PACKAGE_SCAN_SECONDS = 30
PACKAGE_SCAN: dict[str, Any] = {}  # {"key": index signature, "at": monotonic time}; STATE_LOCK


def file_signature(path: Path) -> tuple[int, int] | None:
    try:
        status = path.stat()
    except OSError:
        return None
    return status.st_mtime_ns, status.st_size

PACKAGE_PATHS: dict[tuple[str, str], tuple[float, Path]] = {}  # (package store, storage path) -> (checked at, resolved path)
PACKAGE_PATH_SECONDS = 5


def stored_package_path(item: dict) -> Path:
    # Resolving asks the file system twice per call. Pages that visit every
    # deployment did that thousands of times for a handful of packages.
    key = (str(PACKAGES_DIR), str(item.get("storagePath", "")))
    known = PACKAGE_PATHS.get(key)
    if known and time.monotonic() - known[0] < PACKAGE_PATH_SECONDS:
        return known[1]
    target = (PACKAGES_DIR / item.get("storagePath", "")).resolve()
    root = PACKAGES_DIR.resolve()
    if root not in target.parents or len(target.relative_to(root).parts) not in (2, 3): raise HTTPException(400, "Invalid package storage path")
    if len(PACKAGE_PATHS) > 5000:
        PACKAGE_PATHS.clear()
    PACKAGE_PATHS[key] = (time.monotonic(), target)
    return target

def package_task_inventory(item: dict) -> list[dict]:
    generated = item.get("taskInventory")
    if isinstance(generated, list): return generated
    root, tasks = stored_package_path(item) / "application" / "tasks", []
    if not root.exists(): return tasks
    starter_ids = set(item.get("starterTaskIds") or [])
    for descriptor in sorted(root.glob("*.json")):
        value = read_json(descriptor, {})
        task_id = str(value.get("id") or descriptor.stem)
        activities = value.get("activities") if isinstance(value.get("activities"), list) else []
        tasks.append({"id":task_id, "name":value.get("name") or task_id, "kind":value.get("kind") or ("starter" if task_id in starter_ids else "subtask"),
                      "starter":task_id in starter_ids or value.get("kind") == "starter", "activityCount":len(activities),
                      "activities":[{"id":activity.get("id"), "name":activity.get("name"), "type":activity.get("type")} for activity in activities]})
    return tasks


def ensure_local_machine() -> None:
    machines = read_json(MACHINES_FILE, [])
    if any(machine.get("id") == "localhost" for machine in machines):
        return
    machines.append({"id": "localhost", "name": "Local data plane", "host": "127.0.0.1", "driver": "command", "type": "on-premises", "region": "local", "namespaces": ["default"], "tags": ["local", "on-premises"], "status": "ONLINE", "tunnelStatus": "CONNECTED", "capacity": 20, "runtimeConfigured": bool(RUNTIME_COMMAND), "lastHeartbeat": now(), "createdAt": now()})
    write_json(MACHINES_FILE, machines)


def ensure_control_plane_defaults() -> None:
    ensure_local_machine()
    teams = read_json(TEAMS_FILE, [])
    if not any(item.get("id") == TECHNOLOGY_TEAM_ID for item in teams):
        teams.append({"id":TECHNOLOGY_TEAM_ID, "name":"Technology Team", "kind":"technology", "description":"Owns and governs the MINA Control Plane", "controlPlaneAccess":True, "namespaceScopes":[{"dataPlaneId":"*", "namespace":"*"}], "status":"ACTIVE", "createdAt":now(), "updatedAt":now()})
        write_json(TEAMS_FILE, teams)
    capabilities = read_json(CAPABILITIES_FILE, [])
    if not any(item.get("id") == "integration-runtime-local" for item in capabilities):
        capabilities.append({"id":"integration-runtime-local", "name":"Integration Runtime", "type":"integration-runtime", "version":"1.0.0", "dataPlaneId":"localhost", "namespace":"default", "state":"PROVISIONED", "health":"RUNNING", "tags":["core"], "createdAt":now(), "updatedAt":now()})
        write_json(CAPABILITIES_FILE, capabilities)
    principals = read_json(PRINCIPALS_FILE, [])
    if not principals:
        write_json(PRINCIPALS_FILE, [{"id":"local-owner", "name":"Local Owner", "type":"user", "teamId":TECHNOLOGY_TEAM_ID, "permissions":[{"role":"Owner", "scope":"control-plane", "resourceId":"*"}], "status":"ACTIVE", "createdAt":now()}])
    else:
        changed = False
        for principal in principals:
            if not principal.get("teamId"): principal["teamId"] = TECHNOLOGY_TEAM_ID; changed = True
        if changed: write_json(PRINCIPALS_FILE, principals)


def data_plane_inventory() -> list[dict]:
    values = [public_machine(item) for item in machine_inventory()]
    capabilities = read_json(CAPABILITIES_FILE, [])
    deployments = [item for item in read_json(DEPLOYMENTS_FILE, []) if item.get("state") != "UNDEPLOYED"]
    reserved, applications = Counter(), Counter()
    capability_counts = Counter(capability.get("dataPlaneId") for capability in capabilities)
    for deployment in deployments:
        applications[deployment.get("dataPlaneId") or deployment.get("machine")] += 1
        if deployment.get("state") in {"RUNNING", "DEPLOYED"}:
            reserved[deployment.get("dataPlaneId") or deployment.get("machine")] += int(deployment.get("desiredInstances") or 1)
    for item in values:
        item.setdefault("type", "on-premises" if item.get("id") == "localhost" else "agent")
        item.setdefault("region", "local")
        item.setdefault("namespaces", ["default"])
        item.setdefault("tags", [])
        item.setdefault("tunnelStatus", "CONNECTED" if item.get("status") == "ONLINE" else "DISCONNECTED")
        item["capabilityCount"] = capability_counts[item.get("id")]
        item["applicationCount"] = applications[item.get("id")]
        item["reservedInstances"] = reserved[item["id"]]
        item["freeSlots"] = max(0, int(item.get("capacity") or 0) - item["reservedInstances"])
        if item["id"] == "localhost" and LOCAL_SYSTEM_SAMPLE:
            telemetry = item.get("telemetry") or {}
            item["telemetry"] = {**telemetry, "system": {**(telemetry.get("system") or {}), **LOCAL_SYSTEM_SAMPLE}}
    return values


class DeploymentTarget(BaseModel):
    lookupSourceId: str | None = None
    lookupSourceRevision: int | None = Field(default=None, ge=0)
    packageId: str
    teamId: str | None = None
    environment: str
    machine: str = "localhost"
    dataPlaneId: str | None = None
    capabilityId: str | None = None
    namespace: str = "default"
    instances: int = Field(default=1, ge=1, le=100)


class DeploymentRequest(DeploymentTarget):
    secrets: dict[str, str] = Field(default_factory=dict)


class DeploymentPreflightRequest(DeploymentTarget):
    configuredSecretNames: list[str] = Field(default_factory=list)


class MachineRequest(BaseModel):
    id: str | None = None
    name: str
    host: str
    capacity: int = Field(default=10, ge=1, le=10000)
    driver: str = "agent"


class DataPlaneRequest(BaseModel):
    id: str | None = None
    name: str
    type: str = "kubernetes"
    host: str = ""
    region: str = "local"
    namespaces: list[str] = Field(default_factory=lambda: ["default"])
    tags: list[str] = Field(default_factory=list)
    capacity: int = Field(default=20, ge=1, le=10000)
    driver: str = "agent"
    environments: list[str] = Field(default_factory=list)
    acceptDeployments: bool = True
    provisionRuntime: bool = False


class CapabilityRequest(BaseModel):
    name: str
    type: str = "integration-runtime"
    version: str = "1.0.0"
    dataPlaneId: str
    namespace: str = "default"
    tags: list[str] = Field(default_factory=list)


class ResourceRequest(BaseModel):
    name: str
    type: str
    dataPlaneId: str = "*"
    scope: str = "data-plane"
    configuration: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)


class PrincipalRequest(BaseModel):
    id: str | None = None
    name: str
    type: str = "user"
    teamId: str = TECHNOLOGY_TEAM_ID
    permissions: list[dict[str, str]] = Field(default_factory=list)
    # Directory group mappings (realms.py): enforced at sign-in and on every request.
    realmId: str | None = None
    groupDn: str | None = None
    roles: list[str] | None = None


class TeamTokenRequest(BaseModel):
    name: str = "Automation token"
    principalId: str | None = None
    roles: list[str] = Field(default_factory=lambda: ["Application Manager"])
    expiresAt: str | None = None


class TeamRequest(BaseModel):
    id: str | None = None
    name: str
    kind: str = "delivery"
    description: str = ""
    namespaceScopes: list[dict[str, str]] = Field(default_factory=list)
    sections: dict[str, str] | None = None  # area -> none | view | manage (section_access.py); None keeps the stored levels
    initialAccessKey: TeamTokenRequest | None = None


class SecretRequest(BaseModel):
    values: dict[str, str]

class ProfileUpdateRequest(BaseModel):
    values: list[dict[str, Any]]
    redeploy: bool = False

class DeploymentConfigurationRequest(BaseModel):
    packageId: str | None = None
    environment: str | None = None
    instances: int | None = Field(default=None, ge=1, le=100)
    secrets: dict[str, str] = Field(default_factory=dict)
    redeploy: bool = True
    healthCheckEnabled: bool | None = None
    restartOnFailure: bool | None = None
    rolling: bool = False


class RevertConfigurationRequest(DeploymentConfigurationRequest):
    """A revert that also changes the package version; ``starterStates`` is not part of the public API."""
    starterStates: dict[str, str] | None = None


class ActivityMetricsSettings(BaseModel):
    enabled: bool


class ActivityMetricsBatch(BaseModel):
    source: str = Field(min_length=1, max_length=240)
    instance: str = Field(min_length=1, max_length=160)
    start: int = Field(ge=0, le=2**62)
    end: int = Field(ge=0, le=2**62)
    events: list[dict[str, Any]] = Field(max_length=4096)


def metrics_path():
    return DATA_DIR / 'activity-metrics.sqlite3'


def metrics_collection_supported(item):
    plane_id = item.get('dataPlaneId') or item.get('machine')
    return not any(plane['id'] == plane_id and plane.get('type') == 'kubernetes' for plane in data_plane_inventory())


def collect_local_activity_metrics():
    path = metrics_path()
    if not path.exists():
        return
    for item in read_json(DEPLOYMENTS_FILE, []):
        if (item.get('dataPlaneId') or item.get('machine')) != 'localhost':
            continue
        deployment_id = item['id']
        if not activity_metrics.settings(path, deployment_id)['hasHistory']:
            continue
        cursors = activity_metrics.offsets(path, deployment_id)
        for log in LOGS_DIR.glob(f'{deployment_id[:8]}-*.log'):
            if not log.resolve().is_relative_to(LOGS_DIR.resolve()):
                continue
            for _ in range(activity_metric_wire.MAX_BATCHES_PER_LOG):
                batch = activity_metric_wire.read_batch(log, log.stem, cursors)
                if batch is None:
                    break
                cursors[batch['source']] = activity_metrics.ingest(path, deployment_id, batch)


ACTIVITY_METRICS_RETENTION_DAYS = max(1, int(env_value("MINA_ADMIN_ACTIVITY_METRICS_RETENTION_DAYS", "30")))
METRICS_PRUNE_INTERVAL_SECONDS = 3600


def prune_activity_metrics() -> int:
    """Drop timing rows older than the retention window (the table grew forever)."""
    path = metrics_path()
    if not path.exists():
        return 0
    cutoff = (datetime.now(timezone.utc) - timedelta(days=ACTIVITY_METRICS_RETENTION_DAYS)).isoformat(timespec="microseconds")
    return activity_metrics.prune(path, cutoff)


async def activity_metrics_loop():
    pruned_at = 0.0
    while True:
        try:
            await asyncio.to_thread(collect_local_activity_metrics)
            if time.monotonic() - pruned_at >= METRICS_PRUNE_INTERVAL_SECONDS:
                pruned_at = time.monotonic()
                await asyncio.to_thread(prune_activity_metrics)
        except Exception:
            logging.getLogger(__name__).exception('Local activity metric collection failed')
        await asyncio.sleep(2)


async def deployment_health_loop():
    while True:
        await asyncio.sleep(HEALTH_INTERVAL_SECONDS)
        try:
            await asyncio.to_thread(reconcile_instances)
            await asyncio.to_thread(sample_deployment_health)
        except Exception:
            logging.getLogger(__name__).exception("Deployment health sampling failed")


@app.on_event("startup")
async def initialize() -> None:
    for directory in (DATA_DIR, PACKAGES_DIR, STAGING_DIR, LOGS_DIR):
        directory.mkdir(parents=True, exist_ok=True)
    FAILED_AUTH.clear()
    PACKAGE_SCAN.clear()
    remove_stale_temporary_files()
    ensure_control_plane_defaults()
    migrate_deployment_names()
    clear_interrupted_rollouts()
    reconcile_instances()
    await asyncio.to_thread(sample_deployment_health)
    app.state.activity_metrics_task = asyncio.create_task(activity_metrics_loop())
    app.state.deployment_health_task = asyncio.create_task(deployment_health_loop())


@app.on_event('shutdown')
async def stop_monitoring():
    tasks = [getattr(app.state, name, None) for name in ('activity_metrics_task', 'deployment_health_task')]
    tasks = [task for task in tasks if task is not None]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    try:
        flush_heartbeats()  # liveness and telemetry kept in memory survive a restart
    except OSError:
        logging.getLogger(__name__).exception("Could not write the machine inventory at shutdown")


@app.get("/api/health")
def health(request: Request):
    # Unauthenticated probes get liveness only: the inventory counts are
    # reconnaissance data and computing them scanned the package store.
    if not (agent_identity(request) or resolve_identity(request)):
        return {"status": "ok", "component": "mina-control-plane", "uptimeSeconds": int(time.time() - STARTED_AT)}
    deployments = read_json(DEPLOYMENTS_FILE, [])
    planes = data_plane_inventory()
    return {"status": "ok", "component": "mina-control-plane", "version": ADMIN_VERSION, "uptimeSeconds": int(time.time() - STARTED_AT), "runtimeAdapterConfigured": bool(RUNTIME_COMMAND), "dataPlanes": len(planes), "onlineDataPlanes": len([item for item in planes if item.get("status") == "ONLINE"]), "capabilities": len(read_json(CAPABILITIES_FILE, [])), "packages": len(package_inventory()), "deployments": len([item for item in deployments if item.get("state") != "UNDEPLOYED"]), "failedDeployments": len([item for item in deployments if item.get("state") == "FAILED"])}


@app.get("/api/session")
def session(request: Request):
    caller = identity(request)
    return {**caller, "team":team_record(caller["teamId"]), "sections":section_access.effective(caller, read_json(TEAMS_FILE, []))}


@app.get("/api/control-plane/overview")
def control_plane_overview(request: Request):
    require_technology(request)
    planes, capabilities = data_plane_inventory(), read_json(CAPABILITIES_FILE, [])
    deployments = [item for item in deployment_inventory() if item.get("state") != "UNDEPLOYED"]
    state_counts: dict[str, int] = {}
    for item in deployments: state_counts[item.get("state", "UNKNOWN")] = state_counts.get(item.get("state", "UNKNOWN"), 0) + 1
    return {"controlPlane":{"name":"MINA", "mode":"self-hosted", "version":ADMIN_VERSION, "region":"local", "status":"RUNNING"}, "teams":{"total":len([item for item in read_json(TEAMS_FILE, []) if item.get('status') == 'ACTIVE']), "delivery":len([item for item in read_json(TEAMS_FILE, []) if item.get('kind') == 'delivery' and item.get('status') == 'ACTIVE'])}, "dataPlanes":{"total":len(planes), "running":len([item for item in planes if item.get("status") == "ONLINE"]), "warning":len([item for item in planes if item.get("status") == "REGISTERED"]), "critical":len([item for item in planes if item.get("status") == "OFFLINE"])}, "capabilities":{"total":len(capabilities), "running":len([item for item in capabilities if item.get("health") == "RUNNING"])}, "applications":{"packages":len(package_inventory()), "deployments":len(deployments), "runningInstances":sum(len(item.get("instances", [])) for item in deployments), "states":state_counts}, "recentActivity":audit_inventory(12)}


@app.get("/api/packages")
def list_packages(request: Request, teamId: str | None = None):
    if teamId: requested_asset_team(request, teamId)
    return visible_assets(request, package_inventory(), teamId)


def integration_library_inventory():
    root = DATA_DIR / 'integration-libraries'
    return [entry for path in sorted(root.glob('*/*/*/release.json')) if (entry := read_json(path, None))]


@app.get('/api/integration-libraries')
def list_integration_libraries(request: Request, teamId: str | None = None):
    if teamId:
        requested_asset_team(request, teamId)
    return visible_assets(request, integration_library_inventory(), teamId)


@app.post('/api/integration-libraries')
async def upload_integration_library(request: Request, file: UploadFile = File(...), teamId: str | None = None):
    require_application_manager(request)
    team = requested_asset_team(request, teamId)
    body = await file.read(library_catalog.MAX_ARCHIVE_BYTES + 1)
    try:
        release = await asyncio.to_thread(library_catalog.describe, body)
    except (ValueError, RuntimeError, zipfile.BadZipFile) as error:
        raise HTTPException(400, str(error)) from error
    directory = DATA_DIR / 'integration-libraries' / safe(team) / release['id'] / release['version']
    descriptor = directory / 'release.json'
    with STATE_LOCK:
        existing = read_json(descriptor, None)
        if existing:
            if existing.get('sha256') != release['sha256']:
                raise HTTPException(409, 'This Integration Library version has different content.')
            if existing.get('protected') and not release['protected']:
                raise HTTPException(409, 'Republish this version as a protected Integration Library.')
            if (directory / 'library.mlib').is_file() and bool(existing.get('protected')) == release['protected']:
                return existing
        directory.mkdir(parents=True, exist_ok=True)
        item = {**release, 'teamId': team}
        temporary = directory / f'{uuid4().hex}.tmp'
        try:
            temporary.write_bytes(body)
            temporary.replace(directory / 'library.mlib')
            write_json(descriptor, item)
        finally:
            temporary.unlink(missing_ok=True)
    audit('integration-library.publish', f"{release['id']}:{release['version']}", actor=identity(request)['name'], team_id=team)
    return item


@app.get('/api/integration-libraries/{library_id}/{version}/archive')
def download_integration_library(library_id: str, version: str, request: Request, teamId: str | None = None):
    items = list_integration_libraries(request, teamId)
    matches = [item for item in items if item['id'] == library_id and item['version'] == version]
    if len(matches) != 1:
        raise HTTPException(409 if matches else 404, 'Select one team with the requested Integration Library release.')
    archive = DATA_DIR / 'integration-libraries' / safe(matches[0]['teamId']) / library_id / version / 'library.mlib'
    if not archive.is_file():
        raise HTTPException(404, 'The Integration Library archive is missing. Republish this version to restore it.')
    return Response(archive.read_bytes(), media_type='application/zip',
                    headers={'Content-Disposition': f'attachment; filename="{library_id}-{version}.mlib"'})


@app.get("/api/packages/{artifact}/{version}")
def get_package(artifact: str, version: str, request: Request, teamId: str | None = None):
    item = package_for_request(artifact, version, request, teamId)
    return {**item, "tasks": package_task_inventory(item)}


def package_revision(item: dict, packages: list[dict] | None = None) -> str | None:
    """Content revision of a deployment's stored package.

    Changes when the package content changes (re-upload with overwrite, or a
    different version) and when *this* deployment adopts an edited
    environment profile through a redeploy/start (packageConfigurationRevision).
    Profile edits saved without redeploy, and edits to other environments,
    leave it unchanged so running remote workers are not restarted."""
    team = item.get("teamId", TECHNOLOGY_TEAM_ID)
    package = next((value for value in (package_inventory() if packages is None else packages)
                    if value.get("packageId") == item.get("packageId") and value.get("teamId", TECHNOLOGY_TEAM_ID) == team), None)
    if not package:
        return None
    marker = "|".join(str(value or "") for value in (package.get("sha256"), package.get("receivedAt"),
                                                      item.get("packageConfigurationRevision")))
    return hashlib.sha256(marker.encode()).hexdigest()[:32]


def agent_deployment_record(plane_id: str, deployment_id: str | None = None):
    deployments = [item for item in deployment_inventory() if (item.get("dataPlaneId") or item.get("machine")) == plane_id]
    packages = package_inventory()
    if deployment_id:
        item = next((value for value in deployments if value.get("id") == deployment_id), None)
        if not item: raise HTTPException(404, "Deployment not found")
        item = dict(item); item["secrets"] = worker_secret_values(item)
        item["packageRevision"] = package_revision(item, packages); return item
    output = []
    path = metrics_path()
    # Loaded once per poll: every agent poll used to re-read the secret store,
    # the key, each package manifest and open SQLite once per deployment.
    store, cipher, manifests = read_json(SECRETS_FILE, {}), secret_cipher(), {}
    history = activity_metrics.history_deployments(path)
    with prod_common.batch():
        for item in deployments:
            record = {**item, 'secrets': worker_secret_values(item, store, cipher), 'packageRevision': package_revision(item, packages)}
            if lookup_names(item, manifests):
                record['runtimeLookups'] = lookup_document(item)
            if item['id'] in history:
                record['activityMetricOffsets'] = activity_metrics.offsets(path, item['id'])
            for hook in AGENT_RECORD_HOOKS:
                hook(record)
            output.append(record)
    return output


@app.get("/api/data-planes/{plane_id}/agent/deployments")
def agent_deployments(plane_id: str, request: Request):
    require_runtime_agent(request, plane_id)
    return plain_json(agent_deployment_record(plane_id))


@app.get("/api/data-planes/{plane_id}/agent/deployments/{deployment_id}/package")
def agent_package(plane_id: str, deployment_id: str, request: Request):
    require_runtime_agent(request, plane_id)
    item = agent_deployment_record(plane_id, deployment_id)
    if item.get("state") == "UNDEPLOYED": raise HTTPException(404, "Deployment is undeployed")
    root = deployment_package_path(item)
    if not root.exists(): raise HTTPException(404, "Deployment package is not available")
    body, digest = agent_package_archive(root, item.get("packageRevision"))
    return Response(body, media_type="application/zip", headers={"Content-Disposition": f"attachment; filename={safe(item.get('id', deployment_id))}.zip", "x-mina-package-sha256": digest,
                                                                 "x-mina-package-revision": item.get("packageRevision") or ""})


# Agents download the same package zip for every worker restart and every
# agent that hosts it. Building it deflates every file again; cache the zip per
# package directory, keyed by the package revision and the name, size and
# modification time of every input file, so any change rebuilds it.
AGENT_PACKAGE_CACHE: "OrderedDict[str, tuple[tuple, bytes, str]]" = OrderedDict()
AGENT_PACKAGE_CACHE_ENTRIES = 16
AGENT_PACKAGE_CACHE_BYTES = 256 * 1024 * 1024
AGENT_PACKAGE_CACHE_LOCK = threading.Lock()


def agent_package_inputs(root: Path) -> list[tuple[str, Path, int, int]]:
    """(archive name, path, size, mtime_ns) of every regular file below ``root``.

    os.scandir returns the size and modification time with the directory
    listing on Windows, so checking a cached archive costs no stat per file."""
    files = []
    pending = [(root, "")]
    while pending:
        directory, prefix = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                name = f"{prefix}{entry.name}"
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    pending.append((Path(entry.path), f"{name}/"))
                elif entry.is_file(follow_symlinks=False) and name.casefold() != "deployment-state.json":
                    status = entry.stat(follow_symlinks=False)
                    files.append((name, Path(entry.path), status.st_size, status.st_mtime_ns))
    return sorted(files)


def build_agent_package_archive(root: Path, files: list[tuple[str, Path, int, int]]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, path, _size, _modified in files:
            archive.write(path, name)
    return buffer.getvalue()


def remember_agent_package(key: str, fingerprint: tuple, body: bytes, digest: str) -> None:
    with AGENT_PACKAGE_CACHE_LOCK:
        AGENT_PACKAGE_CACHE[key] = (fingerprint, body, digest)
        AGENT_PACKAGE_CACHE.move_to_end(key)
        while len(AGENT_PACKAGE_CACHE) > AGENT_PACKAGE_CACHE_ENTRIES or (
                len(AGENT_PACKAGE_CACHE) > 1 and sum(len(value[1]) for value in AGENT_PACKAGE_CACHE.values()) > AGENT_PACKAGE_CACHE_BYTES):
            AGENT_PACKAGE_CACHE.popitem(last=False)


def agent_package_archive(root: Path, revision: str | None = None) -> tuple[bytes, str]:
    """The deployment package as a zip and its SHA-256, rebuilt only when an input changed."""
    files = agent_package_inputs(root)
    fingerprint = (revision or "", *((name, size, modified) for name, _path, size, modified in files))
    key = str(root.resolve())
    with AGENT_PACKAGE_CACHE_LOCK:
        cached = AGENT_PACKAGE_CACHE.get(key)
        if cached is not None and cached[0] == fingerprint:
            AGENT_PACKAGE_CACHE.move_to_end(key)
            return cached[1], cached[2]
    body = build_agent_package_archive(root, files)
    digest = hashlib.sha256(body).hexdigest()
    remember_agent_package(key, fingerprint, body, digest)
    return body, digest


@app.post("/api/data-planes/{plane_id}/agent/deployments/{deployment_id}/report")
def agent_deployment_report(plane_id: str, deployment_id: str, request: Request, payload: dict[str, Any]):
    require_runtime_agent(request, plane_id)
    if "instances" in payload:
        instances = payload["instances"]
        if (not isinstance(instances, list) or len(instances) > 100 or
                any(not isinstance(worker, dict) or not isinstance(worker.get("id"), str) or not REPORTED_ID.fullmatch(worker["id"]) for worker in instances)):
            raise HTTPException(422, "Agent reports must contain a list of up to 100 identified workers")
    if "state" in payload and payload["state"] not in ("DEPLOYED", "RUNNING", "STOPPED", "FAILED", "UNDEPLOYED"):
        raise HTTPException(422, "Invalid reported deployment state")
    if "health" in payload and payload["health"] is not None and not isinstance(payload["health"], dict):
        raise HTTPException(422, "Agent health reports must be objects")
    # Everything below is rendered by the administrator console. Normalize
    # agent-supplied values to enums, numbers and bounded text.
    payload = dict(payload)
    if "instances" in payload:
        # A worker listed twice counted twice as running; its last row wins.
        payload["instances"] = list({worker["id"]: reported_instance(worker) for worker in payload["instances"]}.values())
    for key in ("message", "lastError"):
        if key in payload: payload[key] = reported_text(payload[key])
    with STATE_LOCK:
        deployments = read_json(DEPLOYMENTS_FILE, []); item = next((value for value in deployments if value.get("id") == deployment_id and (value.get("dataPlaneId") or value.get("machine")) == plane_id), None)
        if not item:
            notify_agent_report(plane_id, deployment_id, None, payload, False)
            raise HTTPException(404, "Deployment not found")
        if ('runtimeGeneration' in payload and payload['runtimeGeneration'] != item.get('runtimeGeneration')) or (
            item.get('state') in {'STOPPED', 'UNDEPLOYED'} and payload.get('state') != item['state']
        ) or (payload.get('state') == 'UNDEPLOYED' and item.get('state') != 'UNDEPLOYED'):  # only the Control Plane undeploys
            notify_agent_report(plane_id, deployment_id, item, payload, False)
            return item  # A heartbeat from the previous process must not undo a lifecycle command.
        notify_agent_report(plane_id, deployment_id, item, payload, True)
        before = report_fingerprint(item)
        for key in ("state", "instances", "message", "lastError"):
            if key in payload: item[key] = payload[key]
        if isinstance(payload.get("health"), dict): item["healthReport"] = {**reported_health(payload["health"]), 'checkedAt': now()}
        migrated = item.pop("remoteLogs", None) is not None
        if isinstance(payload.get("logs"), list): save_remote_logs(deployment_id, reported_logs(payload["logs"]))
        # Agents report every few seconds. Rewriting the whole inventory for
        # unchanged reports serialized every API call behind STATE_LOCK; persist
        # real changes at once and volatile telemetry (usage, checkedAt) at most
        # every REPORT_PERSIST_SECONDS, well inside the stale-health window.
        persisted = REPORT_PERSISTED.get(deployment_id)
        if (migrated or before != report_fingerprint(item) or persisted is None
                or persisted[0] != item.get("runtimeGeneration")
                or time.monotonic() - persisted[1] >= REPORT_PERSIST_SECONDS):
            item["updatedAt"] = now(); write_json(DEPLOYMENTS_FILE, deployments)
            REPORT_PERSISTED[deployment_id] = (item.get("runtimeGeneration"), time.monotonic())
        return item


REPORT_PERSIST_SECONDS = max(1, min(60, AGENT_HEALTH_STALE_SECONDS // 6))
REPORT_PERSISTED: dict[str, tuple[Any, float]] = {}


def report_fingerprint(item: dict) -> str:
    """Agent-reported values that matter to operators, without volatile usage numbers or timestamps."""
    health = item.get("healthReport") or {}
    return json.dumps([item.get("state"), item.get("message"), item.get("lastError"),
                       [(worker.get("id"), worker.get("state"), worker.get("pid"), worker.get("ordinal"))
                        for worker in item.get("instances") or [] if isinstance(worker, dict)],
                       {key: value for key, value in health.items() if key != "checkedAt"}], sort_keys=True, default=str)


def remote_logs_path(deployment_id: str) -> Path:
    return DATA_DIR / "remote-logs" / f"{safe(deployment_id)}.json"


def save_remote_logs(deployment_id: str, logs: list[dict]) -> None:
    """Agent log tails live outside deployments.json (up to 800 KB per deployment)."""
    path = remote_logs_path(deployment_id)
    if read_json(path, None) != logs:
        write_json(path, logs)


def load_remote_logs(item: dict) -> list:
    path = remote_logs_path(item["id"])
    if path.is_file():
        return read_json(path, [])
    return item.get("remoteLogs", [])  # records written before logs moved out


@app.post('/api/data-planes/{plane_id}/agent/deployments/{deployment_id}/activity-metrics')
def ingest_activity_metrics(plane_id: str, deployment_id: str, payload: ActivityMetricsBatch, request: Request):
    require_runtime_agent(request, plane_id)
    if not any(item['id'] == deployment_id and (item.get('dataPlaneId') or item.get('machine')) == plane_id
               for item in read_json(DEPLOYMENTS_FILE, [])):
        raise HTTPException(404, 'Deployment not found on this data plane')
    path = metrics_path()
    if not activity_metrics.settings(path, deployment_id)['hasHistory']:
        raise HTTPException(409, 'Activity metrics collection has not been enabled for this deployment')
    if not 0 < payload.end - payload.start <= activity_metric_wire.CHUNK_BYTES + activity_metric_wire.OVERSIZE_BYTES:
        raise HTTPException(422, 'Invalid metrics log range')
    return {'offset': activity_metrics.ingest(path, deployment_id, payload.model_dump())}


def _commit_package_change(destination: Path, stage: Path | None, inventory: list[dict]) -> None:
    """Caller holds STATE_LOCK. Keep rollback data outside the version namespace."""
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    backup = STAGING_DIR / uuid4().hex
    if destination.exists():
        destination.replace(backup)
    try:
        if stage is not None:
            stage.replace(destination)
        write_json(PACKAGES_FILE, inventory)
    except Exception:
        if stage is not None and not stage.exists():
            destination.replace(stage)
        if backup.exists():
            backup.replace(destination)
        raise
    if backup.exists():
        shutil.rmtree(backup, ignore_errors=True)


@app.delete("/api/packages/{artifact}/{version}")
def delete_package(artifact: str, version: str, request: Request, teamId: str | None = None):
    with STATE_LOCK:
        return _delete_package(artifact, version, request, teamId)


def _delete_package(artifact, version, request, teamId):
    require_application_manager(request)
    artifact, version = safe(artifact), safe(version)
    package_id = f"{artifact}:{version}"
    candidates_all = package_inventory()
    package = package_for_request(artifact, version, request, teamId, inventory=candidates_all)
    asset_team = package.get("teamId", TECHNOLOGY_TEAM_ID)
    active = [item for item in read_json(DEPLOYMENTS_FILE, []) if item.get("packageId") == package_id and item.get("teamId", TECHNOLOGY_TEAM_ID) == asset_team and item.get("state") != "UNDEPLOYED"]
    if active:
        raise HTTPException(409, "Undeploy every deployment that uses this package first")
    from . import change_requests
    change = change_requests.needed_packages().get((asset_team, package_id))
    if change:
        raise HTTPException(409, f"Change request '{change.get('title')}' ({change.get('status')}) needs this package. Complete or cancel it first")
    destination = stored_package_path(package)
    remaining = [item for item in candidates_all if (item["teamId"], item["packageId"]) != (asset_team, package_id)]
    _commit_package_change(destination, None, remaining)
    caller = identity(request); audit("package.delete", package_id, actor=caller["name"], team_id=asset_team)
    record_revision("package", package_id, "package.delete", {"deleted":True}, actor=caller["name"], team_id=asset_team)
    return {"deleted": True, "packageId": package_id}


@app.post("/api/packages")
async def upload_package(request: Request, file: UploadFile = File(...), teamId: str | None = None, overwrite: bool = False):
    require_application_manager(request)
    asset_team = await asyncio.to_thread(requested_asset_team, request, teamId)
    if (file.filename or '').lower().endswith('.ifpkg'):
        raise HTTPException(400, "Unsupported deployment package. Export the project as .mpkg.")
    body = await file.read(MAX_PACKAGE_BYTES + 1)
    if len(body) > MAX_PACKAGE_BYTES:
        raise HTTPException(413, f"Package exceeds {MAX_PACKAGE_BYTES // 1024 // 1024} MB")
    # Inspection, extraction and the locked inventory commit are blocking:
    # keep them off the event loop so other requests continue to be served.
    return await asyncio.to_thread(store_uploaded_package, request, file, body, asset_team, overwrite)


def store_uploaded_package(request: Request, file: UploadFile, body: bytes, asset_team: str, overwrite: bool):
    stage = STAGING_DIR / uuid4().hex
    try:
        manifest, entries = inspect_archive(body)
        artifact, version = safe(manifest["artifact"]), safe(manifest["version"])
        checked_name(artifact)
        checked_name(version)
        stage.mkdir(parents=True)
        for name, content in entries:
            target = stage.joinpath(*PurePosixPath(name).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        destination = PACKAGES_DIR / asset_team / artifact / version
        record = {**manifest, "packageId": f"{artifact}:{version}", "teamId":asset_team, "storagePath":str(Path(asset_team) / artifact / version), "receivedAt": now(), "status": "VALIDATED", "sha256": hashlib.sha256(body).hexdigest(), "archiveBytes": len(body), "expandedBytes": sum(len(value) for _, value in entries), "fileCount": len(entries), "sourceFile": file.filename or "deployment.mpkg"}
        with STATE_LOCK:
            inventory = package_inventory()
            for item in inventory:
                if item["teamId"] != asset_team or item["packageId"].casefold() != record["packageId"].casefold():
                    continue
                if (item["packageId"] != record["packageId"] or
                        (item.get("artifact", artifact), item.get("version", version)) != (manifest["artifact"], manifest["version"])):
                    raise HTTPException(409, "Package name and version conflict with an existing storage path")
                # A version is immutable while deployments use it; otherwise
                # replacing it needs an explicit overwrite request.
                in_use = [value["id"] for value in read_json(DEPLOYMENTS_FILE, [])
                          if value.get("packageId") == record["packageId"] and value.get("teamId", TECHNOLOGY_TEAM_ID) == asset_team
                          and value.get("state") != "UNDEPLOYED"]
                if in_use:
                    raise HTTPException(409, f"Package {record['packageId']} is used by {len(in_use)} active deployment(s). Upload a new version instead of overwriting it.")
                if not overwrite:
                    raise HTTPException(409, f"Package {record['packageId']} already exists. Upload a new version, or confirm overwrite to replace it.")
                # Upgraded deployments may still refer to the original two-level layout.
                destination = stored_package_path(item)
                record["storagePath"] = item["storagePath"]
            remaining = [item for item in inventory if (item["teamId"], item["packageId"]) != (asset_team, record["packageId"])]
            if len(remaining) == len(inventory):  # a new version, not a replacement
                for guard in PACKAGE_GUARDS:
                    guard(asset_team)
            destination.parent.mkdir(parents=True, exist_ok=True)
            _commit_package_change(destination, stage, remaining + [record])
            caller = identity(request); audit("package.upload", record["packageId"], detail=f"Validated {len(entries)} files; sha256={record['sha256']}", actor=caller["name"], team_id=asset_team)
            record_revision("package", record["packageId"], "package.upload", {"sha256":record["sha256"], "environments":record.get("environments", []), "starterTaskIds":record.get("starterTaskIds", []), "fileCount":record.get("fileCount")}, actor=caller["name"], team_id=asset_team, detail=file.filename or "deployment.mpkg")
        return record
    except HTTPException:
        raise
    except Exception as exc:
        caller = identity(request); audit("package.upload", outcome="failure", detail=str(exc), actor=caller["name"], team_id=asset_team)
        raise HTTPException(400, f"Invalid MINA deployment package: {exc}") from exc
    finally:
        if stage.exists():
            shutil.rmtree(stage)


# An agent is OFFLINE after this many seconds without a heartbeat. Raise it with
# MINA_ADMIN_PLANE_OFFLINE_SECONDS when agents poll slower than every 30 s.
PLANE_OFFLINE_SECONDS = max(15, int(env_value("MINA_ADMIN_PLANE_OFFLINE_SECONDS", "90")))


def machine_inventory():
    with STATE_LOCK:
        return checked_machine_inventory()


def checked_machine_inventory():
    ensure_local_machine()
    machines = read_json(MACHINES_FILE, [])
    changed = False
    current = datetime.now(timezone.utc)
    for machine in machines:
        if machine.get("id") == "localhost" or machine.get("status") != "ONLINE":
            continue
        try:
            age = (current - datetime.fromisoformat(machine["lastHeartbeat"])).total_seconds()
        except (KeyError, TypeError, ValueError):
            age = 999999
        if age > PLANE_OFFLINE_SECONDS:
            machine["status"] = "OFFLINE"
            changed = True
    if changed:
        write_json(MACHINES_FILE, machines)
    return machines


@app.get("/api/machines")
def list_machines(request: Request):
    require_technology(request)
    return [public_machine(item) for item in machine_inventory()]


@app.post("/api/machines")
def register_machine(payload: MachineRequest, request: Request):
    require_technology(request)
    machine_id = safe(payload.id or payload.name.lower())
    if payload.driver not in {"agent", "command"}:
        raise HTTPException(400, "driver must be agent or command")
    with STATE_LOCK:
        machines = read_json(MACHINES_FILE, [])
        if any(item.get("id") == machine_id for item in machines):
            raise HTTPException(409, "Machine already exists")
        item = payload.model_dump()
        item.update(id=machine_id, type="agent", region="local", namespaces=["default"], tags=[], status="REGISTERED", tunnelStatus="DISCONNECTED", runtimeConfigured=False, lastHeartbeat=now(), createdAt=now())
        machines.append(item)
        write_json(MACHINES_FILE, machines)
        audit("machine.register", machine_id, detail=payload.host)
        return item


def record_machine_heartbeat(machine_id: str, machines: list[dict] | None = None):
    """Mark a machine online. With ``machines`` the caller writes the inventory."""
    with STATE_LOCK:
        persist = machines is None
        machines = read_json(MACHINES_FILE, []) if machines is None else machines
        item = next((value for value in machines if value.get("id") == machine_id), None)
        if not item:
            raise HTTPException(404, "Machine not found")
        item.update(status="ONLINE", tunnelStatus="CONNECTED", runtimeConfigured=True, lastHeartbeat=now())
        if persist:
            write_json(MACHINES_FILE, machines)
        return item


@app.post("/api/machines/{machine_id}/heartbeat")
def machine_heartbeat(machine_id: str, request: Request):
    require_technology(request)
    return public_machine(record_machine_heartbeat(machine_id))


@app.get("/api/data-planes")
def list_data_planes(request: Request):
    require_technology(request)
    return data_plane_inventory()


@app.get('/api/deployment-targets')
def deployment_targets(request: Request, teamId: str | None = None):
    caller = identity(request)
    team_id = requested_asset_team(request, teamId)
    planes = []
    allowed = set()
    for plane in data_plane_inventory():
        namespaces = [namespace for namespace in plane.get('namespaces', [])
                      if team_can_use_namespace(team_id, plane['id'], namespace)]
        if namespaces:
            allowed.update((plane['id'], namespace) for namespace in namespaces)
            planes.append({**{key: plane.get(key) for key in ('id', 'name', 'type', 'capacity', 'status')}, 'namespaces': namespaces})
            planes[-1].update({key: plane[key] for key in ('freeSlots', 'environments', 'acceptDeployments') if key in plane})
            system = (plane.get("telemetry") or {}).get("system") or plane
            planes[-1]["resources"] = {key: system.get(key) for key in ("cpuPercent", "memoryPercent", "memoryAvailableBytes")}
    capabilities = [{key: item.get(key) for key in ('id', 'name', 'dataPlaneId', 'namespace', 'type', 'version', 'health')}
                    for item in read_json(CAPABILITIES_FILE, []) if (item.get('dataPlaneId'), item.get('namespace')) in allowed
                    and item.get('type') == 'integration-runtime']
    return {'dataPlanes': planes, 'capabilities': capabilities, 'teamId': team_id,
            'canDeploy': caller['teamId'] == TECHNOLOGY_TEAM_ID or 'Application Manager' in caller.get('roles', [])}


@app.post("/api/data-planes")
def register_data_plane(payload: DataPlaneRequest, request: Request):
    require_technology(request)
    if payload.type not in {"kubernetes", "on-premises", "agent"}:
        raise HTTPException(400, "Data plane type must be kubernetes, on-premises, or agent")
    plane_id = safe(payload.id or payload.name.lower())
    if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name) for name in [plane_id, *payload.namespaces]) or not payload.namespaces:
        raise HTTPException(400, "Machine and namespace IDs must start with a letter or digit and use letters, digits, hyphens or underscores")
    with STATE_LOCK:
        machines = read_json(MACHINES_FILE, [])
        if any(item.get("id") == plane_id for item in machines): raise HTTPException(409, "Data plane already exists")
        key = "mina-agent_" + secrets.token_urlsafe(32)
        item = payload.model_dump(exclude={"provisionRuntime"})
        item.update(id=plane_id, status="REGISTERED", tunnelStatus="DISCONNECTED", runtimeConfigured=False,
                    agentKeyHash=token_hash(key), lastHeartbeat=None, createdAt=now(), updatedAt=now())
        machines.append(item)
        write_json(MACHINES_FILE, machines)
        if payload.provisionRuntime:
            for namespace in dict.fromkeys(payload.namespaces):
                provision_capability(CapabilityRequest(name="Integration Runtime", dataPlaneId=plane_id, namespace=namespace), request)
        audit("data-plane.register", plane_id, detail=f"{payload.type} / {payload.region}")
        return JSONResponse({**public_machine(item), "agentKey": key}, headers={"Cache-Control": "no-store"})


def public_machine(item: dict) -> dict:
    output = {key: value for key, value in item.items() if key not in {"agentKeyHash", "registrationToken"}}
    if item.get("id") != "localhost" and not item.get("agentKeyHash"):
        output["agentKeyWarning"] = LEGACY_AGENT_KEY_WARNING
    return output


@app.post("/api/data-planes/{plane_id}/agent-key")
def issue_agent_key(plane_id: str, request: Request):
    require_technology(request)
    with STATE_LOCK:
        machines = read_json(MACHINES_FILE, [])
        item = next((value for value in machines if value.get("id") == plane_id and plane_id != "localhost"), None)
        if not item: raise HTTPException(404, "Remote machine not found")
        key = "mina-agent_" + secrets.token_urlsafe(32)
        item["agentKeyHash"] = token_hash(key)
        write_json(MACHINES_FILE, machines)
        audit("data-plane.agent-key.issue", plane_id, actor=identity(request)["name"])
        return JSONResponse({"id": plane_id, "agentKey": key}, headers={"Cache-Control": "no-store"})


@app.get("/api/data-planes/{plane_id}")
def get_data_plane(plane_id: str, request: Request):
    require_technology(request)
    item = next((value for value in data_plane_inventory() if value.get("id") == plane_id), None)
    if not item: raise HTTPException(404, "Data plane not found")
    return {**item, "capabilities":[value for value in read_json(CAPABILITIES_FILE, []) if value.get("dataPlaneId") == plane_id], "resources":[value for value in read_json(RESOURCES_FILE, []) if value.get("dataPlaneId") in (plane_id, "*")]}


@app.put("/api/data-planes/{plane_id}")
def update_data_plane(plane_id: str, payload: DataPlaneRequest, request: Request):
    with STATE_LOCK:
        return apply_data_plane_update(plane_id, payload, request)


def apply_data_plane_update(plane_id: str, payload: DataPlaneRequest, request: Request):
    require_technology(request)
    machines = read_json(MACHINES_FILE, [])
    item = next((value for value in machines if value.get("id") == plane_id), None)
    if not item: raise HTTPException(404, "Data plane not found")
    if payload.id and safe(payload.id) != plane_id: raise HTTPException(400, "The data-plane id cannot be changed")
    if payload.type not in {"kubernetes", "on-premises", "agent"}: raise HTTPException(400, "Data plane type must be kubernetes, on-premises, or agent")
    # Same rule as registration: namespaces become Kubernetes names, file paths and scope keys.
    if not payload.namespaces or any(not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name) for name in payload.namespaces):
        raise HTTPException(400, "Namespace IDs must start with a letter or digit and use letters, digits, hyphens or underscores")
    removed = set(item.get("namespaces", [])) - set(payload.namespaces)
    active = [value for value in read_json(DEPLOYMENTS_FILE, []) if (value.get("dataPlaneId") or value.get("machine")) == plane_id and value.get("state") != "UNDEPLOYED" and value.get("namespace") in removed]
    if active: raise HTTPException(409, "Cannot remove namespaces used by active deployments")
    if any(scope.get("dataPlaneId") == plane_id and scope.get("namespace") in removed
           for team in read_json(TEAMS_FILE, []) if team.get("status") == "ACTIVE"
           for scope in team.get("namespaceScopes", [])):
        raise HTTPException(409, "Remove delivery team assignments before removing their namespaces")
    item.update(name=payload.name, type=payload.type, host=payload.host, region=payload.region, namespaces=payload.namespaces,
                tags=payload.tags, capacity=payload.capacity, driver=item.get("driver") if plane_id == "localhost" else payload.driver,
                environments=payload.environments, acceptDeployments=payload.acceptDeployments, updatedAt=now())
    write_json(MACHINES_FILE, machines); audit("data-plane.update", plane_id)
    return public_machine(item)


@app.post("/api/data-planes/{plane_id}/heartbeat")
def data_plane_heartbeat(plane_id: str, request: Request, payload: dict[str, Any] | None = None):
    with STATE_LOCK:
        return apply_data_plane_heartbeat(plane_id, request, payload)


def apply_data_plane_heartbeat(plane_id: str, request: Request, payload: dict[str, Any] | None):
    require_runtime_agent(request, plane_id)
    payload = payload or {}
    if "telemetry" in payload:
        telemetry = payload["telemetry"]
        if not isinstance(telemetry, dict) or any(not isinstance(telemetry.get(key, {}), dict) for key in ("system", "execution")):
            raise HTTPException(422, "Telemetry system and execution fields must be objects")
    machines = read_json(MACHINES_FILE, [])
    before = copy.deepcopy(next((value for value in machines if value.get("id") == plane_id), None))
    item = record_machine_heartbeat(plane_id, machines)  # written at most once, below
    # Agents may report host capacity and execution counters in addition to
    # their liveness signal. Keep the telemetry document so the operator
    # console can show what the runtime is actually consuming, normalized to
    # numbers and bounded text because agents are untrusted.
    # A heartbeat reports health and capacity only.  The data-plane namespace
    # list is deployment topology managed through the Control Plane/UI.  Do
    # not let an older agent INI overwrite it on every heartbeat.
    for key in ("runtimeVersion", "agentVersion"):
        if key in payload: item[key] = reported_text(payload[key], 64)
    for key in ("cpuPercent", "memoryPercent", "memoryUsedBytes", "memoryAvailableBytes", "memoryTotalBytes", "diskPercent", "diskFreeBytes", "loadAverage", "processCount", "availableCapacity"):
        if key in payload: item[key] = reported_number(payload[key])
    if "telemetry" in payload: item["telemetry"] = reported_telemetry(payload["telemetry"])
    payload = {**payload, **({"telemetry": item["telemetry"]} if "telemetry" in payload else {})}
    stored = item
    persisted = persist_heartbeat(plane_id, before, item)
    if persisted:
        write_json(MACHINES_FILE, machines)
    record_heartbeat_write(plane_id, persisted, item)
    if any(key in payload for key in ("cpuPercent", "memoryPercent", "diskPercent", "processCount", "telemetry")):
        system = payload.get("telemetry", {}).get("system", {}) if isinstance(payload.get("telemetry"), dict) else {}
        sample = {"time": now(), **{key: reported_number(system.get(key, payload.get(key)))
                                    for key in ("cpuPercent", "memoryPercent", "diskPercent", "processCount")}}
        with STATE_LOCK:
            history = read_json(TELEMETRY_FILE, {})
            recent = history.get(plane_id, [])
            previous = recent[-1]["time"] if recent else None
            if not previous or (datetime.fromisoformat(sample["time"].replace("Z", "+00:00")) - datetime.fromisoformat(previous.replace("Z", "+00:00"))).total_seconds() >= 15:
                history[plane_id] = (recent + [sample])[-720:]
                write_json(TELEMETRY_FILE, history)
    # A capability is provisioned before its agent may be online. Reconcile
    # existing capabilities whenever the data-plane heartbeat arrives so they
    # do not remain permanently PENDING after the agent has connected.
    capabilities = read_json(CAPABILITIES_FILE, [])
    capability_changed = False
    for capability in capabilities:
        if capability.get("dataPlaneId") != plane_id: continue
        next_health = "RUNNING" if stored.get("status") == "ONLINE" else "PENDING"
        if capability.get("health") != next_health:
            capability["health"] = next_health; capability["updatedAt"] = now(); capability_changed = True
    if capability_changed: write_json(CAPABILITIES_FILE, capabilities)
    reports = payload.get("deploymentHealth") or {}
    if isinstance(reports, list): reports = {str(value.get("deploymentId")):value for value in reports if isinstance(value, dict) and value.get("deploymentId")}
    if isinstance(reports, dict) and reports:
        deployments, changed = read_json(DEPLOYMENTS_FILE, []), False
        for deployment in deployments:
            report = reports.get(deployment.get("id"))
            if not isinstance(report, dict) or (deployment.get("dataPlaneId") or deployment.get("machine")) != plane_id: continue
            # As for deployment reports: a late heartbeat must not describe a deployment that is
            # already stopped or removed (its health returned with the next start).
            if deployment.get("state") in {"STOPPED", "UNDEPLOYED"}: continue
            if "runtimeGeneration" in report and report["runtimeGeneration"] != deployment.get("runtimeGeneration"): continue
            health_status = str(report.get("status") or "UNKNOWN").upper()
            if health_status not in {"HEALTHY", "DEGRADED", "UNHEALTHY", "UNKNOWN"}: continue
            previous_health = deployment.get("healthReport") or {}
            previous_starters = deployment.get("reportedStarterStates")
            health_report = {"status":health_status, "message":reported_text(report.get("message") or "Data-plane application health report"), "checkedAt":now()}
            if isinstance(report.get("starterStates"), dict):
                deployment["reportedStarterStates"] = {str(task)[:120]: reported_enum(value, REPORTED_STARTER_STATES)
                                                       for task, value in list(report["starterStates"].items())[:200]}
            try:
                fresh = datetime.now(timezone.utc) - token_expiry(previous_health.get("checkedAt")) < timedelta(seconds=REPORT_PERSIST_SECONDS)
            except (TypeError, ValueError, AttributeError):
                fresh = False
            # Unchanged reports are persisted only when the stored one is aging.
            if (fresh and previous_starters == deployment.get("reportedStarterStates")
                    and {key: previous_health.get(key) for key in ("status", "message")} == {key: health_report[key] for key in ("status", "message")}):
                continue
            deployment["healthReport"] = health_report
            changed = True
        if changed: write_json(DEPLOYMENTS_FILE, deployments)
    return public_machine(item)

@app.delete("/api/data-planes/{plane_id}")
def unregister_data_plane(plane_id: str, request: Request, force: bool = False):
    require_technology(request)
    if plane_id == "localhost": raise HTTPException(409, "The local data plane cannot be unregistered")
    with STATE_LOCK:
        active = [item for item in read_json(DEPLOYMENTS_FILE, []) if (item.get("dataPlaneId") or item.get("machine")) == plane_id and item.get("state") != "UNDEPLOYED"]
        if active and not force: raise HTTPException(409, "Undeploy applications from this data plane first")
        machines = read_json(MACHINES_FILE, [])
        if not any(item.get("id") == plane_id for item in machines): raise HTTPException(404, "Data plane not found")
        write_json(MACHINES_FILE, [item for item in machines if item.get("id") != plane_id])
        write_json(CAPABILITIES_FILE, [item for item in read_json(CAPABILITIES_FILE, []) if item.get("dataPlaneId") != plane_id])
        # Drop team namespace assignments for the removed plane so a later
        # plane registered with the same id does not inherit them.
        teams, teams_changed = read_json(TEAMS_FILE, []), False
        for team in teams:
            if team.get("id") == TECHNOLOGY_TEAM_ID: continue
            scopes = [scope for scope in team.get("namespaceScopes", []) if scope.get("dataPlaneId") != plane_id]
            if len(scopes) != len(team.get("namespaceScopes", [])):
                team.update(namespaceScopes=scopes, updatedAt=now()); teams_changed = True
        if teams_changed: write_json(TEAMS_FILE, teams)
        # Its telemetry history (up to 720 samples) stayed in the shared file
        # forever and was shown again for a new plane registered with the id.
        history = read_json(TELEMETRY_FILE, {})
        if isinstance(history, dict) and history.pop(plane_id, None) is not None: write_json(TELEMETRY_FILE, history)
        audit("data-plane.unregister", plane_id, detail=f"force={force}")
        return {"deleted":True, "dataPlaneId":plane_id}


@app.get("/api/capabilities")
def list_capabilities(request: Request, dataPlaneId: str | None = None):
    require_technology(request)
    values = read_json(CAPABILITIES_FILE, [])
    return [item for item in values if not dataPlaneId or item.get("dataPlaneId") == dataPlaneId]


@app.post("/api/capabilities")
@locked
def provision_capability(payload: CapabilityRequest, request: Request):
    require_technology(request)
    plane = next((item for item in data_plane_inventory() if item.get("id") == payload.dataPlaneId), None)
    if not plane: raise HTTPException(404, "Data plane not found")
    if payload.namespace not in plane.get("namespaces", ["default"]): raise HTTPException(400, "Namespace is not registered on the selected data plane")
    capability_id = safe(f"{payload.type}-{payload.dataPlaneId}-{payload.namespace}")
    values = read_json(CAPABILITIES_FILE, [])
    if any(item.get("id") == capability_id for item in values): raise HTTPException(409, "Capability is already provisioned")
    item = payload.model_dump(); item.update(id=capability_id, state="PROVISIONED", health="RUNNING" if plane.get("status") == "ONLINE" else "PENDING", createdAt=now(), updatedAt=now())
    values.append(item); write_json(CAPABILITIES_FILE, values); audit("capability.provision", capability_id, detail=payload.dataPlaneId)
    return item


@app.put("/api/capabilities/{capability_id}")
@locked
def update_capability(capability_id: str, payload: CapabilityRequest, request: Request):
    require_technology(request)
    values = read_json(CAPABILITIES_FILE, [])
    item = next((value for value in values if value.get("id") == capability_id), None)
    if not item: raise HTTPException(404, "Capability not found")
    if safe(f"{payload.type}-{payload.dataPlaneId}-{payload.namespace}") != capability_id: raise HTTPException(400, "Capability type, data plane, and namespace are immutable; delete and provision a new capability")
    plane = next((value for value in data_plane_inventory() if value.get("id") == payload.dataPlaneId), None)
    if not plane: raise HTTPException(404, "Data plane not found")
    if payload.namespace not in plane.get("namespaces", ["default"]): raise HTTPException(400, "Namespace is not registered on the selected data plane")
    item.update(name=payload.name, version=payload.version, tags=payload.tags, updatedAt=now())
    write_json(CAPABILITIES_FILE, values); audit("capability.update", capability_id)
    return item


@app.delete("/api/capabilities/{capability_id}")
@locked
def deprovision_capability(capability_id: str, request: Request):
    require_technology(request)
    values = read_json(CAPABILITIES_FILE, []); item = next((value for value in values if value.get("id") == capability_id), None)
    if not item: raise HTTPException(404, "Capability not found")
    active = [value for value in read_json(DEPLOYMENTS_FILE, []) if value.get("capabilityId") == capability_id and value.get("state") != "UNDEPLOYED"]
    if active: raise HTTPException(409, "Undeploy applications using this capability first")
    write_json(CAPABILITIES_FILE, [value for value in values if value.get("id") != capability_id]); audit("capability.deprovision", capability_id)
    return {"deleted":True, "capabilityId":capability_id}


def resource_inventory(dataPlaneId: str | None = None):
    values = read_json(RESOURCES_FILE, [])
    return [item for item in values if not dataPlaneId or item.get("dataPlaneId") in (dataPlaneId, "*")]


@app.get("/api/resources")
def list_resources(request: Request, dataPlaneId: str | None = None):
    require_technology(request)
    return resource_inventory(dataPlaneId)


@app.post("/api/resources")
@locked
def create_resource(payload: ResourceRequest, request: Request):
    require_technology(request)
    if payload.type not in {"observability", "ingress", "storage", "secret-provider", "service-account"}: raise HTTPException(400, "Unsupported control-plane resource type")
    if payload.dataPlaneId != "*" and not any(item.get("id") == payload.dataPlaneId for item in data_plane_inventory()): raise HTTPException(404, "Data plane not found")
    item = payload.model_dump(); item.update(id=str(uuid4()), teamId=TECHNOLOGY_TEAM_ID, state="CONFIGURED", createdAt=now(), updatedAt=now())
    values = read_json(RESOURCES_FILE, []); values.append(item); write_json(RESOURCES_FILE, values); audit("resource.create", item["id"], detail=f"{payload.type} / {payload.dataPlaneId}")
    return item


@app.put("/api/resources/{resource_id}")
@locked
def update_resource(resource_id: str, payload: ResourceRequest, request: Request):
    require_technology(request)
    if payload.type not in {"observability", "ingress", "storage", "secret-provider", "service-account"}: raise HTTPException(400, "Unsupported control-plane resource type")
    if payload.dataPlaneId != "*" and not any(item.get("id") == payload.dataPlaneId for item in data_plane_inventory()): raise HTTPException(404, "Data plane not found")
    values = read_json(RESOURCES_FILE, []); item = next((value for value in values if value.get("id") == resource_id), None)
    if not item: raise HTTPException(404, "Resource not found")
    item.update(payload.model_dump(), updatedAt=now()); write_json(RESOURCES_FILE, values)
    audit("resource.update", resource_id, detail=f"{payload.type} / {payload.dataPlaneId}")
    return item


@app.delete("/api/resources/{resource_id}")
@locked
def delete_resource(resource_id: str, request: Request):
    require_technology(request)
    values = read_json(RESOURCES_FILE, [])
    if not any(item.get("id") == resource_id for item in values): raise HTTPException(404, "Resource not found")
    write_json(RESOURCES_FILE, [item for item in values if item.get("id") != resource_id]); audit("resource.delete", resource_id)
    return {"deleted":True, "resourceId":resource_id}


def checked_sections(value: dict[str, str] | None) -> dict[str, str]:
    try:
        return section_access.clean(value)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None


def validate_team_scopes(team_id: str, scopes: list[dict[str, str]],
                         existing: list[dict[str, str]] | None = None) -> list[dict[str, str]]:
    """Normalize scopes. ``existing`` (on update) grandfathers localhost scopes
    the team already had so it stays editable; only newly added ones are refused.
    team_can_use_namespace still denies their use unless the operator opts in."""
    kept = {(item.get("dataPlaneId"), item.get("namespace")) for item in (existing or [])}
    normalized = []
    for scope in scopes:
        plane_id, namespace = safe(scope.get("dataPlaneId", "")), safe(scope.get("namespace", ""))
        plane = next((item for item in data_plane_inventory() if item.get("id") == plane_id), None)
        if not plane: raise HTTPException(400, f"Unknown data plane in team scope: {plane_id}")
        if plane_id == "localhost" and not ALLOW_DELIVERY_TEAMS_ON_LOCALHOST and (plane_id, namespace) not in kept:
            # Local workers run as the Control Plane OS user and could read its
            # data directory (secrets, keys, tokens). Delivery teams need a
            # remote data plane unless the operator explicitly accepts this.
            raise HTTPException(400, "Delivery teams cannot use the local data plane: its workers run as the Control Plane user. "
                                     "Assign a remote data plane, or set MINA_ADMIN_ALLOW_DELIVERY_TEAMS_ON_LOCALHOST=1 to accept the shared trust boundary.")
        if namespace not in plane.get("namespaces", []): raise HTTPException(400, f"Namespace {namespace} is not registered on {plane_id}")
        normalized.append({"dataPlaneId":plane_id, "namespace":namespace})
    if len({(item["dataPlaneId"], item["namespace"]) for item in normalized}) != len(normalized):
        raise HTTPException(400, "A namespace can appear only once in a team's scope")
    for team in read_json(TEAMS_FILE, []):
        if team.get("id") in (team_id, TECHNOLOGY_TEAM_ID) or team.get("status") != "ACTIVE": continue
        occupied = {(item.get("dataPlaneId"), item.get("namespace")) for item in team.get("namespaceScopes", [])}
        overlap = occupied & {(item["dataPlaneId"], item["namespace"]) for item in normalized}
        if overlap:
            plane_id, namespace = next(iter(overlap))
            raise HTTPException(409, f"Namespace {namespace} on {plane_id} is already isolated for team {team.get('name')}")
    return normalized


@app.get("/api/teams")
def list_teams(request: Request):
    require_technology(request)
    packages, deployments = package_inventory(), read_json(DEPLOYMENTS_FILE, [])
    return [{**item, "packageCount":len([value for value in packages if value.get("teamId", TECHNOLOGY_TEAM_ID) == item.get("id")]), "deploymentCount":len([value for value in deployments if value.get("teamId", TECHNOLOGY_TEAM_ID) == item.get("id") and value.get("state") != "UNDEPLOYED"])} for item in read_json(TEAMS_FILE, [])]


@app.post("/api/teams")
def create_team(payload: TeamRequest, request: Request):
    require_technology(request)
    if payload.kind != "delivery": raise HTTPException(400, "Additional teams must be delivery teams")
    team_id = safe(payload.id or payload.name.lower())
    sections = checked_sections(payload.sections)
    if payload.initialAccessKey: admin_account.require_team_keys()
    with STATE_LOCK:
        teams = read_json(TEAMS_FILE, [])
        known = next((item for item in teams if item.get("id") == team_id), None)
        if known and known.get("status") == "DELETED":
            # Old principals, directory mappings and service accounts still name this ID: a new team must not inherit them.
            raise HTTPException(409, f"The team ID {team_id} belonged to a deleted team and cannot be used again. Choose another team ID.")
        if known: raise HTTPException(409, "Team already exists")
        scopes = validate_team_scopes(team_id, payload.namespaceScopes)
        if not scopes: raise HTTPException(400, "A delivery team requires at least one isolated data-plane namespace")
        item = payload.model_dump(exclude={'initialAccessKey'})
        item.update(id=team_id, kind="delivery", controlPlaneAccess=False, namespaceScopes=scopes, sections=sections, status="ACTIVE", createdAt=now(), updatedAt=now())
        key = new_team_key(team_id, payload.initialAccessKey) if payload.initialAccessKey else None
        if key:
            # The team must exist and be active before this key can authenticate.
            save_team_key(key[0])
        try:
            write_json(TEAMS_FILE, [*teams, item])
        except OSError:
            if key:
                write_json(TOKENS_FILE, [token for token in read_json(TOKENS_FILE, []) if token['id'] != key[0]['id']])
            raise
        audit("team.create", team_id, detail=payload.name)
        if key:
            audit("team.token.issue", key[0]['id'], detail=team_id)
            return JSONResponse({**item, 'initialAccessKey': key[1]}, headers={'Cache-Control': 'no-store'})
    return item


@app.put("/api/teams/{team_id}")
def update_team(team_id: str, payload: TeamRequest, request: Request):
    require_technology(request)
    if team_id == TECHNOLOGY_TEAM_ID: raise HTTPException(409, "The Technology Team is the permanent Control Plane owner")
    with STATE_LOCK:
        teams = read_json(TEAMS_FILE, []); item = next((value for value in teams if value.get("id") == team_id), None)
        if not item: raise HTTPException(404, "Team not found")
        scopes = validate_team_scopes(team_id, payload.namespaceScopes, item.get("namespaceScopes") or [])
        if not scopes: raise HTTPException(400, "A delivery team requires at least one isolated data-plane namespace")
        active = [value for value in read_json(DEPLOYMENTS_FILE, []) if value.get("teamId") == team_id and value.get("state") != "UNDEPLOYED" and not any(scope["dataPlaneId"] == (value.get("dataPlaneId") or value.get("machine")) and scope["namespace"] == value.get("namespace") for scope in scopes)]
        if active: raise HTTPException(409, "The new scope would orphan active team deployments")
        if payload.sections is not None: item["sections"] = checked_sections(payload.sections)
        item.update(name=payload.name, description=payload.description, namespaceScopes=scopes, updatedAt=now()); write_json(TEAMS_FILE, teams)
        audit("team.update", team_id, detail=", ".join(f"{name}: {level}" for name, level in (item.get("sections") or {}).items() if level != "manage"))
        return item


@app.delete("/api/teams/{team_id}")
def delete_team(team_id: str, request: Request):
    require_technology(request)
    if team_id == TECHNOLOGY_TEAM_ID: raise HTTPException(409, "The Technology Team cannot be removed")
    with STATE_LOCK:
        assets = [item for item in package_inventory() if item.get("teamId", TECHNOLOGY_TEAM_ID) == team_id]
        deployments = [item for item in read_json(DEPLOYMENTS_FILE, []) if item.get("teamId", TECHNOLOGY_TEAM_ID) == team_id and item.get("state") != "UNDEPLOYED"]
        if assets or deployments: raise HTTPException(409, "Remove the team's packages and deployments before deleting the team")
        teams = read_json(TEAMS_FILE, []); item = next((value for value in teams if value.get("id") == team_id), None)
        if not item: raise HTTPException(404, "Team not found")
        item.update(status="DELETED", updatedAt=now()); write_json(TEAMS_FILE, teams)
        tokens = read_json(TOKENS_FILE, []); [token.update(status="REVOKED", revokedAt=now()) for token in tokens if token.get("teamId") == team_id]; write_json(TOKENS_FILE, tokens)
        audit("team.delete", team_id); return {"deleted":True, "teamId":team_id}


def new_team_key(team_id: str, payload: TeamTokenRequest):
    allowed = {"Application Manager", "Application Viewer", "Release Approver"}  # Release Approver: promotions (production.py)
    if not payload.roles or any(role not in allowed for role in payload.roles): raise HTTPException(400, "Delivery tokens support Application Manager, Application Viewer or Release Approver roles")
    if payload.expiresAt:
        try:
            if token_expiry(payload.expiresAt) <= datetime.now(timezone.utc): raise ValueError()
        except (ValueError, TypeError): raise HTTPException(400, "expiresAt must be a future ISO-8601 timestamp with a timezone")
    else:
        # New credentials expire by default; tokens issued earlier without an
        # expiry keep working until they are revoked.
        payload = payload.model_copy(update={"expiresAt": (datetime.now(timezone.utc) + timedelta(days=TEAM_TOKEN_DEFAULT_DAYS)).isoformat(timespec="seconds")})
    raw = "ifcp_" + secrets.token_urlsafe(32); token_id = str(uuid4())
    item = {"id":token_id, "name":payload.name, "teamId":team_id, "principalId":payload.principalId or f"{team_id}-automation", "principalName":payload.name, "roles":payload.roles, "tokenHash":token_hash(raw), "status":"ACTIVE", "createdAt":now(), "expiresAt":payload.expiresAt}
    return item, {"id":token_id, "teamId":team_id, "token":raw, "shownOnce":True, "roles":payload.roles, "expiresAt":payload.expiresAt}


def save_team_key(item):
    write_json(TOKENS_FILE, [*read_json(TOKENS_FILE, []), item])


@app.get("/api/teams/{team_id}/tokens")
def list_team_tokens(team_id: str, request: Request):
    require_technology(request)
    team_record(team_id)
    return [{key: value for key, value in item.items() if key != 'tokenHash'}
            for item in read_json(TOKENS_FILE, []) if item.get('teamId') == team_id]


@app.post("/api/teams/{team_id}/tokens")
def issue_team_token(team_id: str, payload: TeamTokenRequest, request: Request):
    require_technology(request)
    if team_id == TECHNOLOGY_TEAM_ID: raise HTTPException(400, "Use MINA_ADMIN_API_KEY for Technology Team access")
    admin_account.require_team_keys()
    with STATE_LOCK:
        team_record(team_id)
        item, result = new_team_key(team_id, payload)
        save_team_key(item)
        audit("team.token.issue", item['id'], detail=team_id)
    return JSONResponse(result, headers={'Cache-Control': 'no-store'})


@app.delete("/api/teams/{team_id}/tokens/{token_id}")
def revoke_team_token(team_id: str, token_id: str, request: Request):
    require_technology(request)
    with STATE_LOCK:
        values = read_json(TOKENS_FILE, [])
        item = next((value for value in values if value.get("id") == token_id and value.get("teamId") == team_id), None)
        if not item: raise HTTPException(404, "Team token not found")
        item.update(status="REVOKED", revokedAt=now()); write_json(TOKENS_FILE, values); audit("team.token.revoke", token_id, detail=team_id)
    return {"revoked":True, "tokenId":token_id}


@app.get("/api/access/principals")
def list_principals(request: Request):
    require_technology(request)
    return read_json(PRINCIPALS_FILE, [])


def checked_principal(payload: PrincipalRequest) -> dict[str, Any]:
    """Validated principal fields. Directory group mappings (realmId + groupDn) are enforced by
    realms.py; other principals are descriptive records (see docs/CONTROL_PLANE_ACCESS.md)."""
    if payload.type not in {"user", "team", "idp-group"}: raise HTTPException(400, "Principal type must be user, team, or idp-group")
    team = team_record(payload.teamId)
    fields: dict[str, Any] = {"name": payload.name, "type": payload.type, "teamId": team["id"]}
    if payload.realmId:
        from . import realms
        if payload.type != "idp-group": raise HTTPException(400, "Only idp-group principals map directory groups")
        realms.realm_record(payload.realmId)
        if not (payload.groupDn or "").strip(): raise HTTPException(400, "A directory group DN is required")
        roles = realms.checked_roles(team["id"], payload.roles or [item.get("role") for item in payload.permissions if item.get("role")])
        fields.update(realmId=payload.realmId, groupDn=payload.groupDn.strip(), roles=roles,
                      permissions=[{"role": role, "scope": "team", "resourceId": team["id"]} for role in roles])
        return fields
    allowed = {"Owner", "Team Admin", "Capability Manager", "Application Manager", "Application Viewer", "Release Approver"}
    invalid = [item.get("role") for item in payload.permissions if item.get("role") not in allowed]
    if invalid: raise HTTPException(400, f"Unsupported permissions: {', '.join(map(str, invalid))}")
    if team.get("kind") == "delivery" and any(item.get("role") in {"Owner", "Team Admin"} or item.get("scope") == "control-plane" for item in payload.permissions): raise HTTPException(403, "Delivery-team principals cannot receive Control Plane roles")
    fields["permissions"] = payload.permissions
    return fields


@app.post("/api/access/principals")
@locked
def create_principal(payload: PrincipalRequest, request: Request):
    require_technology(request)
    item = {**checked_principal(payload), "id": safe(payload.id or str(uuid4())), "status": "ACTIVE", "createdAt": now()}
    values = read_json(PRINCIPALS_FILE, [])
    if any(value.get("id") == item["id"] for value in values): raise HTTPException(409, "Principal already exists")
    values.append(item); write_json(PRINCIPALS_FILE, values); audit("access.principal.create", item["id"], detail=payload.name)
    return item


@app.put("/api/access/principals/{principal_id}")
@locked
def update_principal(principal_id: str, payload: PrincipalRequest, request: Request):
    require_technology(request)
    fields = checked_principal(payload)
    values = read_json(PRINCIPALS_FILE, []); item = next((value for value in values if value.get("id") == principal_id), None)
    if not item: raise HTTPException(404, "Principal not found")
    if item.get("realmId") and not fields.get("realmId"):
        fields.update(realmId=item["realmId"], groupDn=item.get("groupDn"))
        from . import realms
        roles = realms.checked_roles(fields["teamId"], payload.roles or [value.get("role") for value in payload.permissions if value.get("role")])
        fields.update(roles=roles, permissions=[{"role": role, "scope": "team", "resourceId": fields["teamId"]} for role in roles])
    item.update(fields, updatedAt=now())
    write_json(PRINCIPALS_FILE, values); audit("access.principal.update", principal_id, detail=payload.name)
    return item


@app.delete("/api/access/principals/{principal_id}")
@locked
def delete_principal(principal_id: str, request: Request):
    require_technology(request)
    values = read_json(PRINCIPALS_FILE, [])
    if principal_id == "local-owner": raise HTTPException(409, "The local owner record describes the owner key and cannot be removed")
    if not any(value.get("id") == principal_id for value in values): raise HTTPException(404, "Principal not found")
    write_json(PRINCIPALS_FILE, [value for value in values if value.get("id") != principal_id])
    audit("access.principal.delete", principal_id)
    return {"deleted": True, "principalId": principal_id}


def save_deployment_secrets(deployment_id: str, values: dict[str, str]) -> None:
    with STATE_LOCK:
        store = read_json(SECRETS_FILE, {})
        cipher = secret_cipher()
        previous = dict(store.get(deployment_id) or {})
        store[deployment_id] = {safe(key): cipher.encrypt(str(value).encode()).decode() for key, value in values.items() if str(value)}
        write_json(SECRETS_FILE, store)
        for hook in SECRET_HOOKS:  # secret version history (governance.py); never blocks the write
            try:
                hook(deployment_id, previous, {safe(key): str(value) for key, value in values.items() if str(value)})
            except Exception:
                logging.getLogger(__name__).exception("Secret history hook failed")


def remove_deployment_secrets(deployment_id: str) -> None:
    """Drop a deployment's secrets and, through SECRETS_REMOVED_HOOKS, their kept versions (STATE_LOCK held)."""
    store = read_json(SECRETS_FILE, {}); store.pop(deployment_id, None); write_json(SECRETS_FILE, store)
    for hook in SECRETS_REMOVED_HOOKS:  # secret version history (governance.py); never blocks the removal
        try:
            hook(deployment_id)
        except Exception:
            logging.getLogger(__name__).exception("Secret removal hook failed")


def deployment_secret_values(deployment_id: str, store: dict | None = None, cipher: Fernet | None = None) -> dict[str, str]:
    """Decrypted secrets of one deployment. Callers handling many deployments
    pass the secret ``store`` and ``cipher`` they loaded once."""
    cipher, output = cipher or secret_cipher(), {}
    for key, value in (read_json(SECRETS_FILE, {}) if store is None else store).get(deployment_id, {}).items():
        try:
            output[key] = cipher.decrypt(value.encode()).decode()
        except InvalidToken as exc:
            raise HTTPException(500, "Administrator secret encryption key does not match stored secrets") from exc
    return output


def deployment_inventory():
    # Reuse the list reconcile just read (and possibly wrote) instead of
    # parsing the multi-megabyte state file twice per request.
    with STATE_LOCK:  # the read and the write of the owner migration belong together
        values = reconcile_instances(); changed = False
        for item in values:
            if not item.get("teamId"): item["teamId"] = TECHNOLOGY_TEAM_ID; changed = True
        if changed: write_json(DEPLOYMENTS_FILE, values)
        return values

def deployment_health(item: dict) -> dict:
    if not item.get("healthCheckEnabled", True): return {"status":"DISABLED", "checkedAt":now(), "message":"Health checks are disabled"}
    if item.get("state") == "FAILED": return {"status":"UNHEALTHY", "checkedAt":now(), "message":item.get("lastError") or "Deployment failed"}
    report = item.get("healthReport")
    if item.get("state") != "RUNNING" and not (
        item.get("state") == "DEPLOYED" and isinstance(report, dict) and report.get("status") == "DEGRADED"
    ):
        return {"status":"PENDING", "checkedAt":now(), "message":f"Deployment is {item.get('state', 'UNKNOWN')}"}
    if (item.get("dataPlaneId") or item.get("machine")) == "localhost":
        workers = ((instance["id"], instance_running(instance), LOGS_DIR / f"{instance['id']}.log")
                   for instance in item.get("instances") or [] if instance.get("state") != "STOPPED")
        health = check_workers(workers)
        if health["status"] == "HEALTHY" and len(health["checks"]) < int(item.get("desiredInstances") or 1):
            health.update(status="DEGRADED", message="Fewer worker instances are running than configured")
        return {**health, "checkedAt": now()}
    if isinstance(report, dict):
        # Stored reports may predate input validation; never return an
        # agent-supplied status outside the known set.
        report = {"source": "agent-report", **report, "status": reported_enum(report.get("status"), REPORTED_HEALTH_STATUSES)}
        if agent_health_overdue(report.get('checkedAt')):
            return {**report, 'status': 'STALE', 'message': 'The data plane has not sent a recent application health report'}
        return report
    if agent_health_overdue(item.get("updatedAt") or item.get("createdAt")):
        return {"status":"STALE", "source":"agent-report", "message":"No application health report arrived after deployment startup"}
    return {"status":"PENDING", "message":"Awaiting an application health report from the data-plane agent"}


def agent_health_overdue(checked: str | None) -> bool:
    if checked:
        try:
            return datetime.now(timezone.utc) - token_expiry(checked) > timedelta(seconds=AGENT_HEALTH_STALE_SECONDS)
        except (TypeError, ValueError, AttributeError):
            pass
    return False


def deployment_health_store() -> Path:
    return DATA_DIR / "deployment-health.json"


def sample_deployment_health() -> None:
    global LOCAL_SYSTEM_SAMPLE
    system_memory = psutil.virtual_memory()
    LOCAL_SYSTEM_SAMPLE = {"cpuPercent": psutil.cpu_percent(interval=None), "memoryPercent": system_memory.percent,
                           "memoryAvailableBytes": system_memory.available, "memoryTotalBytes": system_memory.total,
                           "sampledAt": now()}
    # Process and file I/O happens outside the state lock. Lifecycle actions
    # can continue while the monitor reads worker markers.
    items = read_json(DEPLOYMENTS_FILE, [])
    store = deployment_health_store()
    previous = read_json(store, {})
    snapshots = {}
    sampled_at = now()
    for item in items:
        if item.get("state") == "UNDEPLOYED":
            continue
        deployment_id = item["id"]
        health = deployment_health(item)
        history = previous.get(deployment_id, {}).get("history", [])
        event = {"status": health["status"], "message": health.get("message"), "observedAt": sampled_at}
        if not history or history[-1]["status"] != event["status"]:
            history = [*history, event][-HEALTH_HISTORY_LIMIT:]
        snapshots[deployment_id] = {"sampledAt": sampled_at, "history": history}
    if snapshots or previous:
        write_json(store, snapshots)


@app.get("/api/deployment-health")
def deployment_health_overview(request: Request, teamId: str | None = None):
    if teamId:
        requested_asset_team(request, teamId)
    snapshots = read_json(deployment_health_store(), {})
    reports = []
    for item in visible_assets(request, read_json(DEPLOYMENTS_FILE, []), teamId):
        if item.get("state") != "UNDEPLOYED":
            health = deployment_health(item)
            reports.append({**{key: item.get(key) for key in ("id", "application", "teamId", "environment", "state")},
                            "health": health, "sampledAt": snapshots.get(item["id"], {}).get("sampledAt"),
                            "needsAttention": health["status"] in HEALTH_ATTENTION_STATUSES})
    return plain_json({"intervalSeconds": HEALTH_INTERVAL_SECONDS, "deployments": reports})


@app.get("/api/deployments")
def list_deployments(request: Request, teamId: str | None = None):
    if teamId: requested_asset_team(request, teamId)
    from . import fleet_activity, ops_common
    return plain_json([{**item, "health":deployment_health(item), **ops_common.with_reconnecting(item)}
                       for item in fleet_activity.with_labels(visible_assets(request, deployment_inventory(), teamId))])


@app.get("/api/deployments/{deployment_id}")
def get_deployment(deployment_id: str, request: Request):
    reconcile_instances()
    item = next((value for value in read_json(DEPLOYMENTS_FILE, []) if value.get("id") == deployment_id), None)
    if not item:
        raise HTTPException(404, "Deployment not found")
    require_asset(request, item)
    from . import ops_common
    configured = set(read_json(SECRETS_FILE, {}).get(deployment_id, {}))
    return {**item, "health":deployment_health(item), **ops_common.with_reconnecting(item), "secrets": [{"name": name, "configured": name in configured} for name in item.get("requiredSecrets", [])],
            "secretsForOtherVersions": sorted((set(item.get("heldSecrets") or []) & set(configured)) - set(item.get("requiredSecrets") or []))}


def remove_worker_logs(deployment_id: str, deployments: list[dict]) -> int:
    """Delete the localhost worker logs of a deleted deployment, rotated files included.

    Instance files are named after the first 8 characters of the deployment id;
    they are kept when another deployment shares that prefix."""
    prefix = deployment_id[:8]
    if any(value.get("id") != deployment_id and str(value.get("id") or "")[:8] == prefix for value in deployments):
        return 0
    removed = 0
    root = LOGS_DIR.resolve()
    for path in log_files.instance_files(LOGS_DIR, prefix):
        try:
            if path.is_symlink() or path.resolve().parent != root:
                continue
            path.unlink()
            removed += 1
        except FileNotFoundError:
            pass
        except OSError as error:
            logging.getLogger(__name__).warning("Could not remove worker log %s: %s", path.name, error)
    return removed


@app.delete("/api/deployments/{deployment_id}")
def delete_application(deployment_id: str, request: Request):
    with STATE_LOCK:
        return delete_application_record(deployment_id, request)


def delete_application_record(deployment_id: str, request: Request):
    deployments = read_json(DEPLOYMENTS_FILE, [])
    item = next((value for value in deployments if value.get("id") == deployment_id), None)
    if not item: raise HTTPException(404, "Deployment not found")
    require_application_write(request, item)
    if item.get("state") != "UNDEPLOYED": raise HTTPException(409, "Undeploy the application before deleting it")
    write_json(DEPLOYMENTS_FILE, [value for value in deployments if value.get("id") != deployment_id])
    remove_deployment_secrets(deployment_id)
    # Timing history and agent log tails are per deployment and grew forever.
    activity_metrics.purge_deployment(metrics_path(), deployment_id)
    for path in (remote_logs_path(deployment_id), state_backup_path(remote_logs_path(deployment_id))):
        path.unlink(missing_ok=True)
    REPORT_PERSISTED.pop(deployment_id, None)
    remove_worker_logs(deployment_id, deployments)
    directory = lookup_path(item).parent
    if directory.is_dir() and not directory.is_symlink():
        for path in directory.glob('*.json'):
            if re.fullmatch(r'[a-f0-9]{32}[.]json', path.name):
                path.unlink(missing_ok=True)
    caller = identity(request); audit("application.delete", deployment_id, actor=caller["name"], team_id=item.get("teamId", TECHNOLOGY_TEAM_ID))
    record_revision("deployment", deployment_id, "application.delete", {"deleted":True}, actor=caller["name"], team_id=item.get("teamId", TECHNOLOGY_TEAM_ID))
    return {"deleted":True, "deploymentId":deployment_id}


def resolve_deployment_target(payload: DeploymentTarget, request: Request):
    asset_team = requested_asset_team(request, payload.teamId)
    package = next((item for item in package_inventory() if item.get("packageId") == payload.packageId and item.get("teamId", TECHNOLOGY_TEAM_ID) == asset_team), None)
    if not package:
        raise HTTPException(404, "Package not found")
    environments = package_environments(package)
    if payload.environment not in environments:
        raise HTTPException(400, f"Environment must be one of: {', '.join(environments)}")
    target = payload.dataPlaneId or payload.machine
    planes = data_plane_inventory()
    plane = next((item for item in planes if item.get("id") == target), None)
    if plane is None:
        matches = [item for item in planes if str(item.get("name") or "").casefold() == target.casefold()]
        if len(matches) > 1:
            raise HTTPException(409, "More than one machine has this name. Select its machine ID.")
        plane = next(iter(matches), None)
    if not plane: raise HTTPException(404, "Data plane not found")
    if package.get("target") == "cloud" and plane.get("type") != "kubernetes": raise HTTPException(400, "Cloud packages require a Kubernetes data plane")
    capability = runtime_placement(asset_team, plane, payload.namespace, payload.capabilityId)
    check_machine_capacity(plane, payload.environment, payload.instances)
    run_deployment_guards(asset_team, None, payload.instances)
    return asset_team, package, plane, capability


def require_namespace(team_id: str, plane: dict, namespace: str) -> None:
    if namespace not in plane.get("namespaces", ["default"]):
        raise HTTPException(400, "Namespace is not registered on the selected data plane")
    if not team_can_use_namespace(team_id, plane["id"], namespace):
        raise HTTPException(403, "The selected namespace is not assigned to this delivery team")


def runtime_placement(team_id: str, plane: dict, namespace: str, capability_id: str | None) -> dict:
    require_namespace(team_id, plane, namespace)
    capability = next((item for item in read_json(CAPABILITIES_FILE, [])
                       if item.get("dataPlaneId") == plane["id"] and item.get("type") == "integration-runtime"
                       and item.get("namespace") == namespace
                       and (not capability_id or item.get("id") == capability_id)), None)
    if not capability:
        raise HTTPException(409, "Provision an Integration Runtime capability in this data plane and namespace first")
    return capability


def check_machine_capacity(plane: dict, environment: str, instances: int, *, reserved_by_deployment: int = 0) -> None:
    if not plane.get("acceptDeployments", True):
        raise HTTPException(409, "This machine is paused for new deployments and starts")
    if plane.get("environments") and environment not in plane["environments"]:
        raise HTTPException(409, "This machine is not configured for the selected environment")
    if instances > int(plane.get("capacity") or 0) - int(plane.get("reservedInstances") or 0) + reserved_by_deployment:
        raise HTTPException(409, "Requested instances exceed available machine slots")


def previous_lookups(payload, team, package, deployments):
    """Only inherit within a single application, team, profile and namespace."""
    source = payload.lookupSourceId
    if source == 'none':
        return None
    candidates = [d for d in deployments
                  if package.get('applicationId') and d.get('applicationId') == package['applicationId']
                  and (d.get('teamId') or TECHNOLOGY_TEAM_ID) == team
                  and d.get('target') == package.get('target')
                  and d.get('environment') == payload.environment
                  and d.get('namespace', 'default') == payload.namespace]
    if source:
        match = next((d for d in candidates if d['id'] == source), None)
        if not match:
            raise HTTPException(409, 'Lookup source unavailable for this application and deployment scope.')
    else:
        # Keep parallel same-version deployments independent. Follow the latest
        # generation of each chain, even when an earlier version is still running.
        parents = {d.get('lookupSourceId') for d in candidates}
        heads = [d for d in candidates if d['id'] not in parents]
        if any(d['packageId'] == payload.packageId and d['state'] != 'UNDEPLOYED' for d in heads):
            return None
        if not any(lookup_path(d).is_file() and lookup_document(d)['revision'] for d in heads):
            return None
        if len(heads) != 1:
            raise HTTPException(409, 'Multiple prior deployments. Choose a lookup source or packaged values.')
        match = heads[0]
    doc = lookup_document(match)
    if payload.lookupSourceRevision is not None and payload.lookupSourceRevision != doc['revision']:
        raise HTTPException(409, 'Lookup source changed. Check readiness again.')
    return doc


@app.post("/api/deployments/preflight")
def deployment_preflight(payload: DeploymentPreflightRequest, request: Request):
    require_application_manager(request)
    with STATE_LOCK:
        asset_team, package, plane, capability = resolve_deployment_target(payload, request)
        configured = set(payload.configuredSecretNames)
        missing = [name for name in required_secrets(package, payload.environment) if name not in configured]
        warnings = []
        if plane.get("status") != "ONLINE":
            warnings.append("The data plane is offline or has not reported in. The deployment may have to wait for its agent.")
        if plane["id"] == "localhost" and not package.get("pythonSource") and not RUNTIME_COMMAND:
            warnings.append("The local runtime adapter is not configured. Configure it before starting this package.")
        deployments = visible_assets(request, read_json(DEPLOYMENTS_FILE, []), asset_team)
        source = previous_lookups(payload, asset_team, package, deployments)
        if source:
            count = sum(len(rows) for rows in source['tables'].values())
            warnings.append(f"Copy {count} runtime lookup entries from {source['deploymentId']} at revision {source['revision']}.")
            inactive = sorted(set(source['tables']) - set(package.get('runtimeLookupTables') or []))
            if inactive:
                warnings.append('Retained but inactive tables in this version: ' + ', '.join(inactive))
        if any(item.get("packageId") == payload.packageId and item.get("environment") == payload.environment
               and item.get("state") != "UNDEPLOYED" and (item.get("dataPlaneId") or item.get("machine")) == plane["id"]
               and item.get("namespace") == payload.namespace for item in deployments):
            warnings.append("This package and environment already have an active deployment in the selected namespace.")
        found = _listeners.of({"environment": payload.environment}, payload.environment, package)
        warnings += [value for value in (_listeners.instances_problem(found, plane["id"], payload.instances or 1), *_listeners.duplicate_endpoints(found),
                                         _listeners.port_clash({"dataPlaneId": plane["id"]}, found, request)) if value]
        return {"ready": not missing, "missingSecrets": missing, "warnings": warnings,
                "lookupSource": {"lookupSourceId": source["deploymentId"], "lookupSourceRevision": source["revision"]} if source else None,
                "target": {"dataPlaneId": plane["id"], "status": plane.get("status"), "namespace": payload.namespace,
                           "capabilityId": capability["id"], "instances": payload.instances}}


@app.post("/api/deployments")
def create_deployment(payload: DeploymentRequest, request: Request):
    require_application_manager(request)
    with STATE_LOCK:
        asset_team, package, plane, capability = resolve_deployment_target(payload, request)
        data_plane_id = plane["id"]
        required = required_secrets(package, payload.environment)
        unknown = set(payload.secrets) - set(required)
        if unknown:
            raise HTTPException(400, f"Unknown secret keys: {', '.join(sorted(unknown))}")
        missing = [name for name in required if not payload.secrets.get(name)]
        if missing:
            raise HTTPException(422, f"Required secrets are missing: {', '.join(missing)}")
        deployment_id = str(uuid4())
        starter_states = {task_id:"STARTED" for task_id in package.get("starterTaskIds") or []}
        item = {"id": deployment_id, "packageId": payload.packageId, "packageStoragePath":package.get("storagePath"), "teamId":asset_team, "application": package.get("applicationName"), "applicationId":package.get("applicationId"), "target":package.get("target"), "environment": payload.environment, "machine": data_plane_id, "dataPlaneId": data_plane_id, "capabilityId": capability["id"], "namespace": payload.namespace, "desiredInstances": payload.instances, "instances": [], "requiredSecrets": required, "starterStates":starter_states, "pythonSource":package.get("pythonSource"), "healthCheckEnabled":True, "health":"PENDING", "state": "DEPLOYED", "createdAt": now(), "updatedAt": now(), "message": "Validated and ready to start." if data_plane_id == "localhost" else "Deployment created; awaiting the data-plane runtime agent.", "lastError": None}
        deployments = read_json(DEPLOYMENTS_FILE, [])
        taken = {str(value.get("application", "")).casefold() for value in deployments
                 if (value.get("teamId") or TECHNOLOGY_TEAM_ID) == asset_team}
        item["applicationName"] = str(item["application"] or package.get("artifact") or "Application")
        item["application"] = allocate_deployment_name(item["applicationName"], taken)
        source = previous_lookups(payload, asset_team, package, deployments)
        if source:
            item.update(lookupSourceId=source['deploymentId'], lookupSourceRevision=source['revision'])
            write_json(lookup_path(item), {**source, 'deploymentId': deployment_id})
        deployments.append(item)
        write_json(DEPLOYMENTS_FILE, deployments)
        save_deployment_secrets(deployment_id, payload.secrets)
        caller = identity(request); audit("application.deploy", deployment_id, detail=f"{payload.packageId} / {payload.environment} / {data_plane_id} / {payload.namespace}", actor=caller["name"], team_id=asset_team)
        if source:
            audit("deployment.lookup.copy", deployment_id,
                  detail=f"{item['lookupSourceId']} / {payload.environment} / revision {item['lookupSourceRevision']}",
                  actor=caller["name"], team_id=asset_team)
        record_revision("deployment", deployment_id, "application.deploy", {"packageId":payload.packageId, "environment":payload.environment, "dataPlaneId":data_plane_id, "namespace":payload.namespace, "instances":payload.instances, "starterStates":starter_states}, actor=caller["name"], team_id=asset_team)
        return item


def clear_interrupted_rollouts() -> None:
    """Rollouts run inside this process; a token left by a previous process is stale."""
    with STATE_LOCK:
        deployments = read_json(DEPLOYMENTS_FILE, [])
        stale = [item for item in deployments if item.pop("rolloutToken", None) is not None]
        for item in stale:
            item.pop("rolloutStartedAt", None)
            item.update(message="A worker operation was interrupted by a Control Plane restart; check the workers and retry", updatedAt=now())
        if stale:
            write_json(DEPLOYMENTS_FILE, deployments)


def allocate_deployment_name(base: str, taken: set[str]) -> str:
    name, index = base, 2
    while name.casefold() in taken:
        name = f"{base}_{index}"
        index += 1
    taken.add(name.casefold())
    return name


def migrate_deployment_names() -> None:
    with STATE_LOCK:
        deployments = read_json(DEPLOYMENTS_FILE, [])
        reserved: dict[str, set[str]] = {}
        duplicates = []
        for item in deployments:
            name = str(item.get("application") or "Application")
            taken = reserved.setdefault(item.get("teamId") or TECHNOLOGY_TEAM_ID, set())
            if name.casefold() in taken:
                duplicates.append((item, name, taken))
            else:
                taken.add(name.casefold())
        for item, name, taken in duplicates:
            item.setdefault("applicationName", name)
            item["application"] = allocate_deployment_name(name, taken)
        if duplicates:
            write_json(DEPLOYMENTS_FILE, deployments)


@app.get("/api/applications")
def list_applications(request: Request, dataPlaneId: str | None = None, teamId: str | None = None):
    if teamId: requested_asset_team(request, teamId)
    deployments = [item for item in visible_assets(request, deployment_inventory(), teamId) if item.get("state") != "UNDEPLOYED" and (not dataPlaneId or (item.get("dataPlaneId") or item.get("machine")) == dataPlaneId)]
    packages = visible_assets(request, package_inventory(), teamId)
    by_package = {}
    for item in deployments:
        key = (item.get("teamId", TECHNOLOGY_TEAM_ID), item.get("packageId"))
        by_package.setdefault(key, []).append(item)
    result = []
    for package in packages:
        key = (package.get("teamId", TECHNOLOGY_TEAM_ID), package.get("packageId"))
        installed = by_package.get(key, [])
        result.append({**package, "deployments": installed, "deploymentCount": len(installed)})
    return plain_json(result)


@app.put("/api/deployments/{deployment_id}/secrets")
def update_secrets(deployment_id: str, payload: SecretRequest, request: Request):
    with STATE_LOCK:
        return apply_deployment_secrets(deployment_id, payload, request)


def apply_deployment_secrets(deployment_id: str, payload: SecretRequest, request: Request):
    require_application_manager(request)
    deployments = read_json(DEPLOYMENTS_FILE, [])
    item = next((value for value in deployments if value.get('id') == deployment_id), None)
    if not item: raise HTTPException(404, 'Deployment not found')
    require_application_write(request, item)
    require_no_rollout(item)
    package = deployment_package(item)
    allowed = set(item.get("requiredSecrets") or []) | set(required_secrets(package, item["environment"]) if package else [])
    early = (set(payload.values) - allowed) & other_version_secrets(item)
    unknown = set(payload.values) - allowed - early
    if unknown:
        raise HTTPException(400, f"Unknown secret keys: {', '.join(sorted(unknown))}")
    current = deployment_secret_values(deployment_id)
    changed = any(current.get(key) != value for key, value in payload.values.items() if key not in early)
    current.update(payload.values)
    # Written before the values: a worker must never see one of these names while its version does not declare it.
    held = sorted((set(item.get("heldSecrets") or []) - allowed) | early)
    if held != (item.get("heldSecrets") or []):
        item.update(heldSecrets=held)
        write_json(DEPLOYMENTS_FILE, deployments)
    save_deployment_secrets(deployment_id, current)
    if changed and item.get('state') == 'RUNNING':
        item.update(configurationPending=True, updatedAt=now())
        write_json(DEPLOYMENTS_FILE, deployments)
    note = f"; for another version: {', '.join(sorted(early))}" if early else ""
    caller = identity(request); audit("deployment.secrets.update", deployment_id, detail=f"Updated {len(payload.values)} secret values{note}", actor=caller["name"], team_id=item.get("teamId", TECHNOLOGY_TEAM_ID))
    record_revision("deployment", deployment_id, "deployment.secrets.update", {"configuredSecretKeys":sorted(current)}, actor=caller["name"], team_id=item.get("teamId", TECHNOLOGY_TEAM_ID), detail=f"Updated {len(payload.values)} secret values{note}")
    return {"updated": sorted(payload.values), **({"forOtherVersions": sorted(early)} if early else {}), "valuesExposed": False}


def other_version_secrets(item: dict) -> set[str]:
    """Secret names that the stored versions of the same application need in this environment.

    An upgrade checks its secrets first, so a new one must be stored while the old version still runs."""
    team, artifact = item.get("teamId", TECHNOLOGY_TEAM_ID), str(item.get("packageId") or "").rsplit(":", 1)[0].casefold()
    return {name for package in package_inventory()
            if package.get("teamId", TECHNOLOGY_TEAM_ID) == team and str(package.get("packageId") or "").rsplit(":", 1)[0].casefold() == artifact
            and same_application(package, item) and package.get("target") == item.get("target")
            and item["environment"] in package_environments(package)
            for name in required_secrets(package, item["environment"])}


def worker_secret_values(item: dict, store: dict | None = None, cipher: Fernet | None = None) -> dict[str, str]:
    """The secrets a worker gets: without those stored early for a version that does not run yet.

    Remote agents restart workers when their secrets change, and a package can have a normal
    property with the name that the next version uses for a secret."""
    held = set(item.get("heldSecrets") or []) - set(item.get("requiredSecrets") or [])
    return {key: value for key, value in deployment_secret_values(item["id"], store, cipher).items() if key not in held}


def deployment_package(item: dict) -> dict | None:
    return next((value for value in package_inventory() if value.get("packageId") == item.get("packageId")
                 and value.get("teamId", TECHNOLOGY_TEAM_ID) == item.get("teamId", TECHNOLOGY_TEAM_ID)), None)


def missing_deployment_secrets(item: dict, environment: str, package: dict | None = None,
                               supplied: dict[str, str] | None = None, values: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    """Return (required, missing) secret names for ``environment``.

    Required names come from the package profile, not from the stored record,
    because a restore, revert or profile edit can change the environment. Callers that check many
    deployments pass the ``values`` they decrypted with one read of the secret store."""
    package = package if package is not None else deployment_package(item)
    required = required_secrets(package, environment) if package else list(item.get("requiredSecrets") or [])
    configured = {**(deployment_secret_values(item["id"]) if values is None else values), **(supplied or {})}
    return required, [name for name in required if not configured.get(name)]


def require_deployment_secrets(item: dict, environment: str, action: str, package: dict | None = None) -> list[str]:
    required, missing = missing_deployment_secrets(item, environment, package)
    if missing:
        raise HTTPException(409, f"Cannot {action}: required secrets for environment {environment} are not configured: "
                                 f"{', '.join(missing)}. Configure the deployment secrets first.")
    return required


def rollout_active(item: dict) -> bool:
    if not item.get("rolloutToken"):
        return False
    try:
        return datetime.now(timezone.utc) - token_expiry(item.get("rolloutStartedAt")) < timedelta(seconds=ROLLOUT_STALE_SECONDS)
    except (TypeError, ValueError):
        return False


def require_no_rollout(item: dict) -> None:
    if rollout_active(item):
        raise HTTPException(409, "A worker operation (start, stop or redeploy) is in progress for this deployment. Retry when it completes.")


class ProcessPlan:
    """Local worker changes planned under STATE_LOCK and executed without it.

    Starting and stopping processes can take seconds (taskkill, process-group
    waits). Holding the global lock for that long blocked every API request,
    so writers follow plan (locked) -> act (unlocked) -> commit (locked). While
    the plan runs, the stored record carries a rollout token: other writers get
    409 and the local reconciler leaves its workers alone."""

    def __init__(self, deployment_id: str, token: str, working: dict, act, finish, rollback=None):
        self.deployment_id, self.token, self.working = deployment_id, token, working
        self.act, self.finish, self.rollback = act, finish, rollback
        self.profile_revision = profile_revision(working)


def profile_revision(item: dict) -> int:
    """The newest revision of the profile that ``item`` runs with; 0 before its first change."""
    return max((value.get("revision", 0) for value in read_json(REVISIONS_FILE, [])
                if value.get("assetType") == "package" and value.get("assetId") == item.get("packageId")
                and value.get("teamId", TECHNOLOGY_TEAM_ID) == item.get("teamId", TECHNOLOGY_TEAM_ID)
                and value.get("action") == "environment.update"
                and (value.get("snapshot") or {}).get("environment") == item.get("environment")), default=0)


def keep_later_profile(deployments: list[dict], item: dict, planned: int, result: Any) -> Any:
    """A profile saved while the workers were replaced may not be in them: the redeploy stays pending.

    Caller holds STATE_LOCK and has committed ``item``; the commit alone would mark that profile as running."""
    if item.get("state") not in LIVE_DEPLOYMENT_STATES or profile_revision(item) <= planned:
        return result
    changed = {"configurationPending": True, "message": "The environment profile changed during the update; redeploy pending"}
    item.update(changed)
    write_json(DEPLOYMENTS_FILE, deployments)
    return {**result, **changed} if isinstance(result, dict) and result.get("id") == item.get("id") else result


def claim_deployment(deployments: list[dict], item: dict, original: dict, message: str) -> tuple[str, dict]:
    """Caller holds STATE_LOCK and has applied the planned changes to ``item``.

    Store ``original`` plus a claim token and return (token, planned copy)."""
    token = uuid4().hex
    working = copy.deepcopy(item)
    item.clear(); item.update(copy.deepcopy(original))
    item.update(rolloutToken=token, rolloutStartedAt=now(), message=message)
    write_json(DEPLOYMENTS_FILE, deployments)
    return token, working


def run_process_plan(result):
    """Execute a ProcessPlan outside STATE_LOCK and commit it; pass other results through."""
    if not isinstance(result, ProcessPlan):
        return result
    plan, error = result, None
    try:
        plan.act(plan.working)
    except Exception as exc:  # committed as a failure below
        error = exc
    with STATE_LOCK:
        deployments = read_json(DEPLOYMENTS_FILE, [])
        item = next((value for value in deployments if value.get("id") == plan.deployment_id), None)
        if item is not None and item.get("rolloutToken") == plan.token:
            item.clear(); item.update(plan.working)
            item.pop("rolloutToken", None); item.pop("rolloutStartedAt", None)
            return keep_later_profile(deployments, item, plan.profile_revision, plan.finish(deployments, item, error))
    if error is None and plan.rollback is not None:
        plan.rollback(plan.working)
    raise HTTPException(409, "The deployment changed while its workers were being updated; the new workers were stopped")


def adopt_package_configuration(item: dict, package: dict | None = None) -> None:
    """Record that this deployment now runs the package's current profile revision.

    Called only when a deployment is (re)started or redeployed, so editing a
    profile without redeploy does not change other deployments' packageRevision."""
    package = package if package is not None else deployment_package(item)
    revision = (package or {}).get("configurationRevision")
    if revision is None:
        item.pop("packageConfigurationRevision", None)
    else:
        item["packageConfigurationRevision"] = revision


def deployment_package_path(item: dict) -> Path:
    if item.get("packageStoragePath"): return PACKAGES_DIR / item["packageStoragePath"]
    package = next((value for value in package_inventory() if value.get("packageId") == item.get("packageId") and value.get("teamId", TECHNOLOGY_TEAM_ID) == item.get("teamId", TECHNOLOGY_TEAM_ID)), None)
    if package and package.get("storagePath"): return PACKAGES_DIR / package["storagePath"]
    artifact, version = item["packageId"].split(":", 1); return PACKAGES_DIR / safe(artifact) / safe(version)


def runtime_arguments(item: dict, instance_id: str) -> list[str] | str:
    package_path = deployment_package_path(item)
    if (item.get("pythonSource") or {}).get("entrypoint") == "application/main.py":
        executable = env_value('MINA_PYTHON_EXECUTABLE')
        if not executable and getattr(sys, 'frozen', False):
            raise HTTPException(409, 'Install the local runtime or configure MINA_PYTHON_EXECUTABLE to run Python archives on this Control Plane.')
        return [executable or sys.executable, "-m", "application.main", "--environment", item["environment"]]
    command = RUNTIME_COMMAND
    for marker, value in {"{application}": str(package_path / "application"), "{package}": str(package_path), "{environment}": item["environment"], "{deployment_id}": item["id"], "{instance_id}": instance_id}.items():
        command = command.replace(marker, value)
    # Tokenize the configured template before CreateProcess sees it. Passing
    # a raw Windows command string allowed quoted placeholder values to merge
    # (for example, ``...\application--environment\project.json``). Strip
    # only the protective outer quotes; embedded quotes remain part of values.
    if os.name == "nt":
        arguments = shlex.split(command, posix=False)
        return [value[1:-1] if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'") else value for value in arguments]
    return shlex.split(command)


def require_local_runtime(item: dict) -> None:
    if not RUNTIME_COMMAND and (item.get("pythonSource") or {}).get("entrypoint") != "application/main.py":
        raise HTTPException(409, "No runtime adapter is configured. Set MINA_ADMIN_RUNTIME_COMMAND; see the Administrator Guide.")
    machine = next((value for value in machine_inventory() if value.get("id") == item.get("machine")), None)
    if not machine or machine.get("driver") != "command" or item.get("machine") != "localhost":
        raise HTTPException(409, "This build can execute only the localhost command adapter")


def lookup_path(item):
    profile = hashlib.sha256(item['environment'].encode()).hexdigest()[:32]
    return DATA_DIR / 'lookup-overrides' / safe(item['id']) / (profile + '.json')


def lookup_names(item, manifests: dict | None = None):
    if not item.get('packageStoragePath') and ':' not in str(item.get('packageId', '')):
        return []
    source = deployment_package_path(item) / 'manifest.json'
    if manifests is None:
        manifest = read_json(source, {})
    else:  # a per-request cache: deployments of one package share its manifest
        manifest = manifests[source] if source in manifests else manifests.setdefault(source, read_json(source, {}))
    names = manifest.get('runtimeLookupTables', [])
    if manifest.get('runtimeLookupVersion') != 1 or not isinstance(names, list):
        return []
    return sorted({name for name in names if isinstance(name, str) and re.fullmatch(r'[A-Za-z_][\w.-]{0,119}', name)})


def lookup_document(item):
    path = lookup_path(item)
    if not path.is_file():
        return {'deploymentId': item['id'], 'environment': item['environment'], 'applicationId': item.get('applicationId'),
                'revision': 0, 'tables': {}}
    doc = read_json(path, None)
    if (not isinstance(doc, dict) or not isinstance(doc.get('tables'), dict)
            or type(doc.get('revision')) is not int or doc['revision'] < 0
            or any(not isinstance(entries, dict) for entries in doc['tables'].values())
            or doc.get('deploymentId') != item['id'] or doc.get('environment') != item['environment']
            or doc.get('applicationId') != item.get('applicationId')):
        raise HTTPException(409, 'Lookup storage is invalid. Restore the deployment lookup file before updating.')
    return doc


class LookupEdit(BaseModel):
    environment: str
    packageId: str
    revision: int = Field(ge=0)
    table: str
    key: str = Field(min_length=1, max_length=1024)
    action: str
    value: Any = None


@app.get('/api/deployments/{deployment_id}/lookup-tables')
def deployment_lookups(deployment_id: str, request: Request):
    item = get_deployment(deployment_id, request)
    return {**lookup_document(item), 'names': lookup_names(item), 'packageId': item['packageId']}


@app.put('/api/deployments/{deployment_id}/lookup-tables')
def edit_deployment_lookup(deployment_id: str, payload: LookupEdit, request: Request):
    with STATE_LOCK:
        item = get_deployment(deployment_id, request)
        require_application_write(request, item)
        doc = lookup_document(item)
        if (payload.environment != item['environment'] or payload.packageId != item['packageId']
                or payload.revision != doc['revision'] or item['state'] == 'UNDEPLOYED'):
            raise HTTPException(409, 'Deployment or lookup revision changed. Refresh before editing.')
        if payload.table not in lookup_names(item) or not payload.key.strip():
            raise HTTPException(400, 'Select a packaged project table and provide a nonblank key.')
        entries = doc['tables'].setdefault(payload.table, {})
        if payload.action == 'add' and payload.key in entries:
            raise HTTPException(409, 'An override already exists for this key.')
        if payload.action in ('update', 'remove') and payload.key not in entries:
            raise HTTPException(409, 'The selected override does not exist.')
        if payload.action == 'remove':
            del entries[payload.key]
        elif payload.action in ('add', 'update') and type(payload.value) in (str, bool, int, float):
            entries[payload.key] = payload.value
        else:
            raise HTTPException(400, 'Use add, update or remove with a text, number or boolean value.')
        doc['revision'] += 1
        try:
            size = len(json.dumps(doc, indent=2, allow_nan=False).encode())
        except ValueError as exc:
            raise HTTPException(400, 'Use a finite number.') from exc
        if len(entries) > 5000 or size > 524288:
            raise HTTPException(400, 'Limit of 5,000 overrides per table or 512 KiB per deployment profile exceeded.')
        write_json(lookup_path(item), doc)
        audit('deployment.lookup.' + payload.action, deployment_id,
              detail=f"{payload.environment} / {payload.table} / revision {doc['revision']}",
              actor=identity(request)['name'], team_id=item.get('teamId', TECHNOLOGY_TEAM_ID))
        return {'revision':doc['revision']}


def worker_log_limit() -> int:
    try:
        return max(1, int(os.getenv("MINA_ADMIN_WORKER_LOG_MAX_MB", "50"))) * 1024 * 1024
    except ValueError:
        return 50 * 1024 * 1024


def rotate_worker_log(path: Path) -> None:
    """Keep one previous worker log (as the data-plane agents do).

    The instance log name is stable across restarts and was appended to
    forever, so a long-lived deployment filled the Control Plane disk.
    Deployments now carry their own limits (app_logging.py); this is the
    fallback with the MINA_ADMIN_WORKER_LOG_MAX_MB size and two files."""
    rotate_worker_files(path, worker_log_limit(), 2)


def rotate_worker_files(path: Path, limit: int, files: int) -> None:
    try:
        log_files.rotate_at_start(path, limit, files)
    except OSError as error:
        logging.getLogger(__name__).warning("Could not rotate worker log %s: %s", path.name, error)


def prepare_worker_logs(item: dict, log_path: Path) -> tuple[Path, dict[str, str], Path | None]:
    """Apply the deployment's log limits to a localhost worker that is about to start.

    Returns the stdout/stderr capture file, the worker log environment and the
    console capture path shown separately (None when the capture is the log)."""
    settings = _app_logging.effective(item)
    limit = log_files.max_bytes(settings)
    rotate_worker_files(log_path, limit, settings["maxFiles"])
    python_archive = (item.get("pythonSource") or {}).get("entrypoint") == "application/main.py"
    if not (python_archive and log_files.engine_rotates(deployment_package_path(item) / "application")):
        return log_path, {}, None  # older engine or custom command: stdout is the log, rotated at start
    console = log_files.console_path(log_path)
    rotate_worker_files(console, limit, 2)
    return console, log_files.engine_environment(log_path, settings), console


def start_instance(item: dict, ordinal: int) -> dict:
    instance_id = f"{item['id'][:8]}-{ordinal}"
    log_path = LOGS_DIR / f"{instance_id}.log"
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    capture_path, log_environment, console_path = prepare_worker_logs(item, log_path)
    # SECURITY LIMITATION: localhost workers run as the Control Plane OS user,
    # with the package directory (below DATA_DIR) as their working directory.
    # worker_environment() strips Control Plane credentials and MINA_ADMIN_*
    # settings, but the OS still lets worker code read DATA_DIR (secrets.json,
    # .secret.key, access tokens). This plane is therefore reserved for the
    # Technology Team unless MINA_ADMIN_ALLOW_DELIVERY_TEAMS_ON_LOCALHOST=1;
    # isolate delivery teams on remote data planes running as other users.
    environment = worker_environment()
    environment['PYTHONUNBUFFERED'] = '1'
    enabled_starters = [task_id for task_id, state in (item.get("starterStates") or {}).items() if state != "STOPPED"]
    environment.update(worker_secret_values(item))
    environment.update({"MINA_DEPLOYMENT_ID": item["id"], "MINA_INSTANCE_ID": instance_id, "MINA_ENVIRONMENT": item["environment"], "MINA_APPLICATION_DIR": str(deployment_package_path(item) / "application"), "MINA_ENABLED_STARTERS": json.dumps(enabled_starters)})
    environment.update(application_environment({key: environment[key] for key in
        ('MINA_DEPLOYMENT_ID', 'MINA_INSTANCE_ID', 'MINA_ENVIRONMENT', 'MINA_APPLICATION_DIR', 'MINA_ENABLED_STARTERS')}))
    if lookup_names(item):
        with STATE_LOCK:
            path = lookup_path(item)
            if not path.exists():
                write_json(path, lookup_document(item))
            environment['MINA_LOOKUP_FILE'] = str(path.resolve())
    environment.update(prepare_worker_heartbeat(log_path))
    environment.update(live_starters.prepare(log_path, enabled_starters))
    for hook in WORKER_ENV_HOOKS:
        environment.update(hook(item, instance_id))
    environment.update(log_environment)  # the deployment's log limits win over inherited MINA_LOG_* values
    flags = (subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == "nt" else 0
    with capture_path.open("ab") as log_handle:
        process = subprocess.Popen(runtime_arguments(item, instance_id), cwd=deployment_package_path(item), env=environment, stdout=log_handle, stderr=subprocess.STDOUT, creationflags=flags, start_new_session=os.name == 'posix')
    PROCESS_HANDLES[instance_id] = process
    try:
        created = psutil.Process(process.pid).create_time()
    except psutil.Error:
        created = None
    return {"id": instance_id, "deploymentId": item["id"], "ordinal": ordinal, "pid": process.pid,
            "processCreatedAt": created, "ownerRunId": RUN_ID, "state": "RUNNING", "startedAt": now(),
            "stoppedAt": None, "log": str(log_path), "consoleLog": str(console_path) if console_path else None,
            # The worker drains for this long on a stop request (its own reading of the variable).
            "shutdownGraceSeconds": shutdown_grace(environment.get(GRACE_VARIABLE))}


def start_instances(item: dict) -> None:
    require_local_runtime(item)
    item["instances"] = []
    try:
        for ordinal in range(1, int(item["desiredInstances"]) + 1):
            item["instances"].append(start_instance(item, ordinal))
    except BaseException:
        terminate_instances(item, force=True)
        raise


REPLACEMENT_START_SECONDS = 45


def wait_for_replacement(item: dict, instance: dict) -> None:
    log = Path(instance['log'])
    heartbeat = log.with_suffix('.heartbeat')
    started = time.monotonic()
    first_signal = None
    requires_heartbeat = (item.get('pythonSource') or {}).get('entrypoint') == 'application/main.py'
    while time.monotonic() - started < REPLACEMENT_START_SECONDS:
        if not instance_running(instance):
            raise RuntimeError('Replacement worker exited during startup')
        phase = worker_phase(log)
        if phase == 'ready':
            return
        if phase in ('launching', 'starting'):  # its listeners are not open yet
            time.sleep(.2)
            continue
        try:
            signal_at = heartbeat.stat().st_mtime_ns
        except FileNotFoundError:
            if not requires_heartbeat and first_signal is None and time.monotonic() - started >= 2:
                return
        else:
            if first_signal is not None and first_signal != signal_at:
                return
            first_signal = signal_at
        time.sleep(.2)
    raise RuntimeError(f'Replacement worker did not finish starting within {REPLACEMENT_START_SECONDS} seconds')


class StarterRefused(RuntimeError):
    """A running worker could not start a Starter Task; the application runs on as before."""


def switch_local_starters(item: dict, before: dict, task_id: str) -> bool:
    """Apply ``starterStates`` in the running workers; False when they have to restart for it."""
    instances = item.get("instances") or []
    if (item.get("configurationPending") or len(instances) != int(item.get("desiredInstances") or 1)
            or not all(instance.get("log") and instance_running(instance) for instance in instances)):
        return False
    logs = [Path(instance["log"]) for instance in instances]
    grace = max(instance_shutdown_grace(instance) for instance in instances)
    if live_starters.switch(logs, live_starters.enabled_of(item.get("starterStates")), grace) != "done":
        return False
    problem = live_starters.errors(logs).get(task_id)
    if problem:
        live_starters.switch(logs, live_starters.enabled_of(before), grace)
        raise StarterRefused(problem)
    return True


def roll_local_workers(item, previous, old_secrets):
    """Swap one slot at a time, retaining untouched workers if a slot fails."""
    instances = item['instances']
    changed = []
    try:
        for index, worker in enumerate(instances):
            terminate_instance(worker)
            changed.append(index)
            replacement = start_instance(item, worker['ordinal'])
            instances[index] = replacement
            wait_for_replacement(item, replacement)
    except Exception as exc:
        save_deployment_secrets(item['id'], old_secrets)
        restored = []
        for index in changed:
            worker = instances[index]
            try:
                terminate_instance(worker, force=True)
                instances[index] = start_instance(previous, worker['ordinal'])
                wait_for_replacement(previous, instances[index])
            except Exception:
                try:
                    terminate_instance(instances[index], force=True)
                except Exception:
                    logging.getLogger(__name__).exception('Could not stop the unsuccessful rollback worker')
                instances[index].update(state='FAILED')
                logging.getLogger(__name__).exception('Could not restore worker slot %s', worker['ordinal'])
                continue
            restored.append(index)
        item.clear()
        item.update(previous, instances=instances, updatedAt=now(), lastError=str(exc))
        if len(restored) == len(changed):
            item['message'] = 'Rolling redeploy failed; previous configuration restored'
        else:
            item.update(state='FAILED', message='Rolling redeploy and worker rollback failed')
        return False
    return True


def instance_shutdown_grace(instance: dict, process=None) -> float:
    """How long the worker drains on a stop request: recorded at start, else read
    from a recovered worker's environment, else the worker default (30 s)."""
    if instance.get("shutdownGraceSeconds") is not None:
        return shutdown_grace(instance["shutdownGraceSeconds"])
    if process is not None and hasattr(process, "environ"):
        try:
            return shutdown_grace(process.environ().get(GRACE_VARIABLE))
        except (psutil.Error, OSError):
            pass
    return shutdown_grace(None)


def terminate_instance(instance: dict, force: bool = False) -> None:
    terminate_instances({"instances": [instance]}, force)


def terminate_instances(item: dict, force: bool = False) -> None:
    """Stop the workers of ``item`` in parallel and mark them STOPPED.

    A stop request lets each worker drain its in-flight jobs (its grace period
    plus a margin) before the process tree is killed; ``force`` kills at once.
    See worker_shutdown. The old Windows path was taskkill /F (no drain) and
    POSIX sent SIGKILL 5 s after SIGTERM."""
    stops, owned = [], []
    for instance in item.get("instances", []):
        if instance.get("ownerRunId") != RUN_ID:
            recovered = owned_worker(instance)
            if recovered:
                stops.append(WorkerStop(recovered, instance_shutdown_grace(instance, recovered), label=instance.get("id", "")))
            continue
        process = PROCESS_HANDLES.get(instance.get("id", ""))
        if process is not None:
            owned.append((instance, process))
            stops.append(WorkerStop(process, instance_shutdown_grace(instance), label=instance.get("id", "")))
    stuck = {stop.label for stop in stop_workers(stops, force)}
    for instance, process in owned:
        if instance.get("id") not in stuck and PROCESS_HANDLES.get(instance.get("id", "")) is process:
            PROCESS_HANDLES.pop(instance.get("id", ""), None)
    for instance in item.get("instances", []):
        if instance.get("id") not in stuck:
            instance.update(state="STOPPED", stoppedAt=now())
    if stuck:
        raise TimeoutError(f"Runtime worker(s) {', '.join(sorted(stuck))} did not exit after being killed")


def instance_running(instance: dict) -> bool:
    # Popen.poll checks the owned process handle on both platforms.
    process = PROCESS_HANDLES.get(instance.get("id", ""))
    if instance.get("ownerRunId") == RUN_ID and process is not None:
        return process.poll() is None
    return owned_worker(instance) is not None


def reconcile_instances() -> list[dict]:
    with STATE_LOCK:
        return reconcile_local_workers()


def reconcile_local_workers() -> list[dict]:
    """Reconcile local workers; returns the deployment list as now stored so
    callers need not parse the state file a second time."""
    deployments = read_json(DEPLOYMENTS_FILE, [])
    changed = False
    for item in deployments:
        if item.get("state") != "RUNNING":
            continue
        if (item.get("dataPlaneId") or item.get("machine")) != "localhost":
            continue
        if rollout_active(item):
            continue  # roll_local_workers owns these worker slots until it commits.
        dead = []
        for instance in item.get("instances", []):
            if instance.get('state') not in {'RUNNING', 'RESTART_PENDING'}:
                continue
            if not instance.get("deploymentId"):
                instance["deploymentId"] = item["id"]
                changed = True
            if instance_running(instance):
                continue
            if (item.get('restartOnFailure') and not item.get('configurationPending')
                    and team_can_use_namespace(item.get("teamId") or TECHNOLOGY_TEAM_ID, "localhost", item.get("namespace", "default"))):
                if instance.get('state') == 'RUNNING':
                    started = instance.get('startedAt')
                    if started and datetime.now(timezone.utc) - token_expiry(started) >= timedelta(minutes=5):
                        instance.pop('restartAttempts', None)
                    delay = 2 ** min(instance.get('restartAttempts', 0), 3)
                    instance.update(state='RESTART_PENDING', restartAfter=(datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat())
                    changed = True
                if instance.get('restartAttempts', 0) < 3:
                    if token_expiry(instance['restartAfter']) > datetime.now(timezone.utc):
                        continue
                    attempt = instance.get('restartAttempts', 0) + 1
                    try:
                        replacement = start_instance(item, instance['ordinal'])
                    except Exception:
                        instance.update(restartAttempts=attempt, restartAfter=(datetime.now(timezone.utc) + timedelta(seconds=2 ** attempt)).isoformat())
                        logging.getLogger(__name__).exception('Failed to restart a deployment worker')
                    else:
                        instance.update(replacement, restartAttempts=attempt)
                        instance.pop('restartAfter', None)
                    changed = True
                    continue
            if instance.get('state') != 'FAILED':
                instance.update(state="FAILED", stoppedAt=now())
                dead.append(instance["id"])
                changed = True
        if dead:
            item.update(state="FAILED", updatedAt=now(), lastError=f"Runtime instances exited unexpectedly: {', '.join(dead)}", message="One or more runtime instances failed")
    if changed:
        write_json(DEPLOYMENTS_FILE, deployments)
    return deployments


# stop accepts FAILED: a failed deployment can still have surviving workers
# (one of several exited, or a Kubernetes rollout that keeps serving).
ALLOWED_ACTIONS = {"start": {"DEPLOYED", "STOPPED", "FAILED"}, "stop": {"RUNNING", "FAILED"}, "restart": {"RUNNING", "STOPPED", "FAILED"}, "kill": {"RUNNING"}, "undeploy": {"DEPLOYED", "STOPPED", "FAILED"}}


@app.post("/api/deployments/{deployment_id}/revert")
def revert_deployment_action(deployment_id: str, payload: dict[str, Any], request: Request):
    with STATE_LOCK:
        result = apply_deployment_revert(deployment_id, payload, request)
    if isinstance(result, DeploymentConfigurationRequest):
        if result.rolling:
            # A healthy running local deployment reverts its version with a
            # rolling upgrade; it re-validates under the lock and waits for
            # replacement workers outside it.
            return rolling_deployment_configuration(deployment_id, result, request)
        # Remote, stopped, failed or degraded deployments: replace the version
        # directly (stop/replace/start locally, new generation remotely).
        with STATE_LOCK:
            result = apply_deployment_configuration(deployment_id, result, request, allow_version_change=True)
    return run_process_plan(result)


def deployment_state_at(revisions: list[dict], selected: dict | None) -> dict[str, Any]:
    """The configuration a deployment had at a revision. A revision stores only what its action recorded (a
    start does not repeat the package version), so earlier revisions supply the rest."""
    state: dict[str, Any] = {}
    for value in revisions[:revisions.index(selected) + 1] if selected else []:
        state.update(value.get("snapshot") or {})
    return state


def rolling_revert_applicable(item: dict, instances: int | None, health_checks: bool | None = None) -> bool:
    if health_checks is False:  # a rolling redeploy waits for healthy workers
        return False
    slots = int(item.get("desiredInstances") or 1)
    return (item.get("state") == "RUNNING" and (item.get("dataPlaneId") or item.get("machine")) == "localhost"
            and item.get("healthCheckEnabled", True) is not False and not item.get("configurationPending")
            and deployment_health(item)["status"] == "HEALTHY" and (instances is None or int(instances) == slots)
            and len(item.get("instances", [])) == slots and all(instance_running(worker) for worker in item["instances"]))


def apply_deployment_revert(deployment_id: str, payload: dict[str, Any], request: Request):
    require_application_manager(request)
    deployments = read_json(DEPLOYMENTS_FILE, [])
    item = next((value for value in deployments if value.get("id") == deployment_id), None)
    if not item: raise HTTPException(404, "Deployment not found")
    require_application_write(request, item)
    require_no_rollout(item)
    revisions = [value for value in read_json(REVISIONS_FILE, []) if value.get("assetType") == "deployment" and value.get("assetId") == deployment_id]
    selected = payload.get("revision") or payload.get("revisionId")
    revision = next((value for value in revisions if str(value.get("revision")) == str(selected) or value.get("id") == selected), None)
    if not revision: raise HTTPException(404, "Deployment revision not found")
    snapshot = deployment_state_at(revisions, revision)
    if snapshot.get('packageId') and snapshot['packageId'] != item.get('packageId'):
        rolling = rolling_revert_applicable(item, snapshot.get('instances'), snapshot.get('healthCheckEnabled'))
        local = (item.get("dataPlaneId") or item.get("machine")) == "localhost"
        return RevertConfigurationRequest(
            starterStates=snapshot.get('starterStates') if isinstance(snapshot.get('starterStates'), dict) else None,
            packageId=snapshot['packageId'], environment=snapshot.get('environment'),
            instances=snapshot.get('instances'), healthCheckEnabled=snapshot.get('healthCheckEnabled'),
            restartOnFailure=snapshot.get('restartOnFailure') if local else None,
            redeploy=item.get("state") == "RUNNING", rolling=rolling)
    target_environment = snapshot.get("environment") or item["environment"]
    package = deployment_package(item)
    if package and target_environment not in package_environments(package):
        raise HTTPException(409, f"Environment {target_environment} is no longer available in package {item.get('packageId')}")
    if target_environment != item["environment"]:
        guard_target_environment(request, target_environment, item.get("dataPlaneId") or item.get("machine"), "moving a deployment")
    required = require_deployment_secrets(item, target_environment, "revert", package)
    was_running_locally = item.get("state") == "RUNNING" and (item.get("dataPlaneId") or item.get("machine")) == "localhost"
    if item.get("state") in LIVE_DEPLOYMENT_STATES | {"DEPLOYED"}:  # these hold slots; a start checks the others
        machine = item.get("dataPlaneId") or item.get("machine")
        plane = next((value for value in data_plane_inventory() if value["id"] == machine), None)
        if not plane: raise HTTPException(409, "The deployment machine is no longer registered")
        require_namespace(item.get("teamId") or TECHNOLOGY_TEAM_ID, plane, item.get("namespace", "default"))
        current_slots = int(item.get("desiredInstances") or 1)
        check_machine_capacity(plane, snapshot.get("environment") or item["environment"],
                               int(snapshot.get("instances") or current_slots), reserved_by_deployment=current_slots)
    if snapshot.get("instances") is not None:
        run_deployment_guards(item.get("teamId") or TECHNOLOGY_TEAM_ID, item, int(snapshot["instances"]))
    original = copy.deepcopy(item)
    if snapshot.get("environment"): item["environment"] = snapshot["environment"]
    item["requiredSecrets"] = required
    if snapshot.get("instances") is not None: item["desiredInstances"] = int(snapshot["instances"])
    if snapshot.get("healthCheckEnabled") is not None: item["healthCheckEnabled"] = bool(snapshot["healthCheckEnabled"])
    if snapshot.get('restartOnFailure') is not None: item['restartOnFailure'] = bool(snapshot['restartOnFailure'])
    if isinstance(snapshot.get("starterStates"), dict): item["starterStates"] = snapshot["starterStates"]
    caller = identity(request)

    def finish(all_deployments: list[dict], target: dict, error: Exception | None):
        if error is not None:
            target.update(state="FAILED", updatedAt=now(), lastError=str(getattr(error, "detail", error)), message="Revert failed")
            write_json(DEPLOYMENTS_FILE, all_deployments)
            audit("deployment.revert", deployment_id, "failure", target["lastError"], actor=caller["name"], team_id=target.get("teamId", TECHNOLOGY_TEAM_ID))
            if isinstance(error, HTTPException): raise error
            raise HTTPException(500, f"Runtime adapter failed: {error}") from error
        if target.get("state") == "RUNNING":
            adopt_package_configuration(target, package)
            target.pop('configurationPending', None)  # the workers start again with the saved configuration
            if not was_running_locally: target["runtimeGeneration"] = uuid4().hex  # remote agents restart workers
        target.update(updatedAt=now(), lastError=None, message=f"Reverted to deployment revision {revision.get('revision')}")
        write_json(DEPLOYMENTS_FILE, all_deployments)
        record_revision("deployment", deployment_id, "deployment.revert", {"revertedRevision": revision.get("revision"),
                         **configuration_snapshot(target, target.get("environment"), False, deployment_secret_values(deployment_id))}, actor=caller["name"], team_id=target.get("teamId", TECHNOLOGY_TEAM_ID), detail=target["message"])
        audit("deployment.revert", deployment_id, detail=target["message"], actor=caller["name"], team_id=target.get("teamId", TECHNOLOGY_TEAM_ID))
        return {**target, "health": deployment_health(target)}

    if not was_running_locally:
        return finish(deployments, item, None)
    token, working = claim_deployment(deployments, item, original, "Revert in progress")
    return ProcessPlan(deployment_id, token, working, act=lambda target: (terminate_instances(target), start_instances(target)),
                       finish=finish, rollback=lambda target: terminate_instances(target, force=True))


# Registered at the end of this module (see LIFECYCLE ROUTE): a catch-all
# "/{action}" route declared here would shadow the later /move and /restore routes.
def lifecycle(deployment_id: str, action: str, request: Request):
    with STATE_LOCK:
        result = apply_deployment_lifecycle(deployment_id, action, request)
    return run_process_plan(result)


def apply_deployment_lifecycle(deployment_id: str, action: str, request: Request):
    if action not in ALLOWED_ACTIONS:
        raise HTTPException(400, "Unsupported lifecycle action")
    deployments = read_json(DEPLOYMENTS_FILE, [])
    item = next((value for value in deployments if value.get("id") == deployment_id), None)
    if not item:
        raise HTTPException(404, "Deployment not found")
    require_application_write(request, item); caller = identity(request)
    require_no_rollout(item)
    original = copy.deepcopy(item)
    if item.get("state") not in ALLOWED_ACTIONS[action]:
        raise HTTPException(409, f"Cannot {action} a deployment in {item.get('state')} state")
    if action in {"start", "restart"}:
        plane_id = item.get("dataPlaneId") or item.get("machine")
        plane = next((value for value in data_plane_inventory() if value["id"] == plane_id), None)
        if plane is None: raise HTTPException(409, "The deployment machine is no longer registered")
        require_namespace(item.get("teamId") or TECHNOLOGY_TEAM_ID, plane, item.get("namespace", "default"))
        slots = int(item.get("desiredInstances") or 1)
        check_machine_capacity(plane, item["environment"], slots, reserved_by_deployment=slots if item["state"] in {"RUNNING", "DEPLOYED"} else 0)
        item["requiredSecrets"] = require_deployment_secrets(item, item["environment"], action)
        _listeners.require_free_ports(item, request)
        item.pop("forceStop", None)
    # start also stops first: from FAILED, surviving workers were orphaned when
    # start_instances replaced the instance list.
    stop_local = ((action in {"stop", "kill", "restart", "undeploy"} or (action == "start" and item.get("instances")))
                  and (item.get('dataPlaneId') or item.get('machine')) == 'localhost')
    start_local = action in {"start", "restart"} and item.get("machine") == "localhost"

    def act(target: dict) -> None:
        if stop_local: terminate_instances(target, action == "kill")
        if start_local: start_instances(target)

    def finish(all_deployments: list[dict], target: dict, error: Exception | None):
        return finish_deployment_lifecycle(deployment_id, action, all_deployments, target, caller, error)

    if not (stop_local or start_local):
        return finish(deployments, item, None)
    token, working = claim_deployment(deployments, item, original, f"{action.title()} in progress")
    return ProcessPlan(deployment_id, token, working, act, finish,
                       rollback=(lambda target: terminate_instances(target, force=True)) if start_local else None)


def finish_deployment_lifecycle(deployment_id: str, action: str, deployments: list[dict], item: dict,
                                caller: dict, error: Exception | None):
    """Commit a lifecycle action (caller holds STATE_LOCK); workers were already changed."""
    try:
        if error is not None:
            raise error
        if action in {"start", "restart"}:
            item.pop('configurationPending', None)
            adopt_package_configuration(item)
            if item.get("machine") == "localhost":
                item.update(state="RUNNING", message=f"{len(item['instances'])} runtime instance(s) started", lastError=None)
            else:
                item.pop('healthReport', None)
                item['instances'] = []
                item.update(state="RUNNING", message="Start requested; awaiting the remote data-plane agent", lastError=None, runtimeGeneration=uuid4().hex)
        elif action in {"stop", "kill"}:
            local = (item.get("dataPlaneId") or item.get("machine")) == "localhost"
            item.update(state="STOPPED", message="Application stopped" if local else "Stop requested; awaiting the remote data-plane agent")
            if not local and action == "kill":
                item["forceStop"] = True
        else:
            item.update(state="UNDEPLOYED", instances=[], message="Deployment removed from the runtime inventory")
            remove_deployment_secrets(deployment_id)
        item["updatedAt"] = now()
        write_json(DEPLOYMENTS_FILE, deployments)
        audit(f"deployment.{action}", deployment_id, detail=item["message"], actor=caller["name"], team_id=item.get("teamId", TECHNOLOGY_TEAM_ID))
        record_revision("deployment", deployment_id, f"deployment.{action}", {"state":item.get("state"), "environment":item.get("environment"), "instances":item.get("desiredInstances"), "starterStates":item.get("starterStates", {})}, actor=caller["name"], team_id=item.get("teamId", TECHNOLOGY_TEAM_ID), detail=item["message"])
        return item
    except HTTPException as exc:
        item.update(state="FAILED" if action in {"start", "restart"} else item.get("state"), updatedAt=now(), lastError=str(exc.detail), message=f"{action.title()} failed")
        write_json(DEPLOYMENTS_FILE, deployments)
        audit(f"deployment.{action}", deployment_id, "failure", str(exc.detail), actor=caller["name"], team_id=item.get("teamId", TECHNOLOGY_TEAM_ID))
        raise
    except Exception as exc:
        item.update(state="FAILED", updatedAt=now(), lastError=str(exc), message=f"{action.title()} failed")
        write_json(DEPLOYMENTS_FILE, deployments)
        audit(f"deployment.{action}", deployment_id, "failure", str(exc), actor=caller["name"], team_id=item.get("teamId", TECHNOLOGY_TEAM_ID))
        raise HTTPException(500, f"Runtime adapter failed: {exc}") from exc

def package_for_request(artifact: str, version: str, request: Request, team_id: str | None = None,
                        *, inventory: list[dict] | None = None) -> dict:
    package_id = f"{safe(artifact)}:{safe(version)}"
    candidates = visible_assets(request, package_inventory() if inventory is None else inventory, team_id)
    matches = [item for item in candidates if item.get("packageId") == package_id]
    if not matches:
        raise HTTPException(404, "Package not found")
    if len(matches) > 1:
        raise HTTPException(409, "Select the delivery team for this package version")
    return matches[0]


def public_profile_values(values: list[dict]) -> list[dict]:
    output, keys = [], set()
    supported = {"string", "integer", "long", "number", "boolean", "dateTime", "password", "json"}
    for entry in values:
        if not isinstance(entry, dict) or not str(entry.get("key") or "").strip(): raise HTTPException(400, "Every profile property requires a key")
        key, data_type = str(entry["key"]).strip(), str(entry.get("data_type") or "string")
        if key in keys: raise HTTPException(400, f"Duplicate profile property: {key}")
        if data_type not in supported: raise HTTPException(400, f"Unsupported profile data type for {key}: {data_type}")
        value = entry.get("value", "")
        if data_type == "password" and str(value): raise HTTPException(400, f"Secret property {key} must be configured on the deployment, not uploaded in a profile")
        keys.add(key); output.append({"key":key, "value":"" if data_type == "password" else value, "data_type":data_type})
    return output

# Same rule as Studio's package export (backend/app/ai_autonomy._secret_setting): text
# properties named like a credential are exported blank and supplied as deployment secrets.
_PROFILE_SECRET_NAME = re.compile(r'password|passwd|secret|token|private.?key|credential|service.?account|api.?key|access.?key', re.I)
_PROFILE_NOT_SECRET_SUFFIX = ('url', 'uri', 'endpoint', 'file', 'path', 'type', 'mode', 'name', 'header', 'enabled', 'field',
                              'location', 'property', 'format', 'algorithm', 'seconds', 'ttl', 'expiry')


def profile_secret_keys(values: list[dict]) -> list[str]:
    """Keys a deployment must supply as secrets: password properties, plus blank text
    properties with a credential name (a value kept in an older profile stays as it is)."""
    keys = set()
    for value in values:
        key, data_type = str(value.get("key") or ""), value.get("data_type")
        if data_type == "password":
            keys.add(key)
        elif data_type in (None, "string") and not str(value.get("value", "")) \
                and _PROFILE_SECRET_NAME.search(key) and not key.lower().endswith(_PROFILE_NOT_SECRET_SUFFIX):
            keys.add(key)
    return sorted(keys)


def _property_text(value) -> str:
    """As Studio's export writes it: the worker reads JSON, numbers and booleans back from this text."""
    if value is None: return ""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def update_stored_profile(package: dict, environment: str, values: list[dict]) -> None:
    root = stored_package_path(package)
    profile = root / "environments" / f"{safe(environment)}.json"
    if not profile.exists():
        if (root / "application" / "project.py").is_file():
            raise HTTPException(409, "The settings of this Python package are part of its code and cannot be changed here. Change them in Studio and upload a new version.")
        raise HTTPException(404, "Environment profile was not found in the package")
    write_json(profile, values)
    project_file = root / "application" / "project.json"
    if project_file.exists():
        project = read_json(project_file, {})
        project.setdefault("properties", {})[environment] = values
        write_json(project_file, project)
    manifest_file = root / "manifest.json"; manifest = read_json(manifest_file, {})
    manifest.setdefault("secretKeysByEnvironment", {})[environment] = profile_secret_keys(values)
    write_json(manifest_file, manifest)
    public = [value for value in values if value.get("data_type") != "password"]
    if package.get("target") == "cloud":
        candidates = [root / "deployment" / "cloud" / "profiles" / environment / "configmap.yaml", root / "deployment" / "cloud" / "configmap.yaml"]
        descriptor = next((path for path in candidates if path.exists()), None)
        if descriptor:
            text = descriptor.read_text(encoding="utf-8")
            prefix = text.split("\ndata:\n", 1)[0]
            data = "\n".join(f'  {value["key"]}: {json.dumps(_property_text(value.get("value")))}' for value in public) or "  {}"
            descriptor.write_text(prefix + "\ndata:\n" + data + "\n", encoding="utf-8")
    else:
        candidates = [root / "deployment" / "on-prem" / "profiles" / environment / "environment.properties", root / "deployment" / "on-prem" / "environment.properties"]
        descriptor = next((path for path in candidates if path.exists()), None)
        if descriptor: descriptor.write_text("\n".join(f'{value["key"]}={_property_text(value.get("value"))}' for value in public) + "\n", encoding="utf-8")

@app.get("/api/packages/{artifact}/{version}/tasks")
def get_package_tasks(artifact: str, version: str, request: Request, teamId: str | None = None):
    return package_task_inventory(package_for_request(artifact, version, request, teamId))

@app.get("/api/packages/{artifact}/{version}/environments/{environment}")
def export_environment_profile(artifact: str, version: str, environment: str, request: Request, teamId: str | None = None):
    package = package_for_request(artifact, version, request, teamId)
    if environment not in package_environments(package): raise HTTPException(404, "Environment profile not found")
    from . import insight_topology
    values = insight_topology.environment_profile(package, environment)
    if values is None: raise HTTPException(404, "Environment profile artifact not found")
    return Response(json.dumps(values, indent=2, default=str), media_type="application/json", headers={"Content-Disposition":f'attachment; filename="{safe(package.get("artifact", artifact))}-{safe(environment)}.json"'})

@app.put("/api/packages/{artifact}/{version}/environments/{environment}")
def update_environment_profile(artifact: str, version: str, environment: str, payload: ProfileUpdateRequest, request: Request, teamId: str | None = None):
    with STATE_LOCK:
        result, plans = _update_environment_profile(artifact, version, environment, payload, request, teamId)
    for plan in plans:  # local worker restarts happen without the global lock
        try:
            run_process_plan(plan)
        except HTTPException as error:
            result["redeployed"] = [value for value in result["redeployed"] if value != plan.deployment_id]
            result.setdefault("failed", []).append({"id": plan.deployment_id, "error": error.detail})
    return result


def _update_environment_profile(artifact, version, environment, payload, request, teamId):
    require_application_manager(request)
    package = package_for_request(artifact, version, request, teamId)
    if environment not in package_environments(package): raise HTTPException(404, "Environment profile not found")
    values = public_profile_values(payload.values)
    new_required = profile_secret_keys(values)
    affected = [item for item in read_json(DEPLOYMENTS_FILE, []) if item.get("packageId") == package["packageId"] and item.get("teamId", TECHNOLOGY_TEAM_ID) == package.get("teamId", TECHNOLOGY_TEAM_ID) and item.get("environment") == environment]
    if payload.redeploy:
        for deployment in affected:
            require_no_rollout(deployment)
            missing = [key for key in new_required if not deployment_secret_values(deployment["id"]).get(key)]
            if missing: raise HTTPException(422, f"Deployment {deployment['id']} requires new secret values before redeploy: {', '.join(missing)}")
    update_stored_profile(package, environment, values)
    caller, asset_team = identity(request), package.get("teamId", TECHNOLOGY_TEAM_ID)
    revision = record_revision("package", package["packageId"], "environment.update", {"environment":environment, "values":values}, actor=caller["name"], team_id=asset_team, detail=f"{len(values)} properties")
    packages = package_inventory()
    stored = next((item for item in packages if item.get("packageId") == package["packageId"] and item.get("teamId", TECHNOLOGY_TEAM_ID) == asset_team), None)
    if stored:
        stored.setdefault("secretKeysByEnvironment", {})[environment] = profile_secret_keys(values)
        stored.update(status="CONFIGURED", configurationRevision=revision["revision"], updatedAt=now()); write_json(PACKAGES_FILE, packages)
    audit("environment.update", package["packageId"], detail=f"{environment} / revision {revision['revision']}", actor=caller["name"], team_id=asset_team)
    redeployed, plans = [], []
    deployments = read_json(DEPLOYMENTS_FILE, [])
    for item in deployments:
        if item.get("packageId") != package["packageId"] or item.get("teamId", TECHNOLOGY_TEAM_ID) != asset_team or item.get("environment") != environment: continue
        if item.get("state") != "RUNNING":
            continue  # start/restart adopts the new profile and re-checks secrets
        if not payload.redeploy:
            # Running workers keep the previous profile (and packageRevision)
            # until an operator redeploys this deployment.
            item.update(configurationPending=True, updatedAt=now(),
                        message=f"Environment revision {revision['revision']} saved; redeploy pending")
            continue
        original = copy.deepcopy(item)
        item["requiredSecrets"] = new_required
        item["packageConfigurationRevision"] = revision["revision"]
        item.pop("configurationPending", None)
        item.update(updatedAt=now(), message=f"Environment revision {revision['revision']} redeployed")
        redeployed.append(item["id"])
        if (item.get("dataPlaneId") or item.get("machine")) != "localhost":
            item["runtimeGeneration"] = uuid4().hex  # remote agents re-fetch the changed package
            continue
        token, working = claim_deployment(deployments, item, original, "Environment redeploy in progress")
        plans.append(ProcessPlan(item["id"], token, working,
                                 act=lambda target: (terminate_instances(target), start_instances(target)),
                                 finish=lambda all_deployments, target, error, caller=caller: finish_profile_redeploy(all_deployments, target, error, caller),
                                 rollback=lambda target: terminate_instances(target, force=True)))
    write_json(DEPLOYMENTS_FILE, deployments)
    result = {"packageId":package["packageId"], "environment":environment, "revision":revision["revision"], "redeployed":redeployed, "values":values}
    return result, plans


def finish_profile_redeploy(deployments: list[dict], item: dict, error: Exception | None, caller: dict):
    if error is not None:
        item.update(state="FAILED", updatedAt=now(), lastError=str(getattr(error, "detail", error)), message="Environment redeploy failed")
        write_json(DEPLOYMENTS_FILE, deployments)
        audit("deployment.redeploy", item["id"], "failure", item["lastError"], actor=caller["name"], team_id=item.get("teamId", TECHNOLOGY_TEAM_ID))
        raise HTTPException(500, f"Runtime adapter failed: {item['lastError']}")
    write_json(DEPLOYMENTS_FILE, deployments)
    return item

@app.put("/api/deployments/{deployment_id}/configuration")
def update_deployment_configuration(deployment_id: str, payload: DeploymentConfigurationRequest, request: Request):
    if payload.rolling:
        return rolling_deployment_configuration(deployment_id, payload, request)
    with STATE_LOCK:
        result = apply_deployment_configuration(deployment_id, payload, request)
    return run_process_plan(result)


def configuration_snapshot(item: dict, environment: str, rolling: bool, secret_values: dict) -> dict:
    return {"environment":environment, "instances":item["desiredInstances"], "healthCheckEnabled":item.get("healthCheckEnabled", True),
            "restartOnFailure":item.get('restartOnFailure', False), "rolling":rolling, "packageId":item['packageId'],
            "starterStates":dict(item.get("starterStates") or {}), "configuredSecretKeys":sorted(secret_values)}


def rolling_deployment_configuration(deployment_id: str, payload: DeploymentConfigurationRequest, request: Request):
    """Validate and plan under STATE_LOCK, replace workers without it, then commit.

    Waiting for replacement heartbeats can take up to 15 s per worker. Holding
    the global lock for that long froze every API call and let remote planes
    time out. While the rollout runs, the stored record carries a rollout token
    that makes other lifecycle writers refuse with 409 and the local
    reconciler leave these workers alone."""
    plan: dict[str, Any] = {"token": uuid4().hex}
    with STATE_LOCK:
        apply_deployment_configuration(deployment_id, payload, request, rollout=plan)
    working = plan["item"]
    planned_profile = profile_revision(working)
    succeeded = roll_local_workers(working, plan["previous"], plan["oldSecrets"])
    with STATE_LOCK:
        deployments = read_json(DEPLOYMENTS_FILE, [])
        item = next((value for value in deployments if value.get("id") == deployment_id), None)
        conflict = not item or item.get("rolloutToken") != plan["token"]
        if conflict:
            # Another writer took over (stale claim). Put the previous secrets
            # back. A failed rollout already restored the old workers: leave
            # them running. Only a successful rollout's new workers are stopped.
            save_deployment_secrets(deployment_id, plan["oldSecrets"])
        if not conflict:
            item.clear(); item.update(working)
            item.pop("rolloutToken", None); item.pop("rolloutStartedAt", None)
            caller = identity(request)
            if not succeeded:
                write_json(DEPLOYMENTS_FILE, deployments)
                audit('deployment.rollout', deployment_id, 'failure', item['message'], actor=caller['name'], team_id=item.get('teamId', TECHNOLOGY_TEAM_ID))
                raise HTTPException(409, item['message'])
            item.pop('configurationPending', None)
            adopt_package_configuration(item)
            item.update(message='Rolling redeploy completed', updatedAt=now())
            write_json(DEPLOYMENTS_FILE, deployments)
            snapshot = configuration_snapshot(item, plan["environment"], True, plan["secretValues"])
            revision = record_revision("deployment", deployment_id, "deployment.configuration", snapshot, actor=caller["name"], team_id=item.get("teamId", TECHNOLOGY_TEAM_ID), detail=item["message"])
            audit("deployment.configuration", deployment_id, detail=f"revision {revision['revision']}", actor=caller["name"], team_id=item.get("teamId", TECHNOLOGY_TEAM_ID))
            return keep_later_profile(deployments, item, planned_profile,
                                      {**item, "health":deployment_health(item), "revision":revision["revision"]})
    if succeeded:
        terminate_instances(working, force=True)
        raise HTTPException(409, "The deployment changed during the rolling redeploy; its replacement workers were stopped")
    raise HTTPException(409, "The deployment changed during the rolling redeploy; the previous workers were restored")


def same_application(package: dict[str, Any], item: dict[str, Any]) -> bool:
    """Whether ``package`` is a version of the application ``item`` runs.

    Packages exported before manifests carried an applicationId have None on
    both sides, which compared equal and let any such package replace any
    other application. Without both ids the package artifact must match."""
    if package.get("applicationId") and item.get("applicationId"):
        return package["applicationId"] == item["applicationId"]
    artifact = lambda value: str(value or "").rsplit(":", 1)[0].casefold()  # noqa: E731
    return bool(artifact(package.get("packageId"))) and artifact(package.get("packageId")) == artifact(item.get("packageId"))


LIVE_DEPLOYMENT_STATES = {"RUNNING", "DEGRADED", "STARTING"}


def apply_deployment_configuration(deployment_id: str, payload: DeploymentConfigurationRequest, request: Request,
                                   rollout: dict[str, Any] | None = None, allow_version_change: bool = False):
    require_application_manager(request)
    deployments = read_json(DEPLOYMENTS_FILE, []); item = next((value for value in deployments if value.get("id") == deployment_id), None)
    if not item: raise HTTPException(404, "Deployment not found")
    require_application_write(request, item)
    require_no_rollout(item)
    if payload.rolling and rollout is None:
        raise HTTPException(500, "Rolling redeploys must be planned through rolling_deployment_configuration")
    package_id = payload.packageId or item.get('packageId')
    package = next((value for value in package_inventory() if value.get("packageId") == package_id and value.get("teamId", TECHNOLOGY_TEAM_ID) == item.get("teamId", TECHNOLOGY_TEAM_ID)), None)
    if not package: raise HTTPException(404, "Deployment package not found")
    upgrading = package_id != item.get('packageId')
    # allow_version_change: internal non-rolling version revert (stop/replace/start).
    if upgrading and (not (payload.rolling or allow_version_change) or not same_application(package, item)
                      or package.get('target') != item.get('target')):
        raise HTTPException(409, 'Select a version of the same application and deployment target for rolling upgrade')
    environment = payload.environment or item["environment"]
    if environment not in package_environments(package): raise HTTPException(400, "Environment is not available in this package")
    if environment != item["environment"]:
        guard_target_environment(request, environment, item.get("dataPlaneId") or item.get("machine"), "moving a deployment")
    required = required_secrets(package, environment)
    unknown = set(payload.secrets) - set(required)
    if unknown: raise HTTPException(400, f"Unknown secret keys: {', '.join(sorted(unknown))}")
    old_secrets = deployment_secret_values(deployment_id)
    secret_values = {**old_secrets, **payload.secrets}
    missing = [key for key in required if not secret_values.get(key)]
    if missing: raise HTTPException(422, f"Required secrets are missing: {', '.join(missing)}")
    # DEGRADED/STARTING deployments have live workers too: a redeploy must replace
    # them (drift reconcile), not just clear configurationPending.
    was_running = item.get("state") in LIVE_DEPLOYMENT_STATES
    current_slots = int(item.get("desiredInstances") or 1)
    local = (item.get('dataPlaneId') or item.get('machine')) == 'localhost'
    if payload.restartOnFailure and not local:
        raise HTTPException(409, 'Automatic worker restart is available on the local command adapter')
    if payload.rolling and (not was_running or not payload.redeploy or not local or deployment_health(item)['status'] != 'HEALTHY'
                            or payload.healthCheckEnabled is False or item.get('configurationPending')
                            or (payload.instances is not None and current_slots != payload.instances)
                            or len(item.get('instances', [])) != current_slots
                            or not all(instance_running(worker) for worker in item['instances'])):
        raise HTTPException(409, 'Rolling redeploy requires a running local deployment with healthy workers, unchanged instance count, and no pending configuration')
    if environment != item["environment"] or (payload.instances is not None and current_slots != payload.instances) or payload.redeploy:
        machine = item.get("dataPlaneId") or item.get("machine")
        plane = next((value for value in data_plane_inventory() if value["id"] == machine), None)
        if plane is None: raise HTTPException(409, "The deployment machine is no longer registered")
        require_namespace(item.get("teamId") or TECHNOLOGY_TEAM_ID, plane, item.get("namespace", "default"))
        check_machine_capacity(plane, environment, payload.instances or current_slots,
                               reserved_by_deployment=current_slots if item["state"] in LIVE_DEPLOYMENT_STATES | {"DEPLOYED"} else 0)
    if payload.instances is not None and payload.instances > current_slots:
        problem = _listeners.instances_problem(_listeners.of(item, environment, package), item.get("dataPlaneId") or item.get("machine") or "", payload.instances)
        if problem: raise HTTPException(409, problem)
    if payload.instances is not None and payload.instances != current_slots:
        run_deployment_guards(item.get("teamId") or TECHNOLOGY_TEAM_ID, item, payload.instances)
    previous = copy.deepcopy(item)
    item.update(environment=environment, requiredSecrets=required, updatedAt=now())
    if upgrading:
        item.update(packageId=package_id, packageStoragePath=package.get('storagePath'), pythonSource=package.get('pythonSource'),
                    starterStates={task_id: (getattr(payload, 'starterStates', None) or item.get('starterStates', {})).get(task_id, 'STARTED')
                                   for task_id in package.get('starterTaskIds', [])})
    if payload.instances is not None: item["desiredInstances"] = payload.instances
    if payload.healthCheckEnabled is not None: item["healthCheckEnabled"] = payload.healthCheckEnabled
    if payload.restartOnFailure is not None: item['restartOnFailure'] = payload.restartOnFailure
    save_deployment_secrets(deployment_id, secret_values)
    if payload.rolling:
        # Hand the planned record to rolling_deployment_configuration. The
        # stored record keeps its current configuration plus a rollout token
        # until the replacement workers are confirmed.
        plan_item, plan_previous = copy.deepcopy(item), copy.deepcopy(previous)
        item.clear(); item.update(copy.deepcopy(plan_previous))
        item.update(rolloutToken=rollout["token"], rolloutStartedAt=now(), message="Rolling redeploy in progress")
        write_json(DEPLOYMENTS_FILE, deployments)
        rollout.update(item=plan_item, previous=plan_previous, oldSecrets=old_secrets, secretValues=secret_values, environment=environment)
        return None
    caller = identity(request)
    redeploy_now = was_running and payload.redeploy

    def finish(all_deployments: list[dict], target: dict, error: Exception | None):
        if error is not None:
            target.update(state="FAILED", updatedAt=now(), lastError=str(getattr(error, "detail", error)), message="Redeploy failed")
            write_json(DEPLOYMENTS_FILE, all_deployments)
            audit("deployment.configuration", deployment_id, "failure", target["lastError"], actor=caller["name"], team_id=target.get("teamId", TECHNOLOGY_TEAM_ID))
            if isinstance(error, HTTPException): raise error
            raise HTTPException(500, f"Runtime adapter failed: {error}") from error
        if redeploy_now:
            adopt_package_configuration(target, package)
            if not local: target['runtimeGeneration'] = uuid4().hex
        if payload.redeploy:
            target.pop('configurationPending', None)
        elif was_running and (environment != previous['environment'] or current_slots != target['desiredInstances']
                              or payload.secrets or upgrading):
            target['configurationPending'] = True
        target['message'] = ('Configuration saved and redeployed'
                             if payload.redeploy else 'Configuration saved; redeploy pending' if target.get('configurationPending')
                             else 'Configuration saved')
        write_json(DEPLOYMENTS_FILE, all_deployments)
        snapshot = configuration_snapshot(target, environment, payload.rolling, secret_values)
        revision = record_revision("deployment", deployment_id, "deployment.configuration", snapshot, actor=caller["name"], team_id=target.get("teamId", TECHNOLOGY_TEAM_ID), detail=target["message"])
        audit("deployment.configuration", deployment_id, detail=f"revision {revision['revision']}", actor=caller["name"], team_id=target.get("teamId", TECHNOLOGY_TEAM_ID))
        return {**target, "health":deployment_health(target), "revision":revision["revision"]}

    if not (redeploy_now and local):
        return finish(deployments, item, None)
    # Stop the old workers and start the new ones outside STATE_LOCK.
    token, working = claim_deployment(deployments, item, previous, "Redeploy in progress")
    return ProcessPlan(deployment_id, token, working, act=lambda target: (terminate_instances(target), start_instances(target)),
                       finish=finish, rollback=lambda target: terminate_instances(target, force=True))

@app.post("/api/deployments/{deployment_id}/starters/{task_id}/{action}")
def starter_lifecycle(deployment_id: str, task_id: str, action: str, request: Request):
    with STATE_LOCK:
        result = apply_starter_lifecycle(deployment_id, task_id, action, request)
    return run_process_plan(result)


def apply_starter_lifecycle(deployment_id: str, task_id: str, action: str, request: Request):
    if action not in {"start", "stop"}: raise HTTPException(400, "Starter action must be start or stop")
    require_application_manager(request)
    deployments = read_json(DEPLOYMENTS_FILE, []); item = next((value for value in deployments if value.get("id") == deployment_id), None)
    if not item: raise HTTPException(404, "Deployment not found")
    require_application_write(request, item)
    require_no_rollout(item)
    package = deployment_package(item)
    if not package or task_id not in (package.get("starterTaskIds") or []): raise HTTPException(404, "Starter Task not found in this deployment package")
    original = copy.deepcopy(item)
    item.setdefault("starterStates", {})[task_id] = "STARTED" if action == "start" else "STOPPED"
    local_restart = item.get("state") == "RUNNING" and (item.get("dataPlaneId") or item.get("machine")) == "localhost"
    if action == "start" and item.get("state") == "RUNNING":
        _listeners.require_free_ports(item, request, only=task_id)
    if item.get('state') == 'RUNNING' and not local_restart: live_starters.next_generation(item)
    caller = identity(request)
    live = {"applied": False}

    def finish(all_deployments: list[dict], target: dict, error: Exception | None):
        if isinstance(error, StarterRefused):
            target.update(starterStates=dict(original.get("starterStates") or {}), updatedAt=now(), message=f"Starter {task_id} could not start: {error}")
            write_json(DEPLOYMENTS_FILE, all_deployments)
            audit(f"starter.{action}", deployment_id, "failure", str(error), actor=caller["name"], team_id=target.get("teamId", TECHNOLOGY_TEAM_ID))
            raise HTTPException(409, f"{error} The other Starter Tasks keep running.")
        if error is not None:
            target.update(state="FAILED", updatedAt=now(), lastError=str(getattr(error, "detail", error)), message=f"Starter {task_id} {action} failed")
            write_json(DEPLOYMENTS_FILE, all_deployments)
            audit(f"starter.{action}", deployment_id, "failure", target["lastError"], actor=caller["name"], team_id=target.get("teamId", TECHNOLOGY_TEAM_ID))
            if isinstance(error, HTTPException): raise error
            raise HTTPException(500, f"Runtime adapter failed: {error}") from error
        restarted = target.get('state') == 'RUNNING' and not live["applied"] and "liveGeneration" not in target
        if restarted:  # its workers started again with the saved configuration
            adopt_package_configuration(target, package)
            target.pop('configurationPending', None)
        target.update(updatedAt=now(), message=f"Starter {task_id} {'started' if action == 'start' else 'stopped'}")
        write_json(DEPLOYMENTS_FILE, all_deployments)
        record_revision("deployment", deployment_id, f"starter.{action}", {"starterStates":target["starterStates"]}, actor=caller["name"], team_id=target.get("teamId", TECHNOLOGY_TEAM_ID), detail=task_id)
        audit(f"starter.{action}", deployment_id, detail=task_id, actor=caller["name"], team_id=target.get("teamId", TECHNOLOGY_TEAM_ID))
        return {"deploymentId":deployment_id, "starterTaskId":task_id, "state":target["starterStates"][task_id], "starterStates":target["starterStates"],
                "workersRestarted":restarted if local_restart else None}

    def act(target: dict) -> None:
        live["applied"] = switch_local_starters(target, original.get("starterStates") or {}, task_id)
        if not live["applied"]:  # an older export, or saved configuration that waits for new workers
            terminate_instances(target)
            start_instances(target)

    if not local_restart:
        return finish(deployments, item, None)
    token, working = claim_deployment(deployments, item, original, f"Starter {task_id} {action} in progress")
    return ProcessPlan(deployment_id, token, working, act=act, finish=finish,
                       rollback=lambda target: None if live["applied"] else terminate_instances(target, force=True))

@app.get("/api/deployments/{deployment_id}/health")
def get_deployment_health(deployment_id: str, request: Request, history: bool = False):
    item = next((value for value in read_json(DEPLOYMENTS_FILE, []) if value.get("id") == deployment_id), None)
    if not item: raise HTTPException(404, "Deployment not found")
    require_asset(request, item)
    health = deployment_health(item)
    if history:
        snapshot = read_json(deployment_health_store(), {}).get(deployment_id, {})
        health.update(sampledAt=snapshot.get("sampledAt"), history=snapshot.get("history", []),
                      intervalSeconds=HEALTH_INTERVAL_SECONDS)
    return health


@app.get('/api/deployments/{deployment_id}/activity-metrics')
def deployment_activity_metrics(deployment_id: str, request: Request, start: date | None = None, end: date | None = None, format: str = 'json'):
    item = get_deployment(deployment_id, request)
    if start and end and start > end:
        raise HTTPException(422, 'Start date must be on or before end date')
    if format not in ('json', 'csv'):
        raise HTTPException(422, 'Choose JSON or CSV')
    start_time = f'{start}T00:00:00.000000+00:00' if start else None
    stop_time = f'{end + timedelta(days=1)}T00:00:00.000000+00:00' if end and end < date.max else None
    path = metrics_path()
    settings = activity_metrics.settings(path, deployment_id)
    if format == 'csv':
        return StreamingResponse(activity_metrics.csv_report(path, deployment_id, start_time, stop_time), media_type='text/csv',
                                 headers={'Content-Disposition': f'attachment; filename="activity-metrics-{safe(item["id"])}.csv"', 'Cache-Control': 'no-store'})
    report = activity_metrics.summary(path, deployment_id, start_time, stop_time) if settings['hasHistory'] else {'count': 0, 'failed': 0, 'activities': []}
    caller = identity(request)
    return {**settings, **report, 'deploymentId': deployment_id, 'start': start, 'end': end,
            'supported': metrics_collection_supported(item),
            'canConfigure': caller['teamId'] == TECHNOLOGY_TEAM_ID or 'Application Manager' in caller.get('roles', [])}


@app.put('/api/deployments/{deployment_id}/activity-metrics')
def configure_activity_metrics(deployment_id: str, payload: ActivityMetricsSettings, request: Request):
    item = get_deployment(deployment_id, request)
    require_application_write(request, item)
    if payload.enabled and not metrics_collection_supported(item):
        raise HTTPException(409, 'Activity timing collection requires a host-based data plane')
    result = activity_metrics.set_enabled(metrics_path(), deployment_id, payload.enabled, activity_metric_wire.timestamp(now()))
    audit('deployment.metrics.enable' if payload.enabled else 'deployment.metrics.disable', deployment_id,
          actor=identity(request)['name'], team_id=item.get('teamId', TECHNOLOGY_TEAM_ID))
    return result

@app.get("/api/revisions/{asset_type}/{asset_id}")
def revision_history(asset_type: str, asset_id: str, request: Request):
    if asset_type not in {"package", "deployment"}: raise HTTPException(400, "Unsupported revision asset type")
    values = [value for value in read_json(REVISIONS_FILE, []) if value.get("assetType") == asset_type and value.get("assetId") == asset_id]
    visible = visible_assets(request, values)
    return list(reversed(visible))


@app.get("/api/deployments/{deployment_id}/logs")
def deployment_logs(deployment_id: str, request: Request, lines: int = 300):
    item = get_deployment(deployment_id, request)
    output = []
    limit = min(max(lines, 1), 2000)
    for entry in load_remote_logs(item):
        if isinstance(entry, dict) and isinstance(entry.get("lines"), list):
            output.append({"instanceId": entry.get("instanceId", "remote"), "lines": entry["lines"][-limit:]})
    for instance in item.get("instances", []):
        log_path = worker_log_path(instance.get("log"))
        if log_path is None:
            continue
        # The tail spans the rotated files (<log>.1, <log>.2 ...) when the
        # active file is short. tail_lines splits on "\n" only: U+2028/U+0085
        # inside logged JSON values must not appear as separate (forged) records.
        lines = log_files.tail_lines(log_path, 2 * 1024 * 1024)
        if lines or log_path.is_file():
            output.append({"instanceId": instance["id"], "lines": lines[-limit:]})
        console = worker_log_path(instance.get("consoleLog"))
        if console is not None:
            lines = log_files.tail_lines(console, 256 * 1024)
            if any(line.strip() for line in lines):
                output.append({"instanceId": f"{instance['id']} console", "stream": "console", "lines": lines[-limit:]})
    return output


def worker_log_path(value: Any) -> Path | None:
    """A localhost worker log path recorded on an instance, only if it lies in LOGS_DIR."""
    if not value:
        return None
    path = Path(str(value))
    try:
        if path.is_symlink() or LOGS_DIR.resolve() not in path.resolve().parents:
            return None
    except OSError:
        return None
    return path


def audit_inventory(limit: int = 250, team_id: str | None = None):
    values = read_json(AUDIT_FILE, [])
    if team_id is not None:
        values = [item for item in values if item.get("teamId") == team_id]
    return list(reversed(values[-min(max(limit, 1), 1000):]))


@app.get("/api/audit")
def list_audit(request: Request, limit: int = 250):
    require_technology(request)
    return audit_inventory(limit)


@app.get("/api/monitoring")
def monitoring(request: Request):
    require_technology(request)
    deployments, machines = deployment_inventory(), data_plane_inventory()
    states: dict[str, int] = {}
    for item in deployments:
        states[item.get("state", "UNKNOWN")] = states.get(item.get("state", "UNKNOWN"), 0) + 1
    return {"time": now(), "deploymentStates": states, "runningInstances": sum(1 for item in deployments for instance in item.get("instances", []) if instance.get("state") == "RUNNING"), "machines": {"total": len(machines), "online": len([item for item in machines if item.get("status") == "ONLINE"])}, "dataPlanes": {"total": len(machines), "running": len([item for item in machines if item.get("status") == "ONLINE"]), "warning":len([item for item in machines if item.get("status") == "REGISTERED"]), "critical":len([item for item in machines if item.get("status") == "OFFLINE"])}, "runtimeAdapterConfigured": bool(RUNTIME_COMMAND), "recentFailures": [item for item in deployments if item.get("state") == "FAILED"][-20:]}


@app.get("/api/operator/telemetry-history")
def telemetry_history(request: Request, dataPlaneId: str | None = None, limit: int = 120):
    require_technology(request)
    allowed = {item.get("id") for item in data_plane_inventory()}
    if dataPlaneId and dataPlaneId not in allowed:
        raise HTTPException(404, "Data plane not found")
    count = min(max(limit, 1), 720)
    history = read_json(TELEMETRY_FILE, {})
    return {plane_id: history.get(plane_id, [])[-count:] for plane_id in allowed if not dataPlaneId or plane_id == dataPlaneId}


@app.get("/api/observability")
def observability(request: Request, dataPlaneId: str | None = None, teamId: str | None = None):
    if teamId: requested_asset_team(request, teamId)
    caller = identity(request); deployments = [item for item in visible_assets(request, deployment_inventory(), teamId) if not dataPlaneId or (item.get("dataPlaneId") or item.get("machine")) == dataPlaneId]
    # Every team may call this route, but a team without these areas must not see its applications here either.
    deployments = section_access.without_hidden(deployments, caller, read_json(TEAMS_FILE, []), "applications", "environments", "workers")
    planes = [item for item in data_plane_inventory() if not dataPlaneId or item.get("id") == dataPlaneId] if caller.get("teamId") == TECHNOLOGY_TEAM_ID else []
    running = [instance for item in deployments for instance in item.get("instances", []) if instance.get("state") == "RUNNING"]
    total = int(REQUEST_METRICS["total"]) if caller.get("teamId") == TECHNOLOGY_TEAM_ID else 0; errors = int(REQUEST_METRICS["errors"]) if caller.get("teamId") == TECHNOLOGY_TEAM_ID else 0
    return {"time":now(), "filter":{"dataPlaneId":dataPlaneId or "*", "teamId":teamId or caller.get("teamId")}, "summary":{"applications":len({item.get('application') for item in deployments}), "deployments":len(deployments), "runningInstances":len(running), "requestCount":total, "errorCount":errors, "errorRate":round(errors / total * 100, 2) if total else 0}, "dataPlanes":[{"id":item.get("id"), "name":item.get("name"), "status":item.get("status"), "tunnelStatus":item.get("tunnelStatus"), "cpuPercent":item.get("cpuPercent"), "memoryPercent":item.get("memoryPercent"), "memoryUsedBytes":item.get("memoryUsedBytes"), "memoryAvailableBytes":item.get("memoryAvailableBytes"), "memoryTotalBytes":item.get("memoryTotalBytes"), "diskPercent":item.get("diskPercent"), "diskFreeBytes":item.get("diskFreeBytes"), "loadAverage":item.get("loadAverage"), "processCount":item.get("processCount"), "telemetry":item.get("telemetry", {}), "lastHeartbeat":item.get("lastHeartbeat")} for item in planes], "applications":[{"id":item.get("id"), "name":item.get("application"), "state":item.get("state"), "dataPlaneId":item.get("dataPlaneId") or item.get("machine"), "namespace":item.get("namespace", "default"), "instances":len(item.get("instances", [])), "lastError":item.get("lastError")} for item in deployments], "requests":{"total":total, "errors":errors, "routes":dict(REQUEST_METRICS["routes"]) if caller.get("teamId") == TECHNOLOGY_TEAM_ID else {}, "recentErrors":list(REQUEST_METRICS["recentErrors"]) if caller.get("teamId") == TECHNOLOGY_TEAM_ID else []}, "resources":resource_inventory(dataPlaneId) if caller.get("teamId") == TECHNOLOGY_TEAM_ID else []}


@app.get("/api/operator/runtime-tree")
def runtime_tree(request: Request):
    caller = identity(request); deployments = visible_assets(request, deployment_inventory())
    planes = data_plane_inventory(); capabilities = read_json(CAPABILITIES_FILE, [])
    process_states = read_json(PROCESS_STATES_FILE, {})  # once, not once per worker
    if not isinstance(process_states, dict): process_states = {}
    result = []
    for plane in planes:
        if caller.get("teamId") != TECHNOLOGY_TEAM_ID and not any((item.get("dataPlaneId") or item.get("machine")) == plane.get("id") for item in deployments): continue
        plane_caps = [dict(item) for item in capabilities if item.get("dataPlaneId") == plane.get("id")
                      and team_can_use_namespace(caller["teamId"], plane["id"], item.get("namespace", "default"))]
        plane_apps = [item for item in deployments if (item.get("dataPlaneId") or item.get("machine")) == plane.get("id")]
        result.append({"id":plane.get("id"), "name":plane.get("name"), "status":plane.get("status"), "capabilities":[{**cap, "applications":[{**item, "instances":[{**instance, "taskId":(process_states.get(instance.get("id"), {}) or {}).get("taskId", "runtime")} for instance in item.get("instances", [])]} for item in plane_apps if item.get("capabilityId") == cap.get("id")]} for cap in plane_caps]})
    return {"time":now(), "dataPlanes":result}


@app.get("/api/operator/process-instances")
def process_instances(request: Request, deploymentId: str | None = None):
    deployments = visible_assets(request, deployment_inventory())
    if deploymentId: deployments = [item for item in deployments if item.get("id") == deploymentId]
    return operator_process_instances(deployments)


@app.get("/api/operator/runtime-workers")
def runtime_workers(request: Request, deploymentId: str | None = None):
    caller = identity(request)
    result = []
    for item in visible_assets(request, deployment_inventory()):
        if item.get("state") == "UNDEPLOYED" or (deploymentId and item["id"] != deploymentId):
            continue
        machine = item.get("dataPlaneId") or item.get("machine")
        for worker in item.get("instances", []):
            local = machine == "localhost"
            process = owned_worker(worker) if local and worker.get("state") == "RUNNING" else None
            usage = process_usage(process, threads=bool(deploymentId), include_children=bool(deploymentId)) if process else {}
            if not local:
                keys = ("rssBytes", "averageCpuPercent", "threadCount", "threads") if deploymentId else ("rssBytes", "averageCpuPercent", "threadCount")
                usage = {key: worker[key] for key in keys if key in worker}
            can_manage = caller.get("teamId") == TECHNOLOGY_TEAM_ID or "Application Manager" in caller.get("roles", [])
            result.append({"deploymentId": item["id"], "instanceId": worker["id"], "application": item.get("application"),
                           "machine": machine, "teamId": item.get("teamId"), "pid": worker.get("pid"),
                           "state": worker.get("state"), "startedAt": worker.get("startedAt"),
                           "canKill": bool(process and can_manage),
                           "canKillDeployment": bool(not local and can_manage and item.get("state") == "RUNNING" and worker.get("state") == "RUNNING"),
                           **usage})
    technology = caller.get("teamId") == TECHNOLOGY_TEAM_ID
    control_plane = {"pid": os.getpid(), **process_usage(psutil.Process(), threads=True)} if technology and not deploymentId else None
    return {"controlPlane": control_plane, "workers": result}


@app.get("/api/operator/metrics")
def operator_metrics(request: Request):
    deployments = visible_assets(request, deployment_inventory()); instances = operator_process_instances(deployments)
    completed = [item for item in instances if item.get("status") in {"COMPLETED", "SUCCESS"}]
    failed = [item for item in instances if item.get("status") in {"FAILED", "FAULTED"}]
    # Heartbeat execution summaries are aggregated by machine and cannot be
    # disaggregated for a delivery team sharing that machine.
    planes = data_plane_inventory() if identity(request).get('teamId') == TECHNOLOGY_TEAM_ID else []
    task_counts: dict[str, dict[str, int]] = {}; activity_counts: dict[str, dict[str, int]] = {}
    for plane in planes:
        execution = (plane.get("telemetry") or {}).get("execution") or {}
        for kind, target in (("tasks", task_counts), ("activities", activity_counts)):
            for item in execution.get(kind, []) if isinstance(execution.get(kind), list) else []:
                name = str(item.get("name") or "unknown")
                bucket = target.setdefault(name, {"total": 0, "completed": 0, "failed": 0})
                for key in bucket: bucket[key] += int(item.get(key) or 0)
    compact = lambda values: [{"name":name, **count} for name, count in sorted(values.items(), key=lambda value: (-value[1]["total"], value[0]))[:12]]
    return {"time":now(), "applications":len({item.get("application") for item in deployments}), "instances":len(instances), "running":len([item for item in instances if item.get("status") == "RUNNING"]), "completed":len(completed), "failed":len(failed), "successRate":round(len(completed) / (len(completed) + len(failed)) * 100, 2) if completed or failed else 0, "requests":REQUEST_METRICS["total"] if identity(request).get("teamId") == TECHNOLOGY_TEAM_ID else 0, "dataPlanes":[{"id":item.get("id"), "name":item.get("name"), "status":item.get("status"), "system":(item.get("telemetry") or {}).get("system", {})} for item in planes], "tasks":compact(task_counts), "activities":compact(activity_counts)}


@app.get("/api/operator/commands")
def operator_commands(request: Request, limit: int = 250):
    team = identity(request).get("teamId")
    # The limit applies to what the caller may see: filtering the newest events of
    # all teams afterwards left a delivery team with an almost empty list.
    return audit_inventory(limit, None if team == TECHNOLOGY_TEAM_ID else team)


@app.get("/api/alerts")
@locked
def list_alerts(request: Request):
    require_technology(request); values = read_json(ALERTS_FILE, [])
    planes, deployments = data_plane_inventory(), deployment_inventory()
    # Aggregate once per plane: evaluating each rule against every deployment
    # (with a health check per deployment) was O(rules x deployments).
    offline, failed, unhealthy = Counter(), Counter(), Counter()
    # Health checks are only needed by enabled unhealthy-application rules.
    needs_health = any(alert.get("enabled", True) and alert.get("type") == "unhealthy-application" for alert in values)
    for plane in planes:
        if plane.get("status") != "ONLINE": offline[plane.get("id")] += 1
    for deployment in deployments:
        plane_id = deployment.get("dataPlaneId") or deployment.get("machine")
        if deployment.get("state") == "FAILED": failed[plane_id] += 1
        if needs_health and deployment.get("state") != "UNDEPLOYED" and deployment_health(deployment)["status"] in HEALTH_ATTENTION_STATUSES:
            unhealthy[plane_id] += 1
    resources: dict[tuple[str, str | None], list[float]] = {}
    def measured(metric: str, plane_id: str | None) -> list[float]:
        key = (metric, plane_id)
        if key not in resources:
            reported = [(plane.get("telemetry") or {}).get("system", {}).get(metric, plane.get(metric))
                        for plane in planes if not plane_id or plane.get("id") == plane_id]
            resources[key] = [float(item) for item in reported if isinstance(item, (int, float)) and not isinstance(item, bool) and math.isfinite(item)]
        return resources[key]
    evaluated_at, transitioned = now(), False
    for alert in values:
        previous = alert.get("state")
        plane_id = alert.get("dataPlaneId") or None
        pick = lambda counts: counts[plane_id] if plane_id else sum(counts.values())
        kind = alert.get("type"); value: float | None = 0
        try:
            threshold = float(alert.get("threshold", 0))
        except (TypeError, ValueError):
            threshold = math.inf
        if not alert.get("enabled", True):
            state, value = "DISABLED", None
        elif kind == "offline-data-plane": value = pick(offline)
        elif kind == "failed-deployment": value = pick(failed)
        elif kind == "unhealthy-application": value = pick(unhealthy)
        elif kind == "resource-threshold":
            samples = measured(alert.get("metric") or "cpuPercent", plane_id)
            value = max(samples) if samples else None
        if alert.get("enabled", True):
            state = "NO_DATA" if value is None else "FIRING" if value >= threshold else "OK"
        alert.update(value=value, state=state, evaluatedAt=evaluated_at)
        if state != previous:
            # Persist only lifecycle transitions; a GET no longer rewrites the file.
            alert.update(previousState=previous, lastTransitionAt=evaluated_at,
                         **({"firingSince": evaluated_at} if state == "FIRING" else {}))
            if state != "FIRING": alert.pop("firingSince", None)
            transitioned = True
    if transitioned:
        write_json(ALERTS_FILE, values)
    return values


@app.post("/api/alerts")
@locked
def create_alert(payload: dict[str, Any], request: Request):
    require_technology(request)
    if not isinstance(payload.get("type"), str) or payload["type"] not in {"offline-data-plane", "failed-deployment", "unhealthy-application", "resource-threshold"}: raise HTTPException(400, "Unsupported alert type")
    metric = str(payload.get("metric") or "cpuPercent")
    if payload["type"] == "resource-threshold" and metric not in {"cpuPercent", "memoryPercent", "diskPercent"}: raise HTTPException(400, "Unsupported resource metric")
    plane_id = str(payload.get("dataPlaneId") or "")
    if plane_id and not any(plane.get("id") == plane_id for plane in data_plane_inventory()): raise HTTPException(404, "Data plane not found")
    raw_threshold = payload.get("threshold", 1)
    try:
        if isinstance(raw_threshold, bool) or not isinstance(raw_threshold, (int, float, str)): raise ValueError
        threshold = float(raw_threshold)  # non-numeric text used to fail with HTTP 500
    except ValueError:
        raise HTTPException(400, "Alert threshold must be a number") from None
    if not math.isfinite(threshold) or threshold <= 0 or (payload["type"] == "resource-threshold" and threshold > 100): raise HTTPException(400, "Alert threshold is out of range")
    values = read_json(ALERTS_FILE, []); item = {"id":str(uuid4()), "name":str(payload.get("name") or payload["type"])[:200], "type":payload["type"], "threshold":threshold, "metric":metric if payload["type"] == "resource-threshold" else None, "dataPlaneId":plane_id or None, "enabled":bool(payload.get("enabled", True)), "createdAt":now()}
    # Repeated submissions created dozens of identical rules (alerts.json grew
    # without bound and every rule fired separately).
    if any((value.get("type"), value.get("metric"), value.get("dataPlaneId") or None, value.get("threshold")) == (item["type"], item["metric"], item["dataPlaneId"], threshold) for value in values):
        raise HTTPException(409, "An identical alert rule already exists")
    if len(values) >= LEGACY_ALERT_LIMIT: raise HTTPException(409, f"At most {LEGACY_ALERT_LIMIT} alert rules can be defined")
    values.append(item); write_json(ALERTS_FILE, values); audit("alert.create", item["id"], detail=item["name"]); return item


LEGACY_ALERT_LIMIT = 200


@app.delete("/api/alerts/{alert_id}")
@locked
def delete_alert(alert_id: str, request: Request):
    require_technology(request); values = read_json(ALERTS_FILE, []); updated = [item for item in values if item.get("id") != alert_id]
    if len(updated) == len(values): raise HTTPException(404, "Alert not found")
    write_json(ALERTS_FILE, updated); audit("alert.delete", alert_id); return {"deleted":True, "id":alert_id}


@app.post("/api/deployments/{deployment_id}/instances/{instance_id}/{action}")
def instance_action(deployment_id: str, instance_id: str, action: str, request: Request,
                    expectedPid: int | None = None, expectedStart: str | None = None):
    with STATE_LOCK:
        result = apply_instance_action(deployment_id, instance_id, action, request, expectedPid, expectedStart)
    return run_process_plan(result)


def apply_instance_action(deployment_id: str, instance_id: str, action: str, request: Request,
                          expected_pid: int | None, expected_start: str | None):
    if action not in {"start", "stop", "restart", "suspend", "resume", "kill"}: raise HTTPException(400, "Unsupported instance action")
    require_application_manager(request); deployments = read_json(DEPLOYMENTS_FILE, []); item = next((value for value in deployments if value.get("id") == deployment_id), None)
    if not item: raise HTTPException(404, "Deployment not found")
    require_application_write(request, item); require_no_rollout(item)
    instance = next((value for value in item.get("instances", []) if value.get("id") == instance_id), None)
    if not instance: raise HTTPException(404, "Runtime instance not found")
    if action in {"suspend", "resume"}:
        # This only changed the word shown in the console; the worker went on taking jobs.
        raise HTTPException(409, "One worker cannot be suspended. Pause the application's intake under Runtime operations, or stop the worker.")
    if (item.get("dataPlaneId") or item.get("machine")) != "localhost": raise HTTPException(409, "Instance-level control requires a connected remote agent implementation")
    else:
        if action in {"stop", "kill"}:
            if instance.get("state") != "RUNNING" or not instance_running(instance):
                raise HTTPException(409, "This runtime instance is no longer running")
            if action == "kill" and (expected_pid != instance.get("pid") or expected_start != instance.get("startedAt")):
                raise HTTPException(409, "The runtime worker has changed. Refresh the list before killing it.")
        else:
            require_local_runtime(item)
            if action == "start" and instance_running(instance):
                raise HTTPException(409, "This runtime instance is already running.")
            plane = next(value for value in data_plane_inventory() if value["id"] == "localhost")
            slots = int(item.get("desiredInstances") or 1)
            check_machine_capacity(plane, item["environment"], slots,
                                   reserved_by_deployment=slots if item["state"] in {"RUNNING", "DEPLOYED"} else 0)
        caller = identity(request)
        find = lambda target: next(value for value in target.get("instances", []) if value.get("id") == instance_id)

        def act(target: dict) -> None:
            worker = find(target)
            if action in {"stop", "kill"}:
                terminate_instance(worker, force=action == "kill")
                return
            if action == "restart":
                terminate_instance(worker)
            worker.update(start_instance(target, int(worker["ordinal"])))

        def finish(all_deployments: list[dict], target: dict, error: Exception | None):
            target["updatedAt"] = now()
            if error is None:
                if action in {"stop", "kill"}:
                    if not any(value.get("state") == "RUNNING" for value in target.get("instances", [])):
                        target.update(state="STOPPED", message="All runtime instances stopped")
                else:
                    target["state"] = "RUNNING"
            elif action == "restart":
                # The old worker is gone and the new one did not start. Reconcile only looks at
                # RUNNING workers, so the deployment stayed RUNNING without this worker for good.
                worker = find(target)
                if not instance_running(worker):
                    detail = str(getattr(error, "detail", error))[:1000]
                    worker.update(state="FAILED", stoppedAt=now())
                    target.update(state="FAILED", lastError=f"Worker {instance_id} could not be restarted: {detail}",
                                  message="One or more runtime instances failed")
            write_json(DEPLOYMENTS_FILE, all_deployments)
            if error is not None:
                audit(f"instance.{action}", instance_id, "failure", str(getattr(error, "detail", error)), actor=caller["name"], team_id=target.get("teamId", TECHNOLOGY_TEAM_ID))
                if isinstance(error, HTTPException): raise error
                raise HTTPException(500, f"Runtime adapter failed: {error}") from error
            audit(f"instance.{action}", instance_id, actor=caller["name"], team_id=target.get("teamId", TECHNOLOGY_TEAM_ID))
            return {"deploymentId":deployment_id, "instanceId":instance_id, "action":action, "state":find(target).get("state")}

        token, working = claim_deployment(deployments, item, copy.deepcopy(item), f"Instance {action} in progress")
        return ProcessPlan(deployment_id, token, working, act, finish,
                           rollback=None if action in {"stop", "kill"} else lambda target: terminate_instance(find(target), force=True))


@app.post("/api/deployments/bulk")
def bulk_deployment_action(payload: dict[str, Any], request: Request):
    action = payload.get("action"); ids = payload.get("deploymentIds") or []
    if not isinstance(action, str) or action not in {"start", "stop", "restart", "undeploy"} or not isinstance(ids, list) or not ids: raise HTTPException(400, "Provide deploymentIds and a supported action")
    # One request ran an unbounded list, and a repeated id ran the action twice.
    ids = list(dict.fromkeys(str(value) for value in ids))
    if len(ids) > BULK_LIMIT: raise HTTPException(422, f"At most {BULK_LIMIT} deployments per bulk action")

    def run(deployment_id):
        try: return lifecycle(str(deployment_id), action, request)
        except HTTPException as error: return {"id":deployment_id, "error":error.detail}
        except Exception as error:  # one broken deployment must not hide the results of the others
            logging.getLogger(__name__).exception("Bulk %s of %s failed", action, deployment_id)
            return {"id":deployment_id, "error":f"Unexpected error ({type(error).__name__}); see the Control Plane log"}
    # Stopping a deployment waits for its workers to drain (up to their grace
    # period); one after the other a bulk stop took the sum. Each lifecycle
    # call claims its own deployment, so stops run side by side. Starts and
    # restarts stay sequential: each checks machine slots against the
    # committed state of the previous one.
    parallel = BULK_PARALLEL if action in {"stop", "undeploy"} else 1
    with ThreadPoolExecutor(max_workers=max(1, min(parallel, len(ids)))) as pool:
        results = list(pool.map(run, ids))
    return {"action":action, "results":results}


BULK_LIMIT = 500
BULK_PARALLEL = 16


@app.get("/api/deployments/{deployment_id}/compare")
def compare_deployment(deployment_id: str, request: Request, revision: int | None = None):
    item = get_deployment(deployment_id, request); revisions = [x for x in read_json(REVISIONS_FILE, []) if x.get("assetType") == "deployment" and x.get("assetId") == deployment_id]
    target = next((x for x in revisions if int(x.get("revision", 0)) == revision), None) if revision is not None else (revisions[-1] if revisions else None)
    if revision is not None and target is None: raise HTTPException(404, "Deployment revision not found")
    current = {"packageId":item.get('packageId'), "environment":item.get("environment"), "instances":item.get("desiredInstances"), "healthCheckEnabled":item.get("healthCheckEnabled", True), "restartOnFailure":item.get('restartOnFailure', False), "starterStates":item.get("starterStates", {})}
    previous = deployment_state_at(revisions, target)  # what no revision recorded is not a change
    return {"deploymentId":deployment_id, "current":current, "revision":target, "changes":{key:{"from":previous.get(key), "to":value} for key,value in current.items() if key in previous and previous[key] != value}}


@app.get("/api/deployments/{deployment_id}/backup")
def backup_deployment(deployment_id: str, request: Request):
    item = get_deployment(deployment_id, request); root = deployment_package_path(item)
    if not root.exists(): raise HTTPException(404, "Deployment package is not available")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in root.rglob("*"):
            name = path.relative_to(root).as_posix()
            # A packaged deployment-state.json made the backup unrestorable (two
            # state documents); dot files are write_json recovery copies.
            if path.is_file() and not path.is_symlink() and name.casefold() != "deployment-state.json" and not path.name.startswith("."):
                archive.write(path, name)
        archive.writestr("deployment-state.json", json.dumps({"deploymentId":item.get("id"), "packageId":item.get("packageId"), "environment":item.get("environment"), "dataPlaneId":item.get("dataPlaneId") or item.get("machine"), "namespace":item.get("namespace") or "default", "desiredInstances":item.get("desiredInstances"), "healthCheckEnabled":item.get("healthCheckEnabled", True)}, indent=2))
    return Response(buffer.getvalue(), media_type="application/zip", headers={"Content-Disposition":f"attachment; filename={safe(item.get('application', deployment_id))}-backup.zip"})


@app.post("/api/deployments/{deployment_id}/restore")
def restore_deployment(deployment_id: str, request: Request, file: UploadFile = File(...),
                       secret_json: str | None = Form(None, alias="secrets")):
    require_application_manager(request)
    state = read_backup_state(file)
    supplied: dict[str, str] = {}
    if secret_json:
        try:
            supplied = json.loads(secret_json)
        except ValueError as error:
            raise HTTPException(400, "secrets must be a JSON object of secret names and values") from error
        if not isinstance(supplied, dict) or any(not isinstance(key, str) or not isinstance(value, str) for key, value in supplied.items()):
            raise HTTPException(400, "secrets must be a JSON object of secret names and values")
    with STATE_LOCK:
        return apply_deployment_restore(deployment_id, request, state, file.filename or "backup", supplied)


def read_backup_state(file: UploadFile) -> dict:
    state_limit = 1024 * 1024
    file.file.seek(0, io.SEEK_END)
    if file.file.tell() > MAX_PACKAGE_BYTES:
        raise HTTPException(413, "Backup exceeds the configured upload limit")
    file.file.seek(0)
    try:
        with zipfile.ZipFile(file.file) as archive:
            matches = [member for member in archive.infolist() if member.filename == "deployment-state.json"]
            if len(matches) != 1:
                raise ValueError("Expected one deployment-state.json")
            if matches[0].file_size > state_limit:
                raise HTTPException(413, "Deployment backup state exceeds 1 MiB")
            with archive.open(matches[0]) as source:
                raw = source.read(state_limit + 1)
            if len(raw) > state_limit:
                raise HTTPException(413, "Deployment backup state exceeds 1 MiB")
            state = json.loads(raw)
            if not isinstance(state, dict):
                raise ValueError("Expected a deployment state object")
            return state
    except (ValueError, RuntimeError, EOFError, OSError, zipfile.BadZipFile, NotImplementedError, RecursionError, zlib.error) as error:
        raise HTTPException(400, "The backup archive is invalid or missing deployment-state.json") from error


def require_no_live_local_workers(item: dict, action: str) -> None:
    """A FAILED local deployment can keep surviving workers; replacing its
    instance list or placement would orphan them as untracked processes."""
    if (item.get("dataPlaneId") or item.get("machine")) != "localhost":
        return
    alive = [worker.get("id") for worker in item.get("instances") or [] if isinstance(worker, dict) and instance_running(worker)]
    if alive:
        raise HTTPException(409, f"Runtime workers are still running ({', '.join(map(str, alive))}). "
                                 f"Stop the deployment before {action} it.")


def forget_plane_reports(item: dict) -> None:
    """Reports from the previous data plane do not describe the new one."""
    item["instances"] = []
    for key in ("healthReport", "remoteLogs", "reportedStarterStates", "forceStop"):
        item.pop(key, None)
    remote_logs_path(item["id"]).unlink(missing_ok=True)
    REPORT_PERSISTED.pop(item["id"], None)


def apply_deployment_restore(deployment_id: str, request: Request, state: dict, filename: str,
                             supplied_secrets: dict[str, str] | None = None):
    deployments = read_json(DEPLOYMENTS_FILE, [])
    item = next((value for value in deployments if value.get("id") == deployment_id), None)
    if not item: raise HTTPException(404, "Deployment not found")
    require_application_write(request, item); require_no_rollout(item)
    if item.get("state") not in {"UNDEPLOYED", "STOPPED", "FAILED", "DEPLOYED"}: raise HTTPException(409, "Stop or undeploy the application before restoring it")
    require_no_live_local_workers(item, "restoring")
    if state.get("packageId") and state.get("packageId") != item.get("packageId"): raise HTTPException(400, "Backup belongs to a different application package")
    old_plane = item.get("dataPlaneId") or item.get("machine")
    # Backups of records that predate data planes carry null placement fields.
    plane_id = state.get("dataPlaneId") if state.get("dataPlaneId") is not None else old_plane
    namespace = state.get("namespace") if state.get("namespace") is not None else item.get("namespace") or "default"
    environment = state.get("environment", item.get("environment"))
    replicas = state.get("desiredInstances", item.get("desiredInstances", 1))
    health = state.get("healthCheckEnabled", item.get("healthCheckEnabled", True))
    if (not all(isinstance(value, str) and value for value in (plane_id, namespace, environment))
            or type(replicas) is not int or not 1 <= replicas <= 100 or type(health) is not bool):
        raise HTTPException(400, "The backup has invalid environment, placement, instance count, or health settings")
    if environment != item.get("environment") or plane_id != old_plane:
        guard_target_environment(request, environment, plane_id, "restoring a backup")
    if supplied_secrets:  # multipart: the scope check of the middleware cannot see them
        from . import governance
        governance.require_target_scopes(request, environment, ("secrets",), "restoring secrets")
    plane = next((value for value in data_plane_inventory() if value["id"] == plane_id), None)
    if not plane: raise HTTPException(404, "Data plane not found")
    if item.get("target") == "cloud" and plane.get("type") != "kubernetes":
        raise HTTPException(400, "Cloud packages require a Kubernetes data plane")
    team = item.get("teamId") or TECHNOLOGY_TEAM_ID
    capability = runtime_placement(team, plane, namespace, None)
    package = next((value for value in package_inventory()
                    if value["packageId"] == item["packageId"] and (value.get("teamId") or TECHNOLOGY_TEAM_ID) == team), None)
    if not package or environment not in package_environments(package):
        raise HTTPException(400, "Environment is not available in this package")
    reserved = int(item.get("desiredInstances") or 1) if old_plane == plane_id and item["state"] == "DEPLOYED" else 0
    check_machine_capacity(plane, environment, replicas, reserved_by_deployment=reserved)
    run_deployment_guards(team, item, replicas)
    supplied_secrets = supplied_secrets or {}
    required, missing = missing_deployment_secrets(item, environment, package, supplied_secrets)
    unknown = sorted(set(supplied_secrets) - set(required))
    if unknown:
        raise HTTPException(400, f"Unknown secret keys for environment {environment}: {', '.join(unknown)}")
    if missing:
        # Undeploy discards secrets, and the backup never contains them.
        raise HTTPException(409, f"Cannot restore: environment {environment} requires secrets that are not configured: "
                                 f"{', '.join(missing)}. Supply them with the restore request.")
    if supplied_secrets:
        save_deployment_secrets(deployment_id, {**deployment_secret_values(deployment_id), **supplied_secrets})
    item.update(machine=plane_id, dataPlaneId=plane_id, namespace=namespace, capabilityId=capability["id"],
                environment=environment, desiredInstances=replicas, healthCheckEnabled=health,
                requiredSecrets=required, state="DEPLOYED", instances=[],
                updatedAt=now(), lastError=None, message="Deployment configuration restored from backup")
    if old_plane != plane_id:
        forget_plane_reports(item)
    write_json(DEPLOYMENTS_FILE, deployments)
    caller = identity(request)
    audit("deployment.restore", deployment_id, detail=filename, actor=caller["name"], team_id=team)
    record_revision("deployment", deployment_id, "deployment.restore",
                    {"environment": environment, "dataPlaneId": plane_id, "namespace": namespace, "instances": replicas},
                    actor=caller["name"], team_id=team, detail="Restored deployment backup")
    return item


@app.post("/api/deployments/{deployment_id}/move")
def move_deployment(deployment_id: str, payload: dict[str, Any], request: Request):
    with STATE_LOCK:
        return apply_deployment_move(deployment_id, payload, request)


def apply_deployment_move(deployment_id: str, payload: dict[str, Any], request: Request):
    require_application_manager(request); deployments = read_json(DEPLOYMENTS_FILE, []); item = next((value for value in deployments if value.get("id") == deployment_id), None)
    if not item: raise HTTPException(404, "Deployment not found")
    require_application_write(request, item); require_no_rollout(item)
    plane_id, namespace = str(payload.get("dataPlaneId") or ""), str(payload.get("namespace") or item.get("namespace", "default"))
    plane = next((value for value in data_plane_inventory() if value.get("id") == plane_id), None)
    if not plane: raise HTTPException(404, "Data plane not found")
    if item.get("target") == "cloud" and plane.get("type") != "kubernetes":
        raise HTTPException(400, "Cloud packages require a Kubernetes data plane")
    capability = runtime_placement(item.get("teamId") or TECHNOLOGY_TEAM_ID, plane, namespace, payload.get("capabilityId"))
    if item.get("state") == "RUNNING": raise HTTPException(409, "Stop or undeploy the application before moving it")
    require_no_live_local_workers(item, "moving")
    # Same placement rules as a new deployment: paused machines, environment
    # allow-lists and free slots apply to the destination.
    slots = int(item.get("desiredInstances") or 1)
    same_plane = (item.get("dataPlaneId") or item.get("machine")) == plane_id
    check_machine_capacity(plane, item["environment"], slots,
                           reserved_by_deployment=slots if same_plane and item.get("state") == "DEPLOYED" else 0)
    item.update(dataPlaneId=plane_id, machine=plane_id, namespace=namespace, capabilityId=capability["id"], updatedAt=now(), message="Deployment target updated; start to activate the new target")
    if not same_plane:
        forget_plane_reports(item)
    write_json(DEPLOYMENTS_FILE, deployments); caller = identity(request); audit("deployment.move", deployment_id, detail=f"{plane_id} / {namespace}", actor=caller["name"], team_id=item.get("teamId", TECHNOLOGY_TEAM_ID)); record_revision("deployment", deployment_id, "deployment.move", {"dataPlaneId":plane_id, "namespace":namespace, "capabilityId":capability["id"]}, actor=caller["name"], team_id=item.get("teamId", TECHNOLOGY_TEAM_ID), detail=item["message"]); return item


# PRODUCTION RUNTIME: /api/production/* (rollouts, promotions, alert rules, SLOs, tracking,
# audit ledger, maintenance windows, drift, state backups). See administrator/app/production.py.
from . import production as _production  # noqa: E402
_production.install(app, sys.modules[__name__])
# RUNTIME OPERATIONS: /api/runtime-ops/* (failed-job replay, intake controls, schedules, runbooks,
# capacity) and the agent's /api/data-planes/{id}/agent/ops/*. See administrator/app/runtime_ops.py.
from . import runtime_ops as _runtime_ops  # noqa: E402
_runtime_ops.install(app, sys.modules[__name__])
# INSIGHT HUB: /api/insight/* (execution explorer, log search and live tail, dashboards, topology,
# endpoint checks, usage/SLA reports). See administrator/app/observability_hub.py.
from . import observability_hub as _observability_hub  # noqa: E402
_observability_hub.install(app, sys.modules[__name__])
# Application Monitoring (starter tasks and execution times per application). See administrator/app/app_monitoring.py.
from . import app_monitoring as _app_monitoring  # noqa: E402
_app_monitoring.install(app, sys.modules[__name__])
# SECURITY & GOVERNANCE: /api/governance/* (scoped service accounts, credential activity and lockouts,
# secret versions and rotation, team quotas, security posture, configuration export/import).
# See administrator/app/governance.py.
from . import governance as _governance  # noqa: E402
_governance.install(app, sys.modules[__name__])
# CHANGE CONTROL: /api/change-control/* (change requests with four-eyes approval, scheduling and dry run,
# freeze calendar, change policy, release history and diffs, environment comparison, port conflicts).
# See administrator/app/change_control.py, change_requests.py and release_insight.py.
from . import change_control as _change_control  # noqa: E402
_change_control.install(app, sys.modules[__name__])
# API MANAGEMENT: /api/api-management/* (API catalog, consumers, keys and plans, access and lifecycle per API,
# usage analytics) and the agent's .../agent/deployments/{id}/api-usage. See administrator/app/api_management.py.
from . import api_management as _api_management  # noqa: E402
_api_management.install(app, sys.modules[__name__])
# DELIVERY & RUNTIME HYGIENE: /api/releases (CI/CD release API), /api/delivery/* (DORA metrics, package
# retention, runtime residue after stop/undeploy) and /api/metrics/prometheus. See administrator/app/delivery.py.
from . import delivery as _delivery  # noqa: E402
_delivery.install(app, sys.modules[__name__])
# RELIABILITY: /api/reliability/* (health scorecards, dependency map and change impact, on-call schedules and
# escalation, status pages) and the shared status links /status/<token>. See administrator/app/reliability.py.
from . import reliability as _reliability  # noqa: E402
_reliability.install(app, sys.modules[__name__])
# DIRECTORY REALMS: /api/realms/* (LDAP / Active Directory realms, group search and import as team mappings)
# and /api/auth/* (directory sign-in sessions, sign-out, who am I). See administrator/app/realms.py.
from . import realms as _realms  # noqa: E402
_realms.install(app, sys.modules[__name__])
# APPLICATION LOG LIMITS: /api/app-logging/defaults and /api/deployments/{id}/logging (log file size in MB and
# files kept per worker, applied at worker start; agents get them as runtimeLogging). See administrator/app/app_logging.py.
from . import app_logging as _app_logging  # noqa: E402
from . import listeners as _listeners  # noqa: E402
_app_logging.install(app, sys.modules[__name__])

# OPERATIONS DESK: /api/operations/* (search, automatic recovery, unusual behaviour, shift logbook and handover,
# application ownership, audit forwarding to a SIEM). See administrator/app/operations_desk.py.
from . import operations_desk as _operations_desk  # noqa: E402
_operations_desk.install(app, sys.modules[__name__])
# SANDBOX: /api/sandbox-access (Admin setting) and /api/sandbox/* (deploy to the Sandbox space without
# sign-in when the Admin allows it). See administrator/app/sandbox_access.py.
sandbox_access.install(app, sys.modules[__name__])


# LIFECYCLE ROUTE: keep this after every specific POST /api/deployments/{id}/<name> route.
app.add_api_route("/api/deployments/{deployment_id}/{action}", lifecycle, methods=["POST"])


static_candidates = [Path(env_value("MINA_ADMIN_WEB")) if env_value("MINA_ADMIN_WEB") else None, Path(getattr(sys, "_MEIPASS", "")) / "web" if getattr(sys, "_MEIPASS", None) else None, Path(__file__).parents[1] / "web"]
WEB_DIR = next((candidate for candidate in static_candidates if candidate and candidate.exists()), None)
class ConsoleFiles(StaticFiles):
    """Windows refuses to look up names such as ``a:b`` or ``x|y``; they are missing files, not server errors."""

    def lookup_path(self, path: str):
        try:
            return super().lookup_path(path)
        except (OSError, ValueError):
            return "", None


# Large inventories compress about tenfold. Package downloads and event streams
# are left alone, and clients that do not ask for gzip (agents) get plain bytes.
app.add_middleware(GZipMiddleware, minimum_size=2048, compresslevel=5)
# CI/CD pipelines may sign in with HTTP Basic: a service account's username, and its token as the password.
app.add_middleware(_governance.BasicCredentials)


if WEB_DIR:
    app.mount("/", ConsoleFiles(directory=WEB_DIR, html=True), name="administrator")
