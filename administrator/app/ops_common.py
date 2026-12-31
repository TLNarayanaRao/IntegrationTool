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
from contextlib import contextmanager
from typing import Any

from fastapi import HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder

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


# Agents poll the intake control documents of every deployment of their plane.
# Inside a read pass each state document and the package inventory are read
# once instead of once per deployment (3 documents and the package store per
# deployment before). Saves inside a pass update the cached copy.
_PASS = threading.local()


@contextmanager
def read_pass():
    if getattr(_PASS, "cache", None) is not None:  # nested: reuse the outer pass
        yield
        return
    _PASS.cache = {}
    try:
        yield
    finally:
        _PASS.cache = None


def _pass_cache() -> dict | None:
    return getattr(_PASS, "cache", None)


def load(value: str, default: Any) -> Any:
    cache = _pass_cache()
    if cache is None:
        return pc.load(name(value), default)
    key = ("load", value)
    if key not in cache:
        cache[key] = pc.load(name(value), default)
    return cache[key]


def save(value: str, data: Any) -> None:
    pc.save(name(value), data)
    cache = _pass_cache()
    if cache is not None:
        cache[("load", value)] = data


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


MAX_JOB_INPUT_CHARS = 400_000  # 256 KiB of input as base64 or JSON text, the same cap as captured inputs


def require_input_size(value: Any) -> Any:
    """Operator-supplied job inputs (edited replay, run now) get the cap of captured inputs."""
    try:
        text = json.dumps(value, ensure_ascii=False, allow_nan=False)
        text.encode("utf-8")
        size = len(text)
    except (TypeError, ValueError, RecursionError):
        raise HTTPException(422, "The job input must be JSON (valid Unicode, no NaN or Infinity)") from None
    if size > MAX_JOB_INPUT_CHARS:
        raise HTTPException(413, f"The job input is {size} characters as JSON; at most {MAX_JOB_INPUT_CHARS} are allowed")
    return value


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
    states = item.get("starterStates") or {}
    return [{**row, "state": states.get(row["taskId"], "STARTED")} for row in _package_starters(item)]


def _package_starters(item: dict[str, Any]) -> list[dict[str, Any]]:
    """The part of ``starters`` that is the same for every deployment of a package (kept inside a read pass)."""
    cache = _pass_cache()
    key = ("starters", item.get("teamId", pc.core().TECHNOLOGY_TEAM_ID), item.get("packageId"))
    if cache is not None and key in cache:
        return cache[key]
    starter_ids, by_id = _package_tasks(item)
    output = []
    for task_id in starter_ids[:200]:
        task = by_id.get(task_id, {})
        activities = [value for value in task.get("activities") or [] if isinstance(value, dict)]
        # The intake (event) activity is the first one that is not a plain Start.
        event = next((value for value in activities if value.get("type") not in DIRECT_TYPES), None)
        kind = classify(event.get("type") if event else None)
        output.append({"taskId": task_id, "name": task.get("name") or task_id, "kind": kind,
                       "eventActivityId": event.get("id") if event else None,
                       "eventType": event.get("type") if event else None})
    if cache is not None:
        cache[key] = output
    return output


def _package_tasks(item: dict[str, Any]) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """Starter Task ids and tasks by id of a deployment's package (cached per package inside a read pass)."""
    core = pc.core()
    cache = _pass_cache()
    team = item.get("teamId", core.TECHNOLOGY_TEAM_ID)
    key = ("tasks", team, item.get("packageId"))
    if cache is not None and key in cache:
        return cache[key]
    if cache is None:
        package = core.deployment_package(item) or {}
    else:
        if ("packages",) not in cache:
            cache[("packages",)] = core.package_inventory()
        package = next((value for value in cache[("packages",)] if value.get("packageId") == item.get("packageId")
                        and value.get("teamId", core.TECHNOLOGY_TEAM_ID) == team), None) or {}
    starter_ids = list(package.get("starterTaskIds") or [])
    try:
        inventory = core.package_task_inventory(package) if package else []
    except HTTPException:
        inventory = []
    by_id = {str(task.get("id")): task for task in inventory if isinstance(task, dict)}
    for task in inventory:
        if isinstance(task, dict) and (task.get("starter") or task.get("kind") == "starter") and task.get("id") not in starter_ids:
            starter_ids.append(str(task.get("id")))
    if cache is not None:
        cache[key] = (starter_ids, by_id)
    return starter_ids, by_id


