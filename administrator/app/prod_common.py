"""Shared helpers for the Control Plane production-runtime modules.

The production modules (rollouts, promotions, alert rules, notifications, SLOs,
tracking, audit ledger, state backups) never import ``main`` directly. ``main``
calls :func:`administrator.app.production.install` with itself, which binds
the core module here. Everything else goes through :func:`core` so tests that
re-point ``main.DATA_DIR`` and the state-file constants keep working.
"""
from __future__ import annotations

import math
import re
import sqlite3
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Any
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import HTTPException, Request
from pydantic import AfterValidator

from . import access
from .time_utils import log_timestamp

_CORE: Any = None
# Set while a request runs whose operator overrode an active calendar freeze.
FREEZE_OVERRIDDEN: ContextVar[bool] = ContextVar("mina_freeze_overridden", default=False)
ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}")
TEXT_LIMIT = 2000


def bind(core_module: Any) -> None:
    global _CORE
    _CORE = core_module


def core() -> Any:
    if _CORE is None:
        raise RuntimeError("Production runtime modules are not installed")
    return _CORE


def env_flag(name: str, default: str = "") -> str:
    return core().env_value(name, default).strip()


def env_int(name: str, default: int, minimum: int = 0) -> int:
    try:
        return max(minimum, int(env_flag(name, str(default)) or default))
    except ValueError:
        return default


# --------------------------------------------------------------------------- time

def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def stamp(value: datetime | None = None) -> str:
    """Display timestamp in the Control Plane log timezone (same as audit records)."""
    return log_timestamp(value)


def parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    try:
        return parsed.astimezone(timezone.utc)
    except OverflowError:  # year 1 or 9999 with an offset that leaves the calendar
        return None


def require_time(value: Any, field: str) -> datetime:
    parsed = parse_time(value)
    if parsed is None:
        raise HTTPException(422, f"{field} must be an ISO-8601 time with a timezone")
    return parsed


def require_date(value: Any, field: str) -> datetime:
    """``require_time`` for a moment that is stored and calculated with: years 2000 to 9000 only.
    Closer to the ends of the calendar, adding a shift, a duration or a time zone overflows."""
    parsed = require_time(value, field)
    if not 2000 <= parsed.year <= 9000:
        raise HTTPException(422, f"{field} must be a year between 2000 and 9000")
    return parsed


def is_web_link(value: str) -> bool:
    """True for an http(s) address with a host; malformed addresses such as ``http://[`` are not links."""
    try:
        parts = urlsplit(value)
        return parts.scheme in {"http", "https"} and bool(parts.hostname)
    except ValueError:
        return False


def age_seconds(value: Any) -> float | None:
    parsed = parse_time(value)
    return None if parsed is None else max(0.0, (utcnow() - parsed).total_seconds())


def metric_time(value: datetime) -> str:
    """Timestamp format used by the activity-metrics store (UTC, microseconds)."""
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


# -------------------------------------------------------------------------- state

def data_path(name: str) -> Path:
    return core().DATA_DIR / "production" / name


# Work that visits every deployment (agent polls, API catalog, port checks) reads
# the same settings documents and inventories once per batch, not once per
# deployment. Values read inside a batch are shared: treat them as read-only.
_BATCH = threading.local()


@contextmanager
def batch():
    if getattr(_BATCH, "values", None) is not None:  # nested: reuse the outer batch
        yield
        return
    _BATCH.values = {}
    try:
        yield
    finally:
        _BATCH.values = None
        connection, _BATCH.metrics = getattr(_BATCH, "metrics", None), None
        if connection is not None:
            connection[1].close()


def once(key: Any, read: Any) -> Any:
    """``read()``, evaluated once per key inside a batch and every time outside one."""
    values = getattr(_BATCH, "values", None)
    if values is None:
        return read()
    if key not in values:
        values[key] = read()
    return values[key]


def load(name: str, default: Any) -> Any:
    value = once(("load", name), lambda: core().read_json(data_path(name), default))
    return value if isinstance(value, type(default)) else default


def save(name: str, value: Any) -> None:
    core().write_json(data_path(name), value)
    values = getattr(_BATCH, "values", None)
    if values is not None:
        values[("load", name)] = value


