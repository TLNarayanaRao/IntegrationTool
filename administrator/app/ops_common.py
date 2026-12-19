"""Shared helpers for the Control Plane runtime-operations modules.

Runtime operations (failed-job replay, intake controls, schedule control,
runbooks, capacity) keep their state below ``<data>/production/runtime-ops``
so Control Plane state backups include it. They reach the core module only
through :mod:`prod_common` (bound by ``production.install``), like the other
production modules.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any

from fastapi import HTTPException, Request

from . import prod_common as pc

STATE_PREFIX = "runtime-ops"
TIMER_TYPES = {"timer"}
HTTP_TYPES = {"http_listener", "rest", "soap"}
DIRECT_TYPES = {"start", "", None}
ROLES_MANAGER = "Application Manager"

# Live intake status reported by engines through their agent (or read from the
# local runtime). Volatile by design: agents resend it every poll.
_STATUS_LOCK = threading.Lock()
_STATUS: dict[str, dict[str, Any]] = {}
_AGENT_SEEN: dict[str, float] = {}


def name(value: str) -> str:
    return f"{STATE_PREFIX}/{value}"


def load(value: str, default: Any) -> Any:
    return pc.load(name(value), default)


def save(value: str, data: Any) -> None:
    pc.save(name(value), data)


def lock():
    return pc.core().STATE_LOCK


# ------------------------------------------------------------------ identity

def can_manage(identity: dict[str, Any]) -> bool:
    return pc.is_technology(identity) or ROLES_MANAGER in (identity.get("roles") or [])


def visible_deployment(request: Request, deployment_id: str) -> dict[str, Any]:
    item = pc.deployment(deployment_id)
    if item is None or item.get("state") == "UNDEPLOYED":
        raise HTTPException(404, "Deployment not found")
    pc.core().require_asset(request, item)
    return item


def writable_deployment(request: Request, deployment_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    item = visible_deployment(request, deployment_id)
    pc.core().require_application_write(request, item)
    return item, pc.caller(request)


def visible_ids(request: Request) -> set[str]:
    return {item["id"] for item in pc.visible_deployments(request)}


def require_reason(reason: str | None, minimum: int = 3) -> str:
    text = pc.text(reason, 500)
    if len(text) < minimum:
        raise HTTPException(422, "Give a reason (at least 3 characters); it is written to the audit trail")
    return text


# ------------------------------------------------------------------ starters

def classify(activity_type: str | None) -> str:
    if activity_type in TIMER_TYPES:
        return "timer"
    if activity_type in HTTP_TYPES:
        return "http"
    if activity_type in DIRECT_TYPES:
        return "direct"
    return "message"


def starters(item: dict[str, Any]) -> list[dict[str, Any]]:
    """Starter Tasks of a deployment's package with their intake kind.

    ``eventActivityId`` is the first activity (in package order) that is not a
    plain Start; its type decides the kind (timer, http, message
    consumer/listener, direct). The engine's own status report, when present,
    names the exact event type."""
    core = pc.core()
    package = core.deployment_package(item) or {}
    starter_ids = list(package.get("starterTaskIds") or [])
    try:
        inventory = core.package_task_inventory(package) if package else []
    except HTTPException:
        inventory = []
    by_id = {str(task.get("id")): task for task in inventory if isinstance(task, dict)}
    for task in inventory:
        if isinstance(task, dict) and (task.get("starter") or task.get("kind") == "starter") and task.get("id") not in starter_ids:
            starter_ids.append(str(task.get("id")))
    states = item.get("starterStates") or {}
    output = []
    for task_id in starter_ids[:200]:
        task = by_id.get(task_id, {})
        activities = [value for value in task.get("activities") or [] if isinstance(value, dict)]
        # The intake (event) activity is the first one that is not a plain Start.
        event = next((value for value in activities if value.get("type") not in DIRECT_TYPES), None)
        kind = classify(event.get("type") if event else None)
        output.append({"taskId": task_id, "name": task.get("name") or task_id, "kind": kind,
                       "eventActivityId": event.get("id") if event else None,
                       "eventType": event.get("type") if event else None,
                       "state": states.get(task_id, "STARTED")})
    return output


def starter(item: dict[str, Any], task_id: str) -> dict[str, Any]:
    value = next((value for value in starters(item) if value["taskId"] == task_id), None)
    if value is None:
        raise HTTPException(404, "Starter Task not found in this deployment package")
    return value


def is_python_runtime(item: dict[str, Any]) -> bool:
    return (item.get("pythonSource") or {}).get("entrypoint") == "application/main.py"


# -------------------------------------------------------------------- sealing

def seal(value: Any) -> str:
    return pc.core().secret_cipher().encrypt(json.dumps(value, ensure_ascii=False).encode("utf-8")).decode("ascii")


def unseal(token: str | None, default: Any = None) -> Any:
    if not token:
        return default
    try:
        return json.loads(pc.core().secret_cipher().decrypt(token.encode("ascii")))
    except Exception:  # rotated key or damaged value
        return default


# --------------------------------------------------------------------- status

def record_status(deployment_id: str, plane_id: str, instances: list[dict[str, Any]]) -> None:
    with _STATUS_LOCK:
        _STATUS[deployment_id] = {"deploymentId": deployment_id, "dataPlaneId": plane_id, "receivedAt": pc.stamp(),
                                  "receivedMonotonic": time.monotonic(), "instances": instances}


def status_of(deployment_id: str) -> dict[str, Any] | None:
    with _STATUS_LOCK:
        value = _STATUS.get(deployment_id)
        return None if value is None else {key: item for key, item in value.items() if key != "receivedMonotonic"} | {
            "ageSeconds": round(time.monotonic() - value["receivedMonotonic"], 1)}


def clear_status() -> None:
    with _STATUS_LOCK:
        _STATUS.clear()
        _AGENT_SEEN.clear()
        _AGENT_MODE.clear()


_AGENT_MODE: dict[str, str] = {}


def agent_seen(plane_id: str, mode: str | None = None) -> None:
    with _STATUS_LOCK:
        _AGENT_SEEN[plane_id] = time.monotonic()
        if mode in {"local", "kubernetes"}:
            _AGENT_MODE[plane_id] = mode


def agent_age(plane_id: str) -> float | None:
    if plane_id == "localhost":
        return 0.0  # the Control Plane runs localhost commands itself
    with _STATUS_LOCK:
        seen = _AGENT_SEEN.get(plane_id)
    return None if seen is None else round(time.monotonic() - seen, 1)


def agent_mode(plane_id: str) -> str | None:
    if plane_id == "localhost":
        return "control-plane"
    with _STATUS_LOCK:
        return _AGENT_MODE.get(plane_id)


def hot_controls_supported(item: dict[str, Any]) -> bool:
    """Intake controls, status and failed-job capture need a host-based Python runtime."""
    return is_python_runtime(item) and agent_mode(pc.plane_of(item)) in {"local", "control-plane", None}


def merged_starter_status(deployment_id: str) -> dict[str, dict[str, Any]]:
    """Per Starter Task status summed over instances (in flight, counters, worst breaker)."""
    status = status_of(deployment_id)
    output: dict[str, dict[str, Any]] = {}
    rank = {"CLOSED": 0, "HALF_OPEN": 1, "OPEN": 2}
    for instance in (status or {}).get("instances") or []:
        for task_id, value in (instance.get("starters") or {}).items():
            merged = output.setdefault(task_id, {"type": value.get("type"), "inFlight": 0, "admitted": 0, "rejected": 0,
                                                 "completed": 0, "failed": 0, "breaker": "CLOSED", "paused": False,
                                                 "waitingFor": None, "nextRunAt": None, "lastJobAt": None, "instances": 0})
            merged["instances"] += 1
            for key in ("inFlight", "admitted", "rejected", "completed", "failed"):
                merged[key] += int(value.get(key) or 0)
            if rank.get(value.get("breaker"), 0) > rank.get(merged["breaker"], 0):
                merged["breaker"] = value.get("breaker")
            merged["paused"] = merged["paused"] or bool(value.get("paused"))
            merged["waitingFor"] = merged["waitingFor"] or value.get("waitingFor")
            for key in ("nextRunAt", "lastJobAt"):
                if value.get(key) and (merged[key] is None or (key == "nextRunAt") == (value[key] < merged[key])):
                    merged[key] = value[key]
    return output