def starter(item: dict[str, Any], task_id: str) -> dict[str, Any]:
    value = next((value for value in starters(item) if value["taskId"] == task_id), None)
    if value is None:
        raise HTTPException(404, "Starter Task not found in this deployment package")
    return value


def is_python_runtime(item: dict[str, Any]) -> bool:
    return (item.get("pythonSource") or {}).get("entrypoint") == "application/main.py"


# -------------------------------------------------------------------- sealing

def seal(value: Any) -> str:
    return pc.core().secret_cipher().encrypt(json.dumps(value).encode("ascii")).decode("ascii")


def unseal(token: str | None, default: Any = None) -> Any:
    if not token:
        return default
    try:
        return json.loads(pc.core().secret_cipher().decrypt(token.encode("ascii")))
    except Exception:  # rotated key or damaged value
        return default


def json_answer(value: Any) -> Response:
    """An API answer that may hold a job input: half of an emoji travels as its JSON escape instead of failing the answer."""
    return Response(json.dumps(jsonable_encoder(value)), media_type="application/json")


# --------------------------------------------------------------------- status

INTERNAL_STATUS = {"receivedMonotonic", "links"}
STATUS_GAP_SECONDS = 60  # after a longer silence nobody knows what happened in between
STATUS_FRESH_SECONDS = 180  # an older status says nothing about now
LOST_FILE = "lost-connections.json"  # so that a restart of the Control Plane does not start the time again
LOST_SAVE_SECONDS = 120.0
LOST_RESTORE_SECONDS = 600
_LOST_LOCK = threading.Lock()  # taken before _STATUS_LOCK and never while it is held
_LOST: dict[str, Any] = {"before": None, "savedAt": None, "saved": {}}


def _lost_before(deployment_id: str) -> dict[str, Any]:
    """Connections that were lost shortly before this process started: task id -> since."""
    with _LOST_LOCK:
        if _LOST["before"] is None:
            stored = load(LOST_FILE, {})
            age = pc.age_seconds(stored.get("seenAt"))
            known = stored.get("deployments")
            _LOST["before"] = dict(known) if isinstance(known, dict) and age is not None and age <= LOST_RESTORE_SECONDS else {}
            _LOST["saved"] = known if isinstance(known, dict) else {}
        value = _LOST["before"].pop(deployment_id, None)
        return value if isinstance(value, dict) else {}


def _lost_due() -> bool:
    return _LOST["savedAt"] is None or time.monotonic() - _LOST["savedAt"] >= LOST_SAVE_SECONDS


def _save_lost() -> None:
    """Written when a connection is lost or comes back, and every two minutes while one is lost."""
    with _LOST_LOCK:
        with _STATUS_LOCK:
            current = {key: {task: link["since"] for task, link in value["links"].items()} for key, value in _STATUS.items() if value.get("links")}
        # Deployments that did not report since the start keep what was known about them.
        current = {**(_LOST["before"] or {}), **current}
        if current == _LOST["saved"] and not (current and _lost_due()):
            return
        try:
            save(LOST_FILE, {"seenAt": pc.stamp(), "deployments": current})
        except OSError:
            return  # only a comfort: the status itself does not depend on the file
        _LOST.update(saved=current, savedAt=time.monotonic())