def package_index() -> dict[tuple[str, str], dict[str, Any]]:
    """Stored packages by (team id, package id)."""
    def read() -> dict[tuple[str, str], dict[str, Any]]:
        index: dict[tuple[str, str], dict[str, Any]] = {}
        for value in core().package_inventory():
            index.setdefault((value.get("teamId", core().TECHNOLOGY_TEAM_ID), str(value.get("packageId"))), value)
        return index
    return once("package-index", read)


def package_of(item: dict[str, Any]) -> dict[str, Any] | None:
    """The stored package a deployment uses."""
    return package_index().get((item.get("teamId", core().TECHNOLOGY_TEAM_ID), str(item.get("packageId"))))


def new_id() -> str:
    return str(uuid4())


def text(value: Any, limit: int = TEXT_LIMIT) -> str:
    return str(value or "").strip()[:limit]


def _visible_name(value: str) -> str:
    if not value.strip():
        raise ValueError("Enter a name that is more than spaces")
    return value.strip()


Name = Annotated[str, AfterValidator(_visible_name)]  # a request field whose value is shown in lists


def checked_id(value: Any, field: str = "id") -> str:
    candidate = str(value or "")
    if not ID_PATTERN.fullmatch(candidate):
        raise HTTPException(422, f"{field} is not a valid identifier")
    return candidate


# ----------------------------------------------------------------------- identity

def caller(request: Request) -> dict[str, Any]:
    """The identity behind ``request``. For a read, ``readTeams`` lists every team it may see
    (the console's "All my teams"); changes stay limited to the active team, ``teamId``."""
    identity = core().identity(request)
    if str(getattr(request, "method", "") or "").upper() in access.READ_METHODS:
        teams = access.caller_teams(identity)
        if teams is not None:
            return {**identity, "readTeams": sorted(teams)}
    return identity


def readable_teams(identity: dict[str, Any]) -> set[str] | None:
    """Teams whose records ``identity`` sees with this request (None: every team)."""
    if is_technology(identity):
        return None
    teams = identity.get("readTeams")
    return set(teams) if isinstance(teams, list) else {identity["teamId"]} if identity.get("teamId") else set()


def reads_team(identity: dict[str, Any], team_id: Any) -> bool:
    teams = readable_teams(identity)
    return teams is None or team_id in teams


def file_part(value: Any) -> str:
    """Text that is safe inside a download file name."""
    return "-".join("".join(letter if letter.isascii() and letter.isalnum() else " " for letter in str(value or "")).split())[:80] or "download"


def as_team(identity: dict[str, Any], team_id: Any) -> dict[str, Any]:
    """``identity`` with ``team_id`` as the active team and the roles it has there."""
    if is_technology(identity) or not team_id or team_id == identity.get("teamId"):
        return identity
    return {**identity, "teamId": team_id, "roles": access.team_roles(identity, team_id)}


def is_technology(identity: dict[str, Any]) -> bool:
    return identity.get("teamId") == core().TECHNOLOGY_TEAM_ID and bool(identity.get("controlPlaneAccess"))


def require_technology(request: Request) -> dict[str, Any]:
    return core().require_technology(request)


def require_manager(request: Request) -> dict[str, Any]:
    return core().require_application_manager(request)


def actor(identity: dict[str, Any]) -> dict[str, Any]:
    """The stored, non-secret description of who did something."""
    return {"name": text(identity.get("name") or "unknown", 200), "principalId": text(identity.get("principalId"), 200),
            "teamId": text(identity.get("teamId"), 200), "roles": [text(role, 80) for role in identity.get("roles") or []][:10]}


def service_request(identity: dict[str, Any], *, approved: bool = False) -> Any:
    """A request stand-in for background work done on behalf of ``identity``.

    The core lifecycle functions only read ``request.state.identity``, so a
    background rollout keeps the permissions of the operator who started it.
    ``approved`` marks a change whose target environment was already checked
    and approved (an executed change request)."""
    stored = {"principalId": identity.get("principalId"), "name": identity.get("name"), "teamId": identity.get("teamId"),
              "teamKind": identity.get("teamKind"), "controlPlaneAccess": bool(identity.get("controlPlaneAccess")),
              "roles": list(identity.get("roles") or [])}
    return SimpleNamespace(state=SimpleNamespace(identity=stored, approved_change=approved), headers={}, client=None, url=SimpleNamespace(path="/internal"))


