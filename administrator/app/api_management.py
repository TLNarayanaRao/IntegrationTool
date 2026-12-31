"""API management for the HTTP, REST and SOAP services that MINA deployments expose.

``install(app, core)`` is the only hook into ``main`` (like governance.py). It
registers ``/api/api-management/*`` and the agent upload route, and adds:

* **API catalog** - every listener route (method, path) of every active
  deployment, read from the stored package (JSON task descriptors or the typed
  Python tasks of an engine export), with environment, data plane, base URL,
  listener authentication, owner team, state, settings and lifecycle. Team
  scoped like deployments. An OpenAPI 3 outline per API or deployment can be
  downloaded; the full contract stays at ``<base URL>/_mina/openapi.json`` on
  the listener itself.
* **Consumers, keys and plans** - consumer applications per team; API keys
  (``mina-api_...``) shown once and stored as SHA-256 hashes, each with a plan
  (calls per minute, calls per UTC day), allowed environments and APIs and an
  expiry; revoke, suspend and delete.
* **Access and lifecycle per API** - ``open`` (default) or ``key`` access,
  usage analytics, and deprecation / retirement with a sunset date, served by
  the listener as ``Deprecation``/``Sunset``/``Link`` headers and ``410``.
* **Policy distribution** - the effective policy of a deployment (only when
  something applies to it) goes to localhost workers as a file
  (``WORKER_ENV_HOOKS``) and to data-plane agents in the deployment record
  (``AGENT_RECORD_HOOKS``, field ``apiPolicy``). Workers enforce it in
  backend/app/api_consumer_policy.py. Without API settings or keys no policy
  exists and listeners behave exactly as before.
* **Usage analytics** - calls, errors, refusals and latency per API and
  consumer, reported by workers as small files (collected here for localhost,
  uploaded by agents), kept as hourly rows in SQLite for 35 days, with CSV.

State lives in ``<data>/production/api-management.json`` (state backups) and
``<data>/production/api-usage.sqlite3``.
"""
from __future__ import annotations

import ast
import asyncio
import csv
import hashlib
import io
import json
import logging
import math
import re
import secrets as token_source
import sqlite3
import threading
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from . import api_policy_wire
from . import insight_topology as topology
from . import prod_common as pc

LOG = logging.getLogger(__name__)

STORE_FILE = "api-management.json"
USAGE_DB = "api-usage.sqlite3"
KEY_PREFIX = "mina-api_"
POLICY_FORMAT = "mina-api-policy"
LISTENER_TYPES = {"http_listener", "rest", "soap"}
STATES = ("active", "deprecated", "retired")
MAX_CONSUMERS = 2000
MAX_KEYS = 10000
MAX_PLANS = 500
MAX_UPLOAD_DOCUMENTS = 50
MAX_USAGE_ROWS = 10000
USAGE_RETENTION_DAYS = 35
TICK_SECONDS = 15
SETTINGS = {"loops": True}
ROUTE_TEXT = re.compile(r"^[A-Z]{3,7} /[^\s]{0,500}$")
ID_TEXT = re.compile(r"^[A-Za-z0-9_.:()-]{0,160}$")
LINK = re.compile(r"^https?://[^\s<>\"]{1,1000}$")

_ROUTE_CACHE: "OrderedDict[tuple, list[dict]]" = OrderedDict()
_CACHE_LOCK = threading.Lock()
_USAGE_LOCK = threading.Lock()
_TICK_LOCK = threading.Lock()


# =============================================================== helpers

def core() -> Any:
    return pc.core()


def tech_id() -> str:
    return core().TECHNOLOGY_TEAM_ID


def no_store(value: Any) -> JSONResponse:
    return JSONResponse(value, headers={"Cache-Control": "no-store"})


def store() -> dict[str, Any]:
    value = pc.load(STORE_FILE, {})
    return {"apis": value.get("apis") if isinstance(value.get("apis"), dict) else {},
            "plans": [item for item in value.get("plans") or [] if isinstance(item, dict)],
            "consumers": [item for item in value.get("consumers") or [] if isinstance(item, dict)],
            "keys": [item for item in value.get("keys") or [] if isinstance(item, dict)]}


def save_store(value: dict[str, Any]) -> None:
    pc.save(STORE_FILE, value)


def caller_name(identity: dict[str, Any]) -> str:
    return pc.text(identity.get("name") or "administrator", 200)


def team_of(item: dict[str, Any]) -> str:
    return str(item.get("teamId") or tech_id())


def require_team_manager(request: Request, team_id: str) -> dict[str, Any]:
    """Application Managers of the owning team, or the Technology Team."""
    identity = pc.require_manager(request)
    if not pc.is_technology(identity) and identity.get("teamId") != team_id:
        raise HTTPException(404, "Not found")
    return identity


def visible_team(request: Request, team_id: str) -> None:
    identity = pc.caller(request)
    if not pc.is_technology(identity) and identity.get("teamId") != team_id:
        raise HTTPException(404, "Not found")


def checked_team(request: Request, requested: str | None) -> str:
    identity = pc.caller(request)
    team_id = requested or identity.get("teamId") or tech_id()
    if not pc.is_technology(identity) and team_id != identity.get("teamId"):
        raise HTTPException(403, "A delivery team can only manage its own consumers and plans")
    if not any(team.get("id") == team_id and team.get("status") == "ACTIVE" for team in core().read_json(core().TEAMS_FILE, [])) \
            and team_id != tech_id():
        raise HTTPException(404, "Team not found")
    return team_id


def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


# =============================================================== catalog

def route_key(method: str, path: str) -> str:
    method = str(method or "").upper()
    path = "/" + str(path or "").strip("/")
    return ("GET" if method == "HEAD" else method) + " " + path


def listener_path(base_path: Any, path: Any) -> str:
    return "/" + "/".join((str(base_path or "").strip("/"), str(path or "/").strip("/"))).strip("/")