def record_status(deployment_id: str, plane_id: str, instances: list[dict[str, Any]]) -> None:
    down: dict[str, int] = {}
    for instance in instances:
        for task_id, row in (instance.get("starters") or {}).items():
            if row.get("waitingFor") == "reconnecting":
                down[task_id] = down.get(task_id, 0) + 1
    current = time.monotonic()
    with _STATUS_LOCK:
        first = deployment_id not in _STATUS
    restored = {}
    for task_id, since in (_lost_before(deployment_id) if first else {}).items():
        age = pc.age_seconds(since)
        if age is not None and age >= 0:
            restored[task_id] = {"since": since, "monotonic": current - age, "atLeast": False}
    with _STATUS_LOCK:
        previous = _STATUS.get(deployment_id)
        known = previous is not None and current - previous["receivedMonotonic"] <= STATUS_GAP_SECONDS
        before = previous.get("links") or {} if known else restored
        links = {task_id: {**(before.get(task_id) or {"since": pc.stamp(), "monotonic": current, "atLeast": not known}), "instances": count}
                 for task_id, count in down.items()}
        _STATUS[deployment_id] = {"deploymentId": deployment_id, "dataPlaneId": plane_id, "receivedAt": pc.stamp(),
                                  "receivedMonotonic": current, "instances": instances, "links": links}
    if set(links) != set((previous or {}).get("links") or restored) or (links and _lost_due()):
        _save_lost()


def status_known(item: dict[str, Any]) -> bool:
    """Whether the engines of a deployment reported recently."""
    with _STATUS_LOCK:
        value = _STATUS.get(str(item.get("id")))
        return value is not None and time.monotonic() - value["receivedMonotonic"] <= STATUS_FRESH_SECONDS


def reconnecting(item: dict[str, Any]) -> list[dict[str, Any]]:
    """Starter Tasks of a running deployment that have no connection to their server, the longest first.

    ``atLeast``: the connection was already lost when this Control Plane first heard of it."""
    if item.get("state") != "RUNNING":
        return []
    current = time.monotonic()
    with _STATUS_LOCK:
        value = _STATUS.get(str(item.get("id")))
        if not value or not value.get("links") or current - value["receivedMonotonic"] > STATUS_FRESH_SECONDS:
            return []
        rows = [{"taskId": task_id, "since": link["since"], "seconds": int(current - link["monotonic"]), "atLeast": link["atLeast"],
                 "instances": link["instances"]} for task_id, link in value["links"].items()]
    return sorted(rows, key=lambda row: (-row["seconds"], row["taskId"]))


def with_reconnecting(item: dict[str, Any]) -> dict[str, Any]:
    """The fields the application list and detail show for lost connections ({} when there are none)."""
    rows = reconnecting(item)
    return {"reconnecting": rows} if rows else {}


def status_of(deployment_id: str) -> dict[str, Any] | None:
    with _STATUS_LOCK:
        value = _STATUS.get(deployment_id)
        return None if value is None else {key: item for key, item in value.items() if key not in INTERNAL_STATUS} | {
            "ageSeconds": round(time.monotonic() - value["receivedMonotonic"], 1)}


def clear_status() -> None:
    with _STATUS_LOCK:
        _STATUS.clear()
        _AGENT_SEEN.clear()
        _AGENT_MODE.clear()
    with _LOST_LOCK:
        _LOST.update(before=None, savedAt=None, saved={})


_AGENT_MODE: dict[str, str] = {}
# local: Python agent with host workers (full support); kubernetes: Python agent
# on Kubernetes; standalone: scripts/linux/remote-data-plane-agent.py before it
# could do the same (it reports local now). Only local agents (and the Control Plane's own localhost plane) apply intake
# controls and run commands.
AGENT_MODES = {"local", "kubernetes", "standalone"}


def agent_seen(plane_id: str, mode: str | None = None) -> None:
    with _STATUS_LOCK:
        _AGENT_SEEN[plane_id] = time.monotonic()
        if mode in AGENT_MODES:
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