def audit(action: str, target: str, detail: str = "", *, identity: dict[str, Any] | None = None,
          team_id: str | None = None, outcome: str = "success") -> None:
    identity = identity or {}
    core().audit(action, target, outcome, detail[:TEXT_LIMIT], actor=text(identity.get("name") or "administrator", 200),
                 team_id=team_id or identity.get("teamId") or core().TECHNOLOGY_TEAM_ID)


# -------------------------------------------------------------------- deployments

def deployments() -> list[dict[str, Any]]:
    return [item for item in core().read_json(core().DEPLOYMENTS_FILE, []) if item.get("state") != "UNDEPLOYED"]


def deployment(deployment_id: str) -> dict[str, Any] | None:
    return next((item for item in core().read_json(core().DEPLOYMENTS_FILE, []) if item.get("id") == deployment_id), None)


def deployment_index() -> dict[str, dict[str, Any]]:
    """Every stored deployment by id, read once per batch: read-only values for reports."""
    return once("deployment-index", lambda: {item.get("id"): item for item in core().read_json(core().DEPLOYMENTS_FILE, [])})


def plane_of(item: dict[str, Any]) -> str:
    return str(item.get("dataPlaneId") or item.get("machine") or "")


def visible_deployments(request: Request) -> list[dict[str, Any]]:
    return core().visible_assets(request, deployments())


def can_write(identity: dict[str, Any], item: dict[str, Any]) -> bool:
    if is_technology(identity):
        return True
    team_id = item.get("teamId", core().TECHNOLOGY_TEAM_ID)
    # Changes are limited to the caller's active team (see access.py).
    return team_id == identity.get("teamId") and access.can(identity, team_id, "write")


def caller_teams(request: Request) -> set[str] | None:
    """Teams the caller may use for this request (None: every team). See access.py."""
    return access.caller_teams(caller(request), str(getattr(request, "method", "GET") or "GET"))


def can(identity: dict[str, Any], team_id: str, action: str = "read") -> bool:
    return access.can(identity, team_id, action)


# ------------------------------------------------------------- activity telemetry

def _metrics_connection():
    path = core().metrics_path()
    if not path.exists():
        return None
    connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=15)
    return connection


def activity_query(sql: str, values: list[Any]) -> list[tuple]:
    """Run a read-only query against the activity-metrics store; [] when absent.

    Inside a batch one connection (and its page cache) serves every query; each
    query still sees the newest data, because no transaction stays open."""
    batched = getattr(_BATCH, "values", None) is not None
    path = str(core().metrics_path())
    kept = getattr(_BATCH, "metrics", None) if batched else None
    if kept is not None and kept[0] != path:
        kept[1].close()
        kept = _BATCH.metrics = None
    connection = kept[1] if kept else _metrics_connection()
    if connection is None:
        return []
    if batched:
        _BATCH.metrics = (path, connection)
    try:
        return connection.execute(sql, values).fetchall()
    except sqlite3.Error:
        return []
    finally:
        if not batched:
            connection.close()


def percentile(sorted_values: list[float], fraction: float) -> float | None:
    if not sorted_values:
        return None
    index = max(0, min(len(sorted_values) - 1, math.ceil(fraction * len(sorted_values)) - 1))
    return round(float(sorted_values[index]), 3)


MAX_SAMPLE_ROWS = 200_000  # retained for compatibility; statistics are no longer sampled


def rank(count: int, fraction: float) -> int:
    """1-based rank of the ``fraction`` percentile among ``count`` sorted values (as :func:`percentile`)."""
    return max(1, min(count, math.ceil(fraction * count)))


def ranked_values(source_sql: str, values: list[Any], count: int, fractions: tuple[float, ...]) -> list[float | None]:
    """Exact percentiles of the single ``value`` column of ``source_sql`` with one sort in SQLite.

    Loading the first MAX_SAMPLE_ROWS rows ordered by duration biased busy
    windows: the count, error rate and p95/p99 came from the fastest rows only."""
    if not count:
        return [None for _ in fractions]
    ranks = [rank(count, fraction) for fraction in fractions]
    marks = ",".join("?" for _ in ranks)
    rows = activity_query(f"SELECT position, value FROM (SELECT row_number() OVER (ORDER BY value) AS position, value "
                          f"FROM ({source_sql})) WHERE position IN ({marks})", [*values, *ranks])
    found = {int(position): float(value) for position, value in rows}
    return [round(found[position], 3) if position in found else None for position in ranks]


