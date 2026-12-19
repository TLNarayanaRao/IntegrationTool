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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from fastapi import HTTPException, Request

from .time_utils import log_timestamp

_CORE: Any = None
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
    return parsed.astimezone(timezone.utc)


def require_time(value: Any, field: str) -> datetime:
    parsed = parse_time(value)
    if parsed is None:
        raise HTTPException(422, f"{field} must be an ISO-8601 time with a timezone")
    return parsed


def age_seconds(value: Any) -> float | None:
    parsed = parse_time(value)
    return None if parsed is None else max(0.0, (utcnow() - parsed).total_seconds())


def metric_time(value: datetime) -> str:
    """Timestamp format used by the activity-metrics store (UTC, microseconds)."""
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


# -------------------------------------------------------------------------- state

def data_path(name: str) -> Path:
    return core().DATA_DIR / "production" / name


def load(name: str, default: Any) -> Any:
    value = core().read_json(data_path(name), default)
    return value if isinstance(value, type(default)) else default


def save(name: str, value: Any) -> None:
    core().write_json(data_path(name), value)


def new_id() -> str:
    return str(uuid4())


def text(value: Any, limit: int = TEXT_LIMIT) -> str:
    return str(value or "").strip()[:limit]


def checked_id(value: Any, field: str = "id") -> str:
    candidate = str(value or "")
    if not ID_PATTERN.fullmatch(candidate):
        raise HTTPException(422, f"{field} is not a valid identifier")
    return candidate


# ----------------------------------------------------------------------- identity

def caller(request: Request) -> dict[str, Any]:
    return core().identity(request)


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


def service_request(identity: dict[str, Any]) -> Any:
    """A request stand-in for background work done on behalf of ``identity``.

    The core lifecycle functions only read ``request.state.identity``, so a
    background rollout keeps the permissions of the operator who started it."""
    stored = {"principalId": identity.get("principalId"), "name": identity.get("name"), "teamId": identity.get("teamId"),
              "teamKind": identity.get("teamKind"), "controlPlaneAccess": bool(identity.get("controlPlaneAccess")),
              "roles": list(identity.get("roles") or [])}
    return SimpleNamespace(state=SimpleNamespace(identity=stored), headers={}, client=None, url=SimpleNamespace(path="/internal"))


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


def plane_of(item: dict[str, Any]) -> str:
    return str(item.get("dataPlaneId") or item.get("machine") or "")


def visible_deployments(request: Request) -> list[dict[str, Any]]:
    return core().visible_assets(request, deployments())


def can_write(identity: dict[str, Any], item: dict[str, Any]) -> bool:
    if is_technology(identity):
        return True
    return item.get("teamId", core().TECHNOLOGY_TEAM_ID) == identity.get("teamId") and "Application Manager" in (identity.get("roles") or [])


# ------------------------------------------------------------- activity telemetry

def _metrics_connection():
    path = core().metrics_path()
    if not path.exists():
        return None
    connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=15)
    return connection


def activity_query(sql: str, values: list[Any]) -> list[tuple]:
    """Run a read-only query against the activity-metrics store; [] when absent."""
    connection = _metrics_connection()
    if connection is None:
        return []
    try:
        return connection.execute(sql, values).fetchall()
    except sqlite3.Error:
        return []
    finally:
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
