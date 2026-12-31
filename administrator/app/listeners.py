"""The network ports that the Starter Tasks of a deployed application listen on.

Read from the tasks and connections in the package (as text; no application code runs) and the environment
profile. Used to say before a start what would otherwise only show as a failed worker: a port that another
application uses, several workers that need the same port, and two Starter Tasks that answer the same endpoint.
"""
from __future__ import annotations

import ast
import re
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request

from . import insight_topology
from . import prod_common as pc

HTTP_TYPES = {"http_listener", "rest", "soap"}
INBOUND = {None, "", "listen", "receiver", "service"}
LIVE = {"RUNNING", "STARTING", "DEGRADED"}
EVERY_ADDRESS = {"", "0.0.0.0", "::", "[::]", "*"}
MAX_TASK_BYTES = 4 * 1024 * 1024
_CACHE: "OrderedDict[tuple, dict[str, dict[str, Any]]]" = OrderedDict()
_CACHE_LOCK = threading.Lock()


def _python_task(source: str) -> dict[str, Any] | None:
    """One exported ``application/tasks/*.py`` module as {id, name, kind, activities}."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    task, activities = None, []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = insight_topology._call_name(node)
            if name == "Activity":
                activities.append(insight_topology._keywords(node))
            elif name == "TaskDefinition" and task is None:
                task = insight_topology._keywords(node)
    return {**task, "activities": activities} if task and isinstance(task.get("id"), str) else None


def _event_ids(root: Path) -> dict[str, str]:
    """``EVENT_IDS`` of an exported project: Starter Task -> the activity that starts it."""
    try:
        tree = ast.parse((root / "application" / "project.py").read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError, ValueError, RecursionError, MemoryError):
        return {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "EVENT_IDS" for target in node.targets):
            value = insight_topology._literal(node.value)
            return value if isinstance(value, dict) else {}
    return {}


def _starter_events(package: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Starter Task id -> {name, type, config} of the activity that starts it (cached per package version)."""
    try:
        root = pc.core().stored_package_path(package)
        signature = (root / "manifest.json").stat().st_mtime_ns
    except (OSError, HTTPException):
        return {}
    key = (str(root), signature)
    with _CACHE_LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    starters, folder, tasks = set(package.get("starterTaskIds") or []), root / "application" / "tasks", []
    if folder.is_dir():
        for path in sorted([*folder.glob("*.json"), *folder.glob("*.py")])[:1000]:
            try:
                if path.stat().st_size > MAX_TASK_BYTES:
                    continue
                task = insight_topology._read_json(path) if path.suffix == ".json" else _python_task(path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            if isinstance(task, dict) and (task.get("id") in starters or task.get("kind") == "starter"):
                tasks.append(task)
    events = _event_ids(root) if tasks else {}
    output = {}
    for task in tasks:
        activities = [value for value in task.get("activities") or [] if isinstance(value, dict)]
        event = next((value for value in activities if value.get("id") == events.get(task["id"])), None) \
            or next((value for value in activities if value.get("type") != "start"), None)
        if event:
            output[str(task["id"])] = {"name": str(task.get("name") or task["id"]), "type": str(event.get("type") or ""),
                                       "config": event.get("config") if isinstance(event.get("config"), dict) else {}}
    with _CACHE_LOCK:
        _CACHE[key] = output
        while len(_CACHE) > 500:
            _CACHE.popitem(last=False)
    return output


def of(item: dict[str, Any], environment: str | None = None, package: dict[str, Any] | None = None,
       states: dict[str, str] | None = None) -> list[dict[str, Any]] | None:
    """Listeners of the Starter Tasks that are not stopped, or None when the package does not tell.

    ``port`` is None when its value is only known on the machine that runs the application."""
    package = package if package is not None else pc.package_of(item)
    events = _starter_events(package) if package else {}
    if not events:
        return None
    model = insight_topology.package_model(package)
    properties = insight_topology._profile(model, environment or item.get("environment"))
    connections = {value["id"]: value for value in model["resources"]}
    states = states if states is not None else item.get("starterStates") or {}

    def text(value: Any) -> tuple[str, bool]:
        resolved, missing = insight_topology._resolve(value, properties)
        return str(resolved or "").strip(), missing

    output = []
    for task_id, event in events.items():
        operation = event["config"].get("operation")
        http = event["type"] in HTTP_TYPES and operation in INBOUND
        if states.get(task_id) == "STOPPED" or not (http or event["type"] == "basic" and operation == "mllp_receive"):
            continue
        connection = connections.get(text(event["config"].get("resourceId"))[0])
        config = {**(connection or {}).get("config", {}), **event["config"]}
        port, unknown = text(config.get("port"))
        if not port and not unknown and http:
            port = "8080"
        path = "/" + "/".join(part for part in (text(config.get("basePath"))[0].strip("/"), text(config.get("path"))[0].strip("/")) if part)
        methods = config.get("methods") or config.get("method") or "POST"
        methods = methods if isinstance(methods, list) else text(methods)[0].split(",")
        reference = insight_topology._REFERENCE.fullmatch(str(config.get("port") or "").strip())
        output.append({
            "taskId": task_id, "task": event["name"], "protocol": "http" if http else "mllp", "host": text(config.get("host"))[0].lower(),
            "port": int(port) if port.isdecimal() and 0 < int(port) < 65536 and not unknown else None,
            "path": path if http else None, "methods": sorted({str(value).strip().upper() for value in methods if str(value).strip()}) if http else [],
            "key": (reference[1] or reference[2]).strip().removeprefix("properties.") if reference else (connection or {}).get("name") or event["name"]})
    return output


def overlap(left: str, right: str) -> bool:
    return left == right or left in EVERY_ADDRESS or right in EVERY_ADDRESS


def shares_machine(plane_id: str) -> bool:
    """Whether the workers of one application on this data plane run on one machine (not in Kubernetes)."""
    from . import ops_common, release_insight  # noqa: PLC0415
    return release_insight.plane_types().get(plane_id) != "kubernetes" and ops_common.agent_mode(plane_id) != "kubernetes"


def duplicate_endpoints(found: list[dict[str, Any]] | None) -> list[str]:
    """Two Starter Tasks that answer the same method and path: the application cannot start."""
    seen: dict[tuple, dict[str, Any]] = {}
    output = []
    for listener in found or []:
        if listener["protocol"] != "http" or listener["port"] is None:
            continue
        shape = re.sub(r"\{[^{}]+\}", "{}", listener["path"]).rstrip("/")
        for method in listener["methods"]:
            other = seen.setdefault((listener["port"], method, shape), listener)
            if other is not listener:
                output.append(f"{other['task']} and {listener['task']} both answer {method} {listener['path']} on port {listener['port']}. "
                              "Change the path or the method of one of them, or stop one.")
                break
    return output


def instances_problem(found: list[dict[str, Any]] | None, plane_id: str, instances: int) -> str | None:
    """Every worker opens the same port, so only one worker per machine can listen."""
    if instances < 2 or not found or not shares_machine(plane_id):
        return None
    listener = found[0]
    port = f"port {listener['port']}" if listener["port"] else "one port"
    return (f"{listener['task']} listens on {port}, and all instances run on one machine: only one of them can use the port. "
            "Set the number of instances to 1, or deploy to a Kubernetes data plane.")


def port_clash(item: dict[str, Any], found: list[dict[str, Any]] | None, request: Request) -> str | None:
    """A running application on the same machine that already listens on a port of ``found``."""
    wanted = [listener for listener in found or [] if listener["port"]]
    plane = pc.plane_of(item)
    if not wanted or not shares_machine(plane):
        return None
    visible = None
    with pc.batch():
        for other in pc.deployments():
            if other.get("id") == item.get("id") or other.get("state") not in LIVE or pc.plane_of(other) != plane:
                continue
            for used in of(other) or []:
                match = next((listener for listener in wanted if listener["port"] == used["port"] and overlap(listener["host"], used["host"])), None)
                if match is None:
                    continue
                if visible is None:
                    visible = {value["id"] for value in pc.visible_deployments(request)}
                name = f"{other.get('application')} ({other.get('environment')})" if other["id"] in visible else "an application of another team"
                return (f"{match['task']} needs port {match['port']}, which {name} uses on this machine. "
                        "Stop that application or give one of them a different port.")
    return None


def require_free_ports(item: dict[str, Any], request: Request, states: dict[str, str] | None = None, only: str | None = None) -> None:
    """Refuse a start that cannot work, before the running workers are touched."""
    found = of(item, states=states)
    problem = instances_problem(found, pc.plane_of(item), int(item.get("desiredInstances") or 1)) \
        or next(iter(duplicate_endpoints(found)), None) \
        or port_clash(item, [value for value in found or [] if only in (None, value["taskId"])], request)
    if problem:
        raise HTTPException(409, problem)