def activity_window(deployment_ids: list[str], since: datetime, until: datetime | None = None,
                    task: str | None = None) -> dict[str, Any]:
    """Activity-event count, failures and latency percentiles for a window."""
    if not deployment_ids:
        return {"count": 0, "failed": 0, "errorRatePercent": None, "p50Ms": None, "p95Ms": None, "p99Ms": None}
    marks = ",".join("?" for _ in deployment_ids)
    clause = f"deployment IN ({marks}) AND time>=?"
    values: list[Any] = [*deployment_ids, metric_time(since)]
    if until is not None:
        clause += " AND time<?"; values.append(metric_time(until))
    if task:
        clause += " AND task=?"; values.append(task)
    totals = activity_query(f"SELECT count(*), coalesce(sum(failed), 0) FROM timings WHERE {clause}", values)
    count, failed = (int(totals[0][0]), int(totals[0][1])) if totals else (0, 0)
    p50, p95, p99 = ranked_values(f"SELECT duration AS value FROM timings WHERE {clause}", values, count, (.50, .95, .99))
    return {"count": count, "failed": failed, "errorRatePercent": round(failed * 100 / count, 3) if count else None,
            "p50Ms": p50, "p95Ms": p95, "p99Ms": p99, "truncated": False}


def metrics_enabled(deployment_id: str) -> bool:
    path = core().metrics_path()
    return bool(path.exists() and core().activity_metrics.settings(path, deployment_id).get("enabled"))


def metrics_enabled_deployments() -> set[str]:
    """Deployments collecting activity metrics now, with one query (not one connection per deployment)."""
    return {str(row[0]) for row in activity_query("SELECT DISTINCT deployment FROM collection WHERE stopped IS NULL", [])}


# ------------------------------------------------------------------ secret storage

def encrypt(values: dict[str, str]) -> str:
    import json
    return core().secret_cipher().encrypt(json.dumps(values).encode()).decode()


def decrypt(token: str | None) -> dict[str, str]:
    import json
    if not token:
        return {}
    try:
        value = json.loads(core().secret_cipher().decrypt(token.encode()))
    except Exception:  # InvalidToken, ValueError: a rotated key makes stored secrets unreadable
        return {}
    return value if isinstance(value, dict) else {}


class Ticker:
    """Serialize background ticks with API-triggered ticks."""

    def __init__(self) -> None:
        self.lock = threading.Lock()


def bounded(values: list[Any], limit: int) -> list[Any]:
    return values[-limit:] if len(values) > limit else values


def window_since(seconds: int) -> datetime:
    return utcnow() - timedelta(seconds=max(1, int(seconds)))


# ------------------------------------------------------- request bodies for guards

MAX_GUARDED_BODY = 4 * 1024 * 1024


class UninspectableBody(Exception):
    """A body the route would parse but a guard cannot read; guards answer with ``status``."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def json_content_type(value: str | None) -> bool:
    """True when FastAPI parses the body as JSON: no type, application/json or application/*+json, in any case."""
    media = (value or "").split(";", 1)[0].strip().lower()
    return not media or media == "application/json" or (media.startswith("application/") and media.endswith("+json"))


async def read_json_body(request: Request, limit: int = MAX_GUARDED_BODY) -> Any:
    """The JSON body exactly as the route will see it.

    Raises UninspectableBody when the route would parse a body this check
    cannot (too large or malformed), so a guard fails closed instead of
    treating the request as having no body. Bodies the routes do not parse as
    JSON (multipart package uploads) return None."""
    if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return None
    if not json_content_type(request.headers.get("content-type")):
        return None
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        raise UninspectableBody(400, "Invalid Content-Length") from None
    if declared > limit:
        raise UninspectableBody(413, f"Request body is larger than {limit // 1048576} MB")
    raw = await request.body()  # Starlette replays the cached body to the endpoint
    if len(raw) > limit:
        raise UninspectableBody(413, f"Request body is larger than {limit // 1048576} MB")
    if not raw.strip():
        return None
    try:
        import json
        return json.loads(raw)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise UninspectableBody(400, "Request body is not valid JSON") from None