def methods_of(config: dict[str, Any]) -> list[str]:
    value = config.get("methods")
    if value is None:
        value = config.get("method") or "POST"
    items = value if isinstance(value, list) else str(value).split(",")
    return [method for method in dict.fromkeys(str(item).strip().upper() for item in items if str(item).strip())
            if method in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE"}]


def is_listener(kind: str, config: dict[str, Any]) -> bool:
    operation = config.get("operation")
    return kind == "http_listener" or (kind == "rest" and operation == "receiver") or (kind == "soap" and operation == "service")


def _literal(node: ast.AST) -> Any:
    try:
        return ast.literal_eval(node)
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        return None


def python_task_listeners(source: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """(task fields, listener activities) from a typed task module of an engine export."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return {}, []
    task: dict[str, Any] = {}
    listeners = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else ""
        values = {keyword.arg: keyword.value for keyword in node.keywords if keyword.arg}
        if name == "TaskDefinition":
            task = {key: _literal(values[key]) for key in ("id", "name", "kind") if key in values}
        elif name == "Activity":
            kind = _literal(values["type"]) if "type" in values else None
            if kind in LISTENER_TYPES and "config" in values:
                config = _literal(values["config"])
                if isinstance(config, dict) and is_listener(kind, config):
                    listeners.append({"id": _literal(values.get("id")) if "id" in values else None, "type": kind,
                                      "name": _literal(values.get("name")) if "name" in values else None, "config": config})
    return task, listeners


def package_listeners(package: dict[str, Any]) -> list[dict[str, Any]]:
    """Listener activities of a stored package (cached per package manifest)."""
    try:
        root = core().stored_package_path(package)
    except Exception:
        return []
    try:
        signature = (root / "manifest.json").stat().st_mtime_ns
    except OSError:
        signature = None
    key = (str(root), signature)
    with _CACHE_LOCK:
        if key in _ROUTE_CACHE:
            _ROUTE_CACHE.move_to_end(key)
            return _ROUTE_CACHE[key]
    starters = set(package.get("starterTaskIds") or [])
    found: list[dict[str, Any]] = []
    tasks = root / "application" / "tasks"
    for path in sorted(tasks.glob("*.json"))[:500] if tasks.is_dir() else []:
        try:
            if path.stat().st_size > 4 * 1024 * 1024:
                continue
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(value, dict):
            continue
        task_id = str(value.get("id") or path.stem)
        for activity in value.get("activities") or []:
            if not isinstance(activity, dict) or not isinstance(activity.get("config"), dict):
                continue
            if activity.get("type") in LISTENER_TYPES and is_listener(activity["type"], activity["config"]):
                found.append({"taskId": task_id, "taskName": str(value.get("name") or task_id),
                              "starter": task_id in starters or value.get("kind") == "starter",
                              "activityId": activity.get("id"), "type": activity["type"], "config": activity["config"]})
    for path in sorted(tasks.glob("*.py"))[:500] if tasks.is_dir() else []:
        try:
            if path.stat().st_size > 4 * 1024 * 1024:
                continue
            task, listeners = python_task_listeners(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        task_id = str(task.get("id") or path.stem)
        for activity in listeners:
            found.append({"taskId": task_id, "taskName": str(task.get("name") or task_id),
                          "starter": task_id in starters or task.get("kind") == "starter",
                          "activityId": activity.get("id"), "type": activity["type"], "config": activity["config"]})
    with _CACHE_LOCK:
        _ROUTE_CACHE[key] = found
        while len(_ROUTE_CACHE) > topology._CACHE_PACKAGES:
            _ROUTE_CACHE.popitem(last=False)
    return found


def clear_cache() -> None:
    with _CACHE_LOCK:
        _ROUTE_CACHE.clear()


def api_id(team_id: str, artifact: str, environment: str, route: str) -> str:
    """Stable across redeployments and new package versions of the same application."""
    return hashlib.sha256(f"{team_id}|{artifact}|{environment}|{route}".encode()).hexdigest()[:20]


def _text(value: Any, properties: dict[str, str]) -> str | None:
    resolved, _missing = topology._resolve(value, properties)
    return resolved


def deployment_routes(item: dict[str, Any], packages: list[dict[str, Any]] | None = None,
                      machines: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Every hosted route of one deployment with its endpoint details."""
    team = team_of(item)
    package = pc.package_of(item) if packages is None else next(
        (value for value in packages if value.get("packageId") == item.get("packageId") and value.get("teamId", tech_id()) == team), None)
    if package is None:
        return []
    model = topology.package_model(package)
    properties = topology._profile(model, item.get("environment"))
    resources = {str(resource.get("id")): resource for resource in model.get("resources") or []}
    machines = machines if machines is not None else pc.once("machines", lambda: {value.get("id"): value for value in core().read_json(core().MACHINES_FILE, [])})
    plane = pc.plane_of(item)
    artifact = str(item.get("packageId") or ":").split(":", 1)[0]
    output = []
    seen = set()
    for listener in package_listeners(package):
        if not listener["starter"]:
            continue  # only Starter Tasks are hosted
        config = listener["config"]
        resource = resources.get(str(config.get("resourceId") or ""))
        connection = (resource or {}).get("config") or {}
        merged = {**connection, **config}
        path = listener_path(_text(merged.get("basePath"), properties), _text(merged.get("path"), properties) or "/")
        scheme = "https" if (str(merged.get("scheme") or "").lower() == "https" or merged.get("tlsEnabled") in (True, "true")) else "http"
        host = _text(merged.get("host"), properties) or "0.0.0.0"
        if host in ("0.0.0.0", "::", "[::]"):
            host = str((machines.get(plane) or {}).get("host") or "localhost")
        port_text = _text(merged.get("port"), properties) or "8080"
        port = int(port_text) if port_text.isdecimal() and 0 < int(port_text) < 65536 else None
        public = str(_text(merged.get("apiPublicBaseUrl"), properties) or "").rstrip("/")
        if public:
            base_url = public
        elif port is not None:
            shown = f"[{host}]" if ":" in host and not host.startswith("[") else host
            base_url = f"{scheme}://{shown}" + ("" if (scheme, port) in (("http", 80), ("https", 443)) else f":{port}")
        else:
            base_url = None
        protocol = {"soap": "SOAP", "rest": "REST"}.get(listener["type"], "HTTP")
        if protocol == "HTTP" and path.rstrip("/").lower().endswith("/graphql"):
            protocol = "GraphQL"
        for method in methods_of(merged):
            if method in ("HEAD", "OPTIONS"):
                continue
            route = route_key(method, path)
            if route in seen:
                continue
            seen.add(route)
            output.append({
                "id": api_id(team, artifact, str(item.get("environment") or ""), route), "route": route,
                "method": method, "path": route.split(" ", 1)[1], "protocol": protocol,
                "taskId": listener["taskId"], "taskName": listener["taskName"],
                "authentication": str(merged.get("authentication") or "none").lower(),
                "docs": protocol != "SOAP" and merged.get("apiDocsEnabled") not in (False, "false"),
                "baseUrl": base_url, "deploymentId": item.get("id"),
            })
    return output


def default_settings() -> dict[str, Any]:
    return {"access": "open", "analytics": False, "state": "active", "deprecatedAt": None, "sunsetAt": None,
            "retireAtSunset": False, "link": "", "successor": "", "description": ""}


def settings_of(values: dict[str, Any], identifier: str) -> dict[str, Any]:
    stored = values.get(identifier) if isinstance(values.get(identifier), dict) else {}
    return {**default_settings(), **{key: stored[key] for key in default_settings() if key in stored}}


def effective_state(settings: dict[str, Any], moment: datetime | None = None) -> str:
    moment = moment or pc.utcnow()
    sunset = pc.parse_time(settings.get("sunsetAt"))
    if settings.get("state") == "deprecated" and settings.get("retireAtSunset") and sunset and moment >= sunset:
        return "retired"
    return str(settings.get("state") or "active")


def catalog(deployments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """APIs grouped across deployments (one API, several machines) with settings."""
    teams = {team.get("id"): team.get("name") for team in core().read_json(core().TEAMS_FILE, [])}
    values = store()
    grouped: dict[str, dict[str, Any]] = {}
    with pc.batch():
        found = [(item, deployment_routes(item)) for item in deployments]
    for item, routes in found:
        for route in routes:
            entry = grouped.get(route["id"])
            if entry is None:
                settings = settings_of(values["apis"], route["id"])
                entry = grouped[route["id"]] = {
                    "id": route["id"], "route": route["route"], "method": route["method"], "path": route["path"],
                    "protocol": route["protocol"], "application": item.get("application") or item.get("packageId"),
                    "artifact": str(item.get("packageId") or ":").split(":", 1)[0], "environment": item.get("environment"),
                    "teamId": team_of(item), "teamName": teams.get(team_of(item)) or team_of(item),
                    "taskId": route["taskId"], "taskName": route["taskName"], "authentication": route["authentication"],
                    "settings": settings, "lifecycle": effective_state(settings), "endpoints": [], "versions": []}
            version = str(item.get("packageId") or "").partition(":")[2]
            if version and version not in entry["versions"]:
                entry["versions"].append(version)
            entry["endpoints"].append({
                "deploymentId": item.get("id"), "dataPlaneId": pc.plane_of(item), "namespace": item.get("namespace"),
                "state": item.get("state"), "health": (item.get("healthReport") or {}).get("status"),
                "baseUrl": route["baseUrl"], "url": (route["baseUrl"] + route["path"]) if route["baseUrl"] else None,
                "docsUrl": (route["baseUrl"] + "/_mina/docs") if route["baseUrl"] and route["docs"] else None,
                "specUrl": (route["baseUrl"] + "/_mina/openapi.json") if route["baseUrl"] and route["docs"] else None,
                "instances": int(item.get("desiredInstances") or 1)})
    for entry in grouped.values():
        states = {endpoint["state"] for endpoint in entry["endpoints"]}
        entry["status"] = "RUNNING" if "RUNNING" in states else ("FAILED" if "FAILED" in states else sorted(states)[0] if states else "UNKNOWN")
    return sorted(grouped.values(), key=lambda value: (value["application"] or "", value["environment"] or "", value["path"], value["method"]))


def visible_catalog(request: Request) -> list[dict[str, Any]]:
    return catalog(pc.visible_deployments(request))


def find_api(request: Request, identifier: str) -> dict[str, Any]:
    entry = next((value for value in visible_catalog(request) if value["id"] == identifier), None)
    if entry is None:
        raise HTTPException(404, "API not found")
    return entry


def openapi_document(entries: list[dict[str, Any]], title: str) -> dict[str, Any]:
    """An OpenAPI 3 outline of catalog entries (the listener serves the full contract)."""
    paths: dict[str, dict[str, Any]] = {}
    servers = []
    for entry in entries:
        for endpoint in entry["endpoints"]:
            if endpoint.get("baseUrl") and {"url": endpoint["baseUrl"]} not in servers:
                servers.append({"url": endpoint["baseUrl"], "description": f"{entry['environment']} on {endpoint['dataPlaneId']}"})
        operation: dict[str, Any] = {
            "operationId": f"{entry['method'].lower()}_{entry['id']}", "summary": entry["taskName"],
            "description": entry["settings"].get("description") or f"{entry['protocol']} operation of {entry['application']}",
            "responses": {"default": {"description": "Response of the MINA task"}}}
        parameters = [{"name": name, "in": "path", "required": True, "schema": {"type": "string"}}
                      for name in re.findall(r"\{([^{}/]+)\}", entry["path"])]
        if parameters:
            operation["parameters"] = parameters
        if entry["lifecycle"] != "active":
            operation["deprecated"] = True
        if entry["settings"].get("access") == "key":
            operation["security"] = [{"consumerKey": []}]
        specs = [endpoint["specUrl"] for endpoint in entry["endpoints"] if endpoint.get("specUrl")]
        if specs:
            operation["externalDocs"] = {"description": "Full contract served by the listener", "url": specs[0]}
        paths.setdefault(entry["path"], {})[entry["method"].lower()] = operation
    return {"openapi": "3.0.3", "info": {"title": title, "version": ", ".join(sorted({v for e in entries for v in e["versions"]})) or "1"},
            "servers": servers, "paths": paths,
            "components": {"securitySchemes": {"consumerKey": {"type": "apiKey", "in": "header", "name": "X-API-Key"}}}}


# ============================================================ policy

def instances_of(item: dict[str, Any]) -> int:
    try:
        return max(1, int(item.get("desiredInstances") or 1))
    except (TypeError, ValueError):
        return 1


def per_instance(limit: Any, instances: int) -> int | None:
    if limit is None:
        return None
    return int(math.ceil(int(limit) / instances)) if limit else 0


def key_applies(key: dict[str, Any], item: dict[str, Any], consumers: dict[str, dict[str, Any]], moment: datetime) -> bool:
    if key.get("status") != "ACTIVE" or key.get("teamId") != team_of(item):
        return False
    consumer = consumers.get(key.get("consumerId"))
    if consumer is None or consumer.get("status") != "ACTIVE":
        return False
    expires = pc.parse_time(key.get("expiresAt"))
    if expires is not None and expires <= moment:
        return False
    environments = key.get("environments") or []
    return not environments or item.get("environment") in environments


def policy_for(item: dict[str, Any], values: dict[str, Any] | None = None, routes: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """The effective policy document of one deployment, or None when nothing applies."""
    if item.get("state") == "UNDEPLOYED":
        return None
    values = store() if values is None else values
    if not values["apis"] and not values["keys"]:
        return None  # API management not in use: nothing to read from the package
    routes = deployment_routes(item) if routes is None else routes
    if not routes:
        return None
    moment = pc.utcnow()
    consumers = {consumer.get("id"): consumer for consumer in values["consumers"]}
    plans = {plan.get("id"): plan for plan in values["plans"]}
    by_id = {route["id"]: route["route"] for route in routes}
    instances = instances_of(item)
    apis, managed = [], False
    for route in sorted(routes, key=lambda value: value["route"]):
        settings = settings_of(values["apis"], route["id"])
        if settings["access"] != "open" or settings["state"] != "active" or settings["analytics"]:
            managed = True
        entry = {"id": route["id"], "route": route["route"], "access": settings["access"], "state": settings["state"]}
        if settings["state"] != "active":
            entry.update({key: settings[key] for key in ("deprecatedAt", "sunsetAt", "link", "successor") if settings.get(key)})
            entry["retireAtSunset"] = bool(settings.get("retireAtSunset"))
        apis.append(entry)
    keys = []
    for key in sorted(values["keys"], key=lambda value: str(value.get("id"))):
        if not key_applies(key, item, consumers, moment):
            continue
        allowed = [by_id[identifier] for identifier in key.get("apiIds") or [] if identifier in by_id]
        if key.get("apiIds") and not allowed:
            continue
        plan = plans.get(key.get("planId")) or {}
        entry = {"id": key["id"], "consumerId": key.get("consumerId"), "hash": key["hash"],
                 "routes": sorted(allowed) if key.get("apiIds") else "*"}
        if key.get("expiresAt"):
            entry["expiresAt"] = key["expiresAt"]
        for name in ("ratePerMinute", "dailyQuota"):
            limit = per_instance(plan.get(name), instances)
            if limit is not None:
                entry[name] = limit
        keys.append(entry)
    if not managed and not keys:
        return None
    body = {"format": POLICY_FORMAT, "version": 1, "deploymentId": item.get("id"), "environment": item.get("environment"),
            "header": "X-API-Key", "instances": instances, "apis": apis, "keys": keys}
    body["revision"] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]
    return body


def local_directory(deployment_id: str) -> Path:
    return core().DATA_DIR / "api-management" / core().safe(deployment_id)


def is_local(item: dict[str, Any]) -> bool:
    return pc.plane_of(item) == "localhost"


def sync_local(deployment_id: str | None = None) -> int:
    """Write or remove the policy files of localhost deployments; returns the number changed."""
    with pc.batch():
        return _sync_local(deployment_id)


def _sync_local(deployment_id: str | None) -> int:
    values = store()
    changed = 0
    for item in core().read_json(core().DEPLOYMENTS_FILE, []):
        if not is_local(item) or (deployment_id and item.get("id") != deployment_id):
            continue
        directory = local_directory(str(item.get("id")))
        policy = policy_for(item, values)
        if policy is None and not (directory / api_policy_wire.POLICY_NAME).exists():
            continue
        try:
            changed += int(api_policy_wire.sync_policy(directory, {"apiPolicy": policy} if policy else {}))
        except OSError as error:
            LOG.warning("Could not write the API policy of %s: %s", item.get("id"), error)
    return changed


def worker_environment(item: dict[str, Any], _instance_id: str) -> dict[str, str]:
    """WORKER_ENV_HOOKS: localhost workers get the policy file before they start."""
    if not is_local(item):
        return {}
    directory = local_directory(str(item["id"]))
    try:
        policy = policy_for(item)
        if policy is not None or (directory / api_policy_wire.POLICY_NAME).exists():
            api_policy_wire.sync_policy(directory, {"apiPolicy": policy} if policy else {})
    except Exception:  # never stop a worker start over API management
        LOG.exception("API policy for %s could not be prepared", item.get("id"))
    return api_policy_wire.worker_variables(directory)


def agent_record(record: dict[str, Any]) -> None:
    """AGENT_RECORD_HOOKS: data-plane agents receive the policy with the deployment."""
    try:
        policy = policy_for(record)
    except Exception:
        LOG.exception("API policy for %s could not be prepared", record.get("id"))
        return
    if policy is not None:
        record["apiPolicy"] = policy


# ============================================================= usage

def _usage_connection() -> sqlite3.Connection:
    path = pc.data_path(USAGE_DB)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), timeout=15)
    connection.execute("CREATE TABLE IF NOT EXISTS usage (hour TEXT NOT NULL, deployment TEXT NOT NULL, api TEXT NOT NULL, "
                       "route TEXT NOT NULL, consumer TEXT NOT NULL, key TEXT NOT NULL, calls INTEGER NOT NULL DEFAULT 0, "
                       "ok INTEGER NOT NULL DEFAULT 0, client_errors INTEGER NOT NULL DEFAULT 0, server_errors INTEGER NOT NULL DEFAULT 0, "
                       "denied INTEGER NOT NULL DEFAULT 0, throttled INTEGER NOT NULL DEFAULT 0, latency_sum REAL NOT NULL DEFAULT 0, "
                       "latency_max REAL NOT NULL DEFAULT 0, timed INTEGER NOT NULL DEFAULT 0, "
                       "PRIMARY KEY (hour, deployment, route, consumer, key))")
    return connection


def _count(value: Any, limit: int = 10**9) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return 0
    return int(min(value, limit))


def _milliseconds(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return 0.0
    return float(min(value, 10**12))


def check_usage(document: Any) -> None:
    if not isinstance(document, dict) or document.get("format") != "mina-api-usage" or not isinstance(document.get("rows"), list):
        raise HTTPException(422, "Expected a mina-api-usage document")


def ingest(document: Any, deployment_id: str) -> int:
    """Add one worker usage file to the hourly store; returns the rows taken."""
    check_usage(document)
    moment = pc.parse_time(document.get("to")) or pc.utcnow()
    if moment > pc.utcnow() + timedelta(hours=1) or moment < pc.utcnow() - timedelta(days=USAGE_RETENTION_DAYS):
        moment = pc.utcnow()
    hour = moment.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
    rows = []
    for row in document["rows"][:MAX_USAGE_ROWS]:
        if not isinstance(row, dict):
            continue
        route = str(row.get("route") or "")
        if route != "(other)" and not ROUTE_TEXT.fullmatch(route):
            continue
        identifiers = [str(row.get(name) or "") for name in ("apiId", "consumerId", "keyId")]
        if not all(ID_TEXT.fullmatch(value) for value in identifiers):
            continue
        rows.append((hour, deployment_id, identifiers[0], route, identifiers[1], identifiers[2],
                     _count(row.get("calls")), _count(row.get("ok")), _count(row.get("clientErrors")), _count(row.get("serverErrors")),
                     _count(row.get("denied")), _count(row.get("throttled")), _milliseconds(row.get("latencySumMs")),
                     _milliseconds(row.get("latencyMaxMs")), _count(row.get("timedCalls"))))
    if not rows:
        return 0
    with _USAGE_LOCK:
        connection = _usage_connection()
        try:
            with connection:
                connection.executemany(
                    "INSERT INTO usage VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(hour, deployment, route, consumer, key) DO UPDATE SET "
                    "api=excluded.api, calls=calls+excluded.calls, ok=ok+excluded.ok, client_errors=client_errors+excluded.client_errors, "
                    "server_errors=server_errors+excluded.server_errors, denied=denied+excluded.denied, throttled=throttled+excluded.throttled, "
                    "latency_sum=latency_sum+excluded.latency_sum, latency_max=max(latency_max, excluded.latency_max), timed=timed+excluded.timed", rows)
        finally:
            connection.close()
    return len(rows)


def collect_local() -> int:
    """Take usage files written by localhost workers."""
    root = core().DATA_DIR / "api-management"
    if not root.is_dir():
        return 0
    taken = 0
    for directory in root.iterdir():
        if not directory.is_dir():
            continue
        files = api_policy_wire.pending_usage(directory, 500)
        for _path, document in files:
            reported = str(document.get("deploymentId") or "")
            deployment_id = reported if reported and core().safe(reported) == directory.name else directory.name
            try:
                taken += ingest(document, deployment_id)
            except HTTPException:
                pass
        api_policy_wire.forget_usage(files)
    return taken


def prune_usage() -> None:
    limit = (pc.utcnow() - timedelta(days=USAGE_RETENTION_DAYS)).isoformat(timespec="seconds")
    if not pc.data_path(USAGE_DB).exists():
        return
    with _USAGE_LOCK:
        connection = _usage_connection()
        try:
            with connection:
                connection.execute("DELETE FROM usage WHERE hour < ?", (limit,))
        finally:
            connection.close()


def usage_rows(deployment_ids: list[str], hours: int, api: str | None = None, consumer: str | None = None) -> tuple[list[tuple], list[tuple]]:
    """(rows grouped by api/route/consumer/key, hourly totals) for the window."""
    if not deployment_ids or not pc.data_path(USAGE_DB).exists():
        return [], []
    since = (pc.utcnow() - timedelta(hours=hours)).replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
    marks = ",".join("?" for _ in deployment_ids)
    clause = f"deployment IN ({marks}) AND hour >= ?"
    values: list[Any] = [*deployment_ids, since]
    if api:
        clause += " AND api = ?"; values.append(api)
    if consumer is not None:
        clause += " AND consumer = ?"; values.append(consumer)
    with _USAGE_LOCK:
        connection = _usage_connection()
        try:
            grouped = connection.execute(
                f"SELECT api, route, consumer, key, sum(calls), sum(ok), sum(client_errors), sum(server_errors), sum(denied), "
                f"sum(throttled), sum(latency_sum), max(latency_max), sum(timed), group_concat(DISTINCT deployment) FROM usage "
                f"WHERE {clause} GROUP BY api, route, consumer, key ORDER BY sum(calls) DESC LIMIT 5000", values).fetchall()
            series = connection.execute(
                f"SELECT hour, sum(calls), sum(client_errors)+sum(server_errors), sum(denied) FROM usage WHERE {clause} "
                f"GROUP BY hour ORDER BY hour", values).fetchall()
        finally:
            connection.close()
    return grouped, series


def calls_today(deployment_ids: list[str]) -> dict[str, int]:
    """Admitted calls per key since 00:00 UTC (quota use)."""
    if not deployment_ids or not pc.data_path(USAGE_DB).exists():
        return {}
    start = pc.utcnow().replace(hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
    marks = ",".join("?" for _ in deployment_ids)
    with _USAGE_LOCK:
        connection = _usage_connection()
        try:
            rows = connection.execute(f"SELECT key, sum(calls) - sum(denied) FROM usage WHERE deployment IN ({marks}) "
                                      f"AND hour >= ? AND key != '' GROUP BY key", [*deployment_ids, start]).fetchall()
        finally:
            connection.close()
    return {str(key): int(count or 0) for key, count in rows}


def analytics(request: Request, hours: int, api: str | None, consumer: str | None) -> dict[str, Any]:
    deployments = pc.visible_deployments(request)
    everything = core().visible_assets(request, core().read_json(core().DEPLOYMENTS_FILE, []))
    ids = [str(item.get("id")) for item in everything]
    values = store()
    names = {item.get("id"): item.get("name") for item in values["consumers"]}
    entries = {entry["id"]: entry for entry in catalog(deployments)}
    grouped, series = usage_rows(ids, hours, api or None, consumer)
    rows = []
    totals = {"calls": 0, "ok": 0, "clientErrors": 0, "serverErrors": 0, "denied": 0, "throttled": 0}
    for (api_value, route, consumer_value, key, calls, ok, client, server, denied, throttled, latency, latency_max, timed, where) in grouped:
        entry = entries.get(api_value) or {}
        row = {"apiId": api_value, "route": route, "application": entry.get("application"), "environment": entry.get("environment"),
               "consumerId": consumer_value, "consumer": names.get(consumer_value) or ("anonymous" if not consumer_value else consumer_value),
               "keyId": key, "calls": int(calls or 0), "ok": int(ok or 0), "clientErrors": int(client or 0), "serverErrors": int(server or 0),
               "denied": int(denied or 0), "throttled": int(throttled or 0),
               "errorRatePercent": round((int(client or 0) + int(server or 0)) * 100 / int(calls), 2) if calls else None,
               "averageMs": round(float(latency) / int(timed), 2) if timed else None, "maxMs": round(float(latency_max or 0), 2) if timed else None,
               "deployments": sorted(str(where or "").split(","))}
        for name in totals:
            totals[name] += row[name]
        rows.append(row)
    return {"hours": hours, "totals": totals, "rows": rows,
            "series": [{"hour": hour, "calls": int(calls or 0), "errors": int(errors or 0), "denied": int(denied or 0)}
                       for hour, calls, errors, denied in series]}


def csv_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def tick() -> None:
    """Background work: localhost policy files, local usage collection, retention."""
    if not _TICK_LOCK.acquire(blocking=False):
        return
    try:
        sync_local()
        collect_local()
        prune_usage()
    finally:
        _TICK_LOCK.release()


# ============================================================ requests

class ApiSettingsRequest(BaseModel):
    access: str = "open"
    analytics: bool = False
    description: str = Field(default="", max_length=2000)


class LifecycleRequest(BaseModel):
    state: str = "active"
    sunsetAt: str | None = None
    retireAtSunset: bool = False
    link: str = Field(default="", max_length=1000)
    successor: str = Field(default="", max_length=1000)


class PlanRequest(BaseModel):
    teamId: str | None = None
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    ratePerMinute: int | None = Field(default=None, ge=0, le=1_000_000)
    dailyQuota: int | None = Field(default=None, ge=0, le=1_000_000_000)


class ConsumerRequest(BaseModel):
    teamId: str | None = None
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    contact: str = Field(default="", max_length=200)


class KeyRequest(BaseModel):
    planId: str | None = None
    environments: list[str] = Field(default_factory=list, max_length=50)
    apiIds: list[str] = Field(default_factory=list, max_length=500)
    expiresInDays: int = Field(default=365, ge=1, le=3650)
    label: str = Field(default="", max_length=120)


class UsageUpload(BaseModel):
    files: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_UPLOAD_DOCUMENTS)


def find(values: list[dict[str, Any]], identifier: str, label: str) -> dict[str, Any]:
    item = next((value for value in values if value.get("id") == identifier), None)
    if item is None:
        raise HTTPException(404, f"{label} not found")
    return item


def key_status(key: dict[str, Any]) -> str | None:
    """The stored status, or EXPIRED for an active key past its expiry (nothing rewrites the store then)."""
    expires = pc.parse_time(key.get("expiresAt"))
    return "EXPIRED" if key.get("status") == "ACTIVE" and expires is not None and expires <= pc.utcnow() else key.get("status")


def checked_name(value: str) -> str:
    name = pc.text(value, 120)
    if not name:
        raise HTTPException(422, "A name is required")
    return name


def public_key(key: dict[str, Any], used: dict[str, int] | None = None, plans: dict[str, dict] | None = None) -> dict[str, Any]:
    output = {name: value for name, value in key.items() if name != "hash"} | {"status": key_status(key)}
    plan = (plans or {}).get(key.get("planId")) or {}
    output["planName"] = plan.get("name")
    if used is not None:
        output["callsToday"] = used.get(key.get("id"), 0)
        output["dailyQuota"] = plan.get("dailyQuota")
    return output


def changed() -> None:
    """Push a configuration change to localhost workers now (agents pick it up on their next poll)."""
    try:
        sync_local()
    except Exception:
        LOG.exception("API policies could not be refreshed")


def register(router: APIRouter, agent_router: APIRouter) -> None:
    # ---------------------------------------------------------------- catalog
    @router.get("/catalog")
    def list_catalog(request: Request, q: str = "", environment: str = "", teamId: str = "", lifecycle: str = ""):
        entries = visible_catalog(request)
        text = q.strip().lower()
        output = [entry for entry in entries
                  if (not environment or entry["environment"] == environment) and (not teamId or entry["teamId"] == teamId)
                  and (not lifecycle or entry["lifecycle"] == lifecycle)
                  and (not text or any(text in str(value).lower() for value in (entry["route"], entry["application"], entry["taskName"],
                                                                                  entry["environment"], entry["teamName"], entry["protocol"])))]
        return {"apis": output, "environments": sorted({entry["environment"] for entry in entries if entry["environment"]}),
                "teams": sorted({(entry["teamId"], entry["teamName"]) for entry in entries}), "total": len(entries)}

    @router.get("/catalog/{api_id}")
    def api_detail(api_id: str, request: Request):
        entry = find_api(request, api_id)
        values = store()
        plans = {plan.get("id"): plan for plan in values["plans"]}
        consumers = {consumer.get("id"): consumer for consumer in values["consumers"]}
        keys = [public_key(key, None, plans) | {"consumer": (consumers.get(key.get("consumerId")) or {}).get("name")}
                for key in values["keys"] if key.get("teamId") == entry["teamId"] and key_status(key) == "ACTIVE"
                and (not key.get("environments") or entry["environment"] in key["environments"])
                and (not key.get("apiIds") or api_id in key["apiIds"])]
        return {**entry, "keys": keys}

    @router.get("/catalog/{api_id}/openapi")
    def api_openapi(api_id: str, request: Request):
        entry = find_api(request, api_id)
        document = openapi_document([entry], f"{entry['application']} {entry['route']}")
        return Response(json.dumps(document, indent=2), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{entry["artifact"]}-{api_id}.openapi.json"'})

    @router.get("/deployments/{deployment_id}/openapi")
    def deployment_openapi(deployment_id: str, request: Request):
        item = pc.deployment(deployment_id)
        if item is None:
            raise HTTPException(404, "Deployment not found")
        core().require_asset(request, item)
        entries = [entry for entry in catalog([item])]
        document = openapi_document(entries, f"{item.get('application') or item.get('packageId')} ({item.get('environment')})")
        return Response(json.dumps(document, indent=2), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{core().safe(deployment_id)}.openapi.json"'})

    @router.get("/deployments/{deployment_id}/policy")
    def deployment_policy(deployment_id: str, request: Request):
        """The policy file of one deployment, for an exported engine run outside a managed data plane."""
        item = pc.deployment(deployment_id)
        if item is None:
            raise HTTPException(404, "Deployment not found")
        core().require_asset(request, item)
        identity = require_team_manager(request, team_of(item))
        policy = policy_for(item)
        if policy is None:
            raise HTTPException(404, "No API keys, access rules or lifecycle settings apply to this deployment")
        pc.audit("api.policy.download", deployment_id, f"revision={policy['revision']} keys={len(policy['keys'])}",
                 identity=identity, team_id=team_of(item))
        return Response(json.dumps(policy, sort_keys=True, indent=2), media_type="application/json",
                        headers={"Cache-Control": "no-store", "Content-Disposition": f'attachment; filename="api-policy-{core().safe(deployment_id)}.json"'})

    @router.put("/apis/{api_id}/settings")
    def save_settings(api_id: str, payload: ApiSettingsRequest, request: Request):
        entry = find_api(request, api_id)
        identity = require_team_manager(request, entry["teamId"])
        if payload.access not in ("open", "key"):
            raise HTTPException(422, "Access must be open or key")
        with core().STATE_LOCK:
            values = store()
            current = settings_of(values["apis"], api_id)
            current.update(access=payload.access, analytics=payload.analytics, description=pc.text(payload.description, 2000))
            values["apis"][api_id] = {**current, "teamId": entry["teamId"], "route": entry["route"], "updatedAt": pc.stamp(),
                                      "updatedBy": caller_name(identity)}
            save_store(values)
        pc.audit("api.settings", api_id, f"{entry['route']} {entry['environment']} access={payload.access} analytics={payload.analytics}",
                 identity=identity, team_id=entry["teamId"])
        changed()
        return {**entry, "settings": settings_of(store()["apis"], api_id)}

    @router.put("/apis/{api_id}/lifecycle")
    def save_lifecycle(api_id: str, payload: LifecycleRequest, request: Request):
        entry = find_api(request, api_id)
        identity = require_team_manager(request, entry["teamId"])
        if payload.state not in STATES:
            raise HTTPException(422, "State must be active, deprecated or retired")
        sunset = None
        if payload.sunsetAt:
            sunset = iso(pc.require_date(payload.sunsetAt, "sunsetAt"))
        for name in ("link", "successor"):
            value = getattr(payload, name).strip()
            if value and not LINK.fullmatch(value):
                raise HTTPException(422, f"{name} must be an http(s) URL")
        if payload.retireAtSunset and not sunset:
            raise HTTPException(422, "Retiring at sunset needs a sunset date")
        with core().STATE_LOCK:
            values = store()
            current = settings_of(values["apis"], api_id)
            if payload.state == "active":
                current.update(state="active", deprecatedAt=None, sunsetAt=None, retireAtSunset=False, link="", successor="")
            else:
                current.update(state=payload.state, sunsetAt=sunset, retireAtSunset=payload.retireAtSunset,
                               link=payload.link.strip(), successor=payload.successor.strip(),
                               deprecatedAt=current.get("deprecatedAt") or iso(pc.utcnow()))
            values["apis"][api_id] = {**current, "teamId": entry["teamId"], "route": entry["route"], "updatedAt": pc.stamp(),
                                      "updatedBy": caller_name(identity)}
            save_store(values)
        pc.audit("api.lifecycle", api_id, f"{entry['route']} {entry['environment']} state={payload.state} sunset={sunset or '-'}",
                 identity=identity, team_id=entry["teamId"])
        changed()
        return {**entry, "settings": settings_of(store()["apis"], api_id)}

    # ------------------------------------------------------------------ plans
    @router.get("/plans")
    def list_plans(request: Request):
        teams = pc.caller_teams(request)
        return [plan for plan in store()["plans"] if teams is None or plan.get("teamId") in teams]

    @router.post("/plans")
    def create_plan(payload: PlanRequest, request: Request):
        team_id = checked_team(request, payload.teamId)
        identity = require_team_manager(request, team_id)
        plan = {"id": pc.new_id(), "teamId": team_id, "name": checked_name(payload.name), "description": pc.text(payload.description, 1000),
                "ratePerMinute": payload.ratePerMinute, "dailyQuota": payload.dailyQuota, "createdAt": pc.stamp(), "createdBy": caller_name(identity)}
        with core().STATE_LOCK:
            values = store()
            if len(values["plans"]) >= MAX_PLANS:
                raise HTTPException(409, f"At most {MAX_PLANS} plans can exist")
            values["plans"].append(plan)
            save_store(values)
        pc.audit("api.plan.create", plan["id"], f"{plan['name']} perMinute={plan['ratePerMinute']} perDay={plan['dailyQuota']}",
                 identity=identity, team_id=team_id)
        return plan

    @router.put("/plans/{plan_id}")
    def update_plan(plan_id: str, payload: PlanRequest, request: Request):
        with core().STATE_LOCK:
            values = store()
            plan = find(values["plans"], plan_id, "Plan")
            identity = require_team_manager(request, plan.get("teamId") or tech_id())
            plan.update(name=checked_name(payload.name), description=pc.text(payload.description, 1000), ratePerMinute=payload.ratePerMinute,
                        dailyQuota=payload.dailyQuota, updatedAt=pc.stamp(), updatedBy=caller_name(identity))
            save_store(values)
        pc.audit("api.plan.update", plan_id, f"{plan['name']} perMinute={plan['ratePerMinute']} perDay={plan['dailyQuota']}",
                 identity=identity, team_id=plan.get("teamId"))
        changed()
        return plan

    @router.delete("/plans/{plan_id}")
    def delete_plan(plan_id: str, request: Request):
        with core().STATE_LOCK:
            values = store()
            plan = find(values["plans"], plan_id, "Plan")
            identity = require_team_manager(request, plan.get("teamId") or tech_id())
            if any(key.get("planId") == plan_id and key_status(key) == "ACTIVE" for key in values["keys"]):
                raise HTTPException(409, "Active keys use this plan; revoke them or move them to another plan first")
            values["plans"] = [value for value in values["plans"] if value.get("id") != plan_id]
            save_store(values)
        pc.audit("api.plan.delete", plan_id, plan.get("name") or "", identity=identity, team_id=plan.get("teamId"))
        return {"deleted": True, "id": plan_id}

    # -------------------------------------------------------------- consumers
    def require_unused_name(consumers: list[dict[str, Any]], consumer: dict[str, Any]) -> None:
        if any(value.get("id") != consumer["id"] and value.get("teamId") == consumer.get("teamId")
               and str(value.get("name")).lower() == consumer["name"].lower() for value in consumers):
            raise HTTPException(409, "The team already has a consumer with this name")

    @router.get("/consumers")
    def list_consumers(request: Request):
        teams = pc.caller_teams(request)
        values = store()
        plans = {plan.get("id"): plan for plan in values["plans"]}
        visible = [consumer for consumer in values["consumers"] if teams is None or consumer.get("teamId") in teams]
        ids = [str(item.get("id")) for item in core().visible_assets(request, core().read_json(core().DEPLOYMENTS_FILE, []))]
        used = calls_today(ids)
        output = []
        for consumer in visible:
            keys = [public_key(key, used, plans) for key in values["keys"] if key.get("consumerId") == consumer.get("id")]
            output.append({**consumer, "keys": sorted(keys, key=lambda value: str(value.get("createdAt") or ""), reverse=True)})
        return output

    @router.post("/consumers")
    def create_consumer(payload: ConsumerRequest, request: Request):
        team_id = checked_team(request, payload.teamId)
        identity = require_team_manager(request, team_id)
        consumer = {"id": pc.new_id(), "teamId": team_id, "name": checked_name(payload.name), "description": pc.text(payload.description, 1000),
                    "contact": pc.text(payload.contact, 200), "status": "ACTIVE", "createdAt": pc.stamp(), "createdBy": caller_name(identity)}
        with core().STATE_LOCK:
            values = store()
            if len(values["consumers"]) >= MAX_CONSUMERS:
                raise HTTPException(409, f"At most {MAX_CONSUMERS} consumers can exist")
            require_unused_name(values["consumers"], consumer)
            values["consumers"].append(consumer)
            save_store(values)
        pc.audit("api.consumer.create", consumer["id"], consumer["name"], identity=identity, team_id=team_id)
        return {**consumer, "keys": []}

    @router.put("/consumers/{consumer_id}")
    def update_consumer(consumer_id: str, payload: ConsumerRequest, request: Request):
        with core().STATE_LOCK:
            values = store()
            consumer = find(values["consumers"], consumer_id, "Consumer")
            identity = require_team_manager(request, consumer.get("teamId") or tech_id())
            previous = str(consumer.get("name")).lower()
            consumer.update(name=checked_name(payload.name), description=pc.text(payload.description, 1000), contact=pc.text(payload.contact, 200),
                            updatedAt=pc.stamp(), updatedBy=caller_name(identity))
            if consumer["name"].lower() != previous:  # duplicates stored earlier stay editable
                require_unused_name(values["consumers"], consumer)
            save_store(values)
        pc.audit("api.consumer.update", consumer_id, consumer["name"], identity=identity, team_id=consumer.get("teamId"))
        return consumer

    def set_consumer_status(consumer_id: str, status: str, request: Request) -> dict[str, Any]:
        with core().STATE_LOCK:
            values = store()
            consumer = find(values["consumers"], consumer_id, "Consumer")
            identity = require_team_manager(request, consumer.get("teamId") or tech_id())
            consumer.update(status=status, updatedAt=pc.stamp(), updatedBy=caller_name(identity))
            save_store(values)
        pc.audit("api.consumer." + ("suspend" if status == "SUSPENDED" else "activate"), consumer_id, consumer.get("name") or "",
                 identity=identity, team_id=consumer.get("teamId"))
        changed()
        return consumer

    @router.post("/consumers/{consumer_id}/suspend")
    def suspend_consumer(consumer_id: str, request: Request):
        return set_consumer_status(consumer_id, "SUSPENDED", request)

    @router.post("/consumers/{consumer_id}/activate")
    def activate_consumer(consumer_id: str, request: Request):
        return set_consumer_status(consumer_id, "ACTIVE", request)

    @router.delete("/consumers/{consumer_id}")
    def delete_consumer(consumer_id: str, request: Request):
        with core().STATE_LOCK:
            values = store()
            consumer = find(values["consumers"], consumer_id, "Consumer")
            identity = require_team_manager(request, consumer.get("teamId") or tech_id())
            if any(key.get("consumerId") == consumer_id and key_status(key) == "ACTIVE" for key in values["keys"]):
                raise HTTPException(409, "Revoke the consumer's active keys before deleting it")
            values["consumers"] = [value for value in values["consumers"] if value.get("id") != consumer_id]
            values["keys"] = [value for value in values["keys"] if value.get("consumerId") != consumer_id]
            save_store(values)
        pc.audit("api.consumer.delete", consumer_id, consumer.get("name") or "", identity=identity, team_id=consumer.get("teamId"))
        return {"deleted": True, "id": consumer_id}

    # ------------------------------------------------------------------- keys
    @router.post("/consumers/{consumer_id}/keys")
    def issue_key(consumer_id: str, payload: KeyRequest, request: Request):
        values = store()
        consumer = find(values["consumers"], consumer_id, "Consumer")
        team_id = consumer.get("teamId") or tech_id()
        identity = require_team_manager(request, team_id)
        if consumer.get("status") != "ACTIVE":
            raise HTTPException(409, "Activate the consumer before issuing keys")
        if payload.planId:
            plan = find(values["plans"], payload.planId, "Plan")
            if plan.get("teamId") != team_id:
                raise HTTPException(422, "The plan belongs to another team")
        visible = {entry["id"]: entry for entry in visible_catalog(request) if entry["teamId"] == team_id}
        unknown = [value for value in payload.apiIds if value not in visible]
        if unknown:
            raise HTTPException(422, f"Unknown or foreign APIs: {', '.join(unknown[:5])}")
        environments = sorted({pc.text(value, 60) for value in payload.environments if str(value).strip()})
        raw = KEY_PREFIX + token_source.token_urlsafe(32)
        key = {"id": pc.new_id(), "consumerId": consumer_id, "teamId": team_id, "planId": payload.planId or None,
               "label": pc.text(payload.label, 120), "hash": hashlib.sha256(raw.encode()).hexdigest(), "hint": raw[:len(KEY_PREFIX) + 4] + "…",
               "environments": environments, "apiIds": sorted(set(payload.apiIds)), "status": "ACTIVE", "createdAt": pc.stamp(),
               "createdBy": caller_name(identity), "expiresAt": iso(pc.utcnow() + timedelta(days=payload.expiresInDays))}
        with core().STATE_LOCK:
            values = store()
            find(values["consumers"], consumer_id, "Consumer")
            if len(values["keys"]) >= MAX_KEYS:
                raise HTTPException(409, f"At most {MAX_KEYS} keys can exist; delete revoked keys first")
            values["keys"].append(key)
            save_store(values)
        pc.audit("api.key.issue", key["id"], f"consumer={consumer.get('name')} plan={payload.planId or '-'} "
                 f"environments={','.join(environments) or 'all'} apis={len(key['apiIds']) or 'all'} expires={key['expiresAt']}",
                 identity=identity, team_id=team_id)
        changed()
        return no_store({"key": public_key(key), "value": raw, "shownOnce": True, "header": "X-API-Key"})

    def change_key(key_id: str, request: Request, action: str) -> dict[str, Any]:
        with core().STATE_LOCK:
            values = store()
            key = find(values["keys"], key_id, "Key")
            identity = require_team_manager(request, key.get("teamId") or tech_id())
            if action == "revoke":
                if key.get("status") != "ACTIVE":
                    raise HTTPException(409, "The key is not active")
                key.update(status="REVOKED", revokedAt=pc.stamp(), revokedBy=caller_name(identity))
            else:
                if key_status(key) == "ACTIVE":
                    raise HTTPException(409, "Revoke the key before deleting it")
                values["keys"] = [value for value in values["keys"] if value.get("id") != key_id]
            save_store(values)
        pc.audit(f"api.key.{action}", key_id, f"consumer={key.get('consumerId')}", identity=identity, team_id=key.get("teamId"))
        changed()
        return key

    @router.post("/keys/{key_id}/revoke")
    def revoke_key(key_id: str, request: Request):
        return public_key(change_key(key_id, request, "revoke"))

    @router.delete("/keys/{key_id}")
    def delete_key(key_id: str, request: Request):
        change_key(key_id, request, "delete")
        return {"deleted": True, "id": key_id}

    # ------------------------------------------------------------------ usage
    @router.get("/usage")
    def usage(request: Request, hours: int = 24, apiId: str = "", consumerId: str | None = None):
        collect_now()
        return analytics(request, max(1, min(hours, 24 * USAGE_RETENTION_DAYS)), apiId, consumerId)

    @router.get("/usage.csv")
    def usage_csv(request: Request, hours: int = 24, apiId: str = "", consumerId: str | None = None):
        collect_now()
        data = analytics(request, max(1, min(hours, 24 * USAGE_RETENTION_DAYS)), apiId, consumerId)
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        columns = ["application", "environment", "route", "apiId", "consumer", "consumerId", "keyId", "calls", "ok", "clientErrors",
                   "serverErrors", "denied", "throttled", "errorRatePercent", "averageMs", "maxMs"]
        writer.writerow(columns)
        for row in data["rows"]:
            writer.writerow([csv_cell(row.get(name)) for name in columns])
        return Response(buffer.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="api-usage-{data["hours"]}h.csv"', "Cache-Control": "no-store"})

    # ------------------------------------------------------------ agent upload
    @agent_router.post("/{deployment_id}/api-usage")
    def agent_usage(plane_id: str, deployment_id: str, payload: UsageUpload, request: Request):
        core().require_runtime_agent(request, plane_id)
        item = pc.deployment(deployment_id)
        if item is None or pc.plane_of(item) != plane_id:
            raise HTTPException(404, "Deployment not found on this data plane")
        for document in payload.files:  # all or nothing: the agent sends a refused upload again
            check_usage(document)
        taken = 0
        for document in payload.files:
            taken += ingest(document, deployment_id)
        return {"accepted": len(payload.files), "rows": taken}


def collect_now() -> None:
    """Analytics include what localhost workers wrote since the last tick."""
    try:
        if _TICK_LOCK.acquire(blocking=False):
            try:
                collect_local()
            finally:
                _TICK_LOCK.release()
    except Exception:
        LOG.exception("Local API usage could not be collected")


def install(app: FastAPI, module: Any) -> None:
    pc.bind(module)
    SETTINGS["loops"] = module.env_value("MINA_ADMIN_PRODUCTION_LOOPS", "1").strip() != "0"
    router = APIRouter(prefix="/api/api-management", tags=["api-management"])
    agent_router = APIRouter(prefix="/api/data-planes/{plane_id}/agent/deployments", tags=["api-management-agent"])
    register(router, agent_router)
    app.include_router(router)
    app.include_router(agent_router)
    hooks = getattr(module, "WORKER_ENV_HOOKS", None)
    if hooks is not None and worker_environment not in hooks:
        hooks.append(worker_environment)
    records = getattr(module, "AGENT_RECORD_HOOKS", None)
    if records is not None and agent_record not in records:
        records.append(agent_record)

    async def loop() -> None:
        while True:
            await asyncio.sleep(TICK_SECONDS)
            try:
                await asyncio.to_thread(tick)
            except Exception:
                LOG.exception("API management tick failed")

    async def start() -> None:
        if SETTINGS["loops"]:
            app.state.api_management_task = asyncio.create_task(loop())

    async def stop() -> None:
        task = getattr(app.state, "api_management_task", None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            app.state.api_management_task = None

    app.router.on_startup.append(start)
    app.router.on_shutdown.append(stop)
