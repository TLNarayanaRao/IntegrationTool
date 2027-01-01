"""Integration topology and endpoint health checks.

The topology is derived from what is deployed, never from guesses:

* Starter Tasks (listeners, consumers, timers, HTTP endpoints) from the
  package's task inventory and their live intake status;
* shared resources (connections) from the stored package: the JSON
  descriptors of standard packages (``application/resources/<type>/<id>.json``)
  or, for Python engine archives, the literal ``SharedResource(...)`` calls of
  ``application/project.py`` read with :mod:`ast` (the package code is never
  imported or executed);
* the endpoint (scheme, host, port) of each resource, with ``${property}``
  references resolved from the deployment's environment profile.

Only scheme, host and port are kept: user information, paths, query strings
and every credential-like value are dropped. Endpoints that are supplied as
secrets at deploy time show as "set at deploy time".

Endpoint checks open a TCP connection (and a TLS handshake for TLS schemes,
reporting the certificate expiry) from the Control Plane host, with a short
timeout, only to endpoints taken from deployed resources. Link-local,
multicast, unspecified and reserved addresses (cloud metadata) are never
contacted; loopback addresses only for the Technology Team. Nothing is sent
after the handshake.
"""
from __future__ import annotations

import ast
import hashlib
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import ops_common as oc
from . import prod_common as pc
from .notifications import blocked_address

CHECKS_FILE = "insight/endpoint-checks.json"
MAX_RESOURCES = 200
MAX_RESOURCE_BYTES = 256 * 1024
MAX_PROJECT_BYTES = 8 * 1024 * 1024
MAX_ENDPOINTS_TRACKED = 2000
HISTORY = 20
MAX_CHECK_BATCH = 50
SETTINGS = {"timeoutSeconds": 3.0, "workers": 8}
TLS_SCHEMES = {"https", "ldaps", "ftps", "imaps", "smtps", "pop3s", "wss", "amqps", "ssl", "kafka+ssl", "rediss", "https-remoting", "remote+https"}
DEFAULT_PORTS = {"http": 80, "https": 443, "ws": 80, "wss": 443, "ftp": 21, "ftps": 990, "sftp": 22, "ssh": 22,
                 "smtp": 25, "smtps": 465, "imap": 143, "imaps": 993, "pop3": 110, "pop3s": 995, "ldap": 389, "ldaps": 636,
                 "postgresql": 5432, "postgres": 5432, "mysql": 3306, "mariadb": 3306, "sqlserver": 1433, "mssql": 1433,
                 "oracle": 1521, "db2": 50000, "mongodb": 27017, "redis": 6379, "rediss": 6380, "amqp": 5672, "amqps": 5671,
                 "kafka": 9092, "tcp": None, "ssl": None, "nats": 4222, "mqtt": 1883, "snowflake": 443, "databricks": 443,
                 "tibjmsnaming": 7222, "http-remoting": 8080, "remote+http": 8080, "https-remoting": 8443, "remote+https": 8443, "jnp": 1099, "remote": 4447}
TYPE_PORTS = {"sftp": 22, "ftp": 21, "smtp": 25, "email_send": 25, "imap": 993, "email_receive": 993, "ldap": 389,
              "kafka": 9092, "ems": 7222, "redis": 6379, "mongodb": 27017, "rabbitmq": 5672, "amqp": 5672, "http": 443, "rest": 443,
              "soap": 443, "snowflake": 443}
URL_KEYS = ("url", "baseurl", "base_url", "endpoint", "endpointurl", "uri", "serviceurl", "wsdl", "wsdlurl", "jdbcurl",
            "jdbc_url", "connectionurl", "brokerurl", "broker_url", "providerurl", "provider_url", "serverurl", "jndiproviderurl", "address",
            "tokenurl", "token_url", "authurl", "oauthtokenurl", "schemaregistryurl")
HOST_KEYS = ("host", "hostname", "server", "servername", "smtphost", "imaphost", "dbhost", "account_host",
             "applicationserverhost", "messageserverhost", "gatewayhost")
PORT_KEYS = ("port", "smtpport", "imapport", "dbport")
LIST_KEYS = ("brokers", "bootstrapservers", "bootstrap_servers", "bootstrap.servers", "hosts", "nodes", "servers", "hostport")
_NEXT_URL = re.compile(r",(?=\s*[A-Za-z][\w+.-]*://)")
_FAILOVER = re.compile(r"failover:\(?(.*?)\)?(?:\?[^)]*)?", re.IGNORECASE)
_REFERENCE = re.compile(r"\$\{([^}]{1,200})\}|%%([^%]{1,200})%%")
_HOSTNAME = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,252})$|^\[[0-9A-Fa-f:.]+\]$|^[0-9A-Fa-f:.]+$")

# Pages walk every deployed package in the same order; a cache smaller than the
# number of packages would miss every time.
_CACHE_PACKAGES = 2000
_PACKAGE_CACHE: "OrderedDict[tuple, dict[str, Any]]" = OrderedDict()
_CACHE_LOCK = threading.Lock()
_CHECK_LOCK = threading.Lock()


# ------------------------------------------------------------ package reading

def _plain(node: ast.AST) -> Any:
    """A constant, list or dictionary. Exported applications write dictionaries as ``dict(key=value)``."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "dict" and not node.args:
        if any(keyword.arg is None for keyword in node.keywords):
            raise ValueError("not a literal")
        return {keyword.arg: _plain(keyword.value) for keyword in node.keywords}
    if isinstance(node, ast.Dict):
        if any(key is None for key in node.keys):
            raise ValueError("not a literal")
        return {ast.literal_eval(key): _plain(value) for key, value in zip(node.keys, node.values)}
    if isinstance(node, ast.List):
        return [_plain(value) for value in node.elts]
    return ast.literal_eval(node)


def _literal(node: ast.AST) -> Any:
    try:
        return _plain(node)
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        return None


def _call_name(node: ast.Call) -> str:
    func = node.func
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


def _keywords(node: ast.Call) -> dict[str, Any]:
    return {keyword.arg: _literal(keyword.value) for keyword in node.keywords if keyword.arg}


def parse_python_project(source: str) -> dict[str, Any]:
    """Resources and environment profiles of an exported ``application/project.py`` (literal values only)."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return {"resources": [], "properties": {}}
    resources: list[dict[str, Any]] = []
    properties: dict[str, list[dict[str, Any]]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _call_name(node)
        if name == "SharedResource" and len(resources) < MAX_RESOURCES:
            values = _keywords(node)
            if isinstance(values.get("id"), str):
                resources.append({"id": values["id"], "type": str(values.get("type") or ""), "name": str(values.get("name") or values["id"]),
                                  "config": values.get("config") if isinstance(values.get("config"), dict) else {}})
        elif name == "Project":
            for keyword in node.keywords:
                if keyword.arg != "properties" or not isinstance(keyword.value, ast.Dict):
                    continue
                for key, value in zip(keyword.value.keys, keyword.value.values):
                    environment = _literal(key) if key is not None else None
                    if not isinstance(environment, str) or not isinstance(value, ast.List):
                        continue
                    rows = []
                    for element in value.elts[:2000]:
                        if isinstance(element, ast.Call) and _call_name(element) == "EnvironmentProperty":
                            rows.append(_keywords(element))
                    properties[environment] = rows
    return {"resources": resources, "properties": properties}


def _read_json(path: Path) -> Any:
    try:
        if path.stat().st_size > MAX_RESOURCE_BYTES:
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def package_model(package: dict[str, Any]) -> dict[str, Any]:
    """Resources and profiles of a stored package (cached per package version on disk)."""
    return pc.once(("package-model", package.get("storagePath")), lambda: _package_model(package))


def _package_model(package: dict[str, Any]) -> dict[str, Any]:
    try:
        root = pc.core().stored_package_path(package)
    except Exception:  # HTTPException for a damaged storage path
        return {"resources": [], "properties": {}}
    manifest = root / "manifest.json"
    try:
        signature = manifest.stat().st_mtime_ns
    except OSError:
        signature = None
    key = (str(root), signature)
    with _CACHE_LOCK:
        if key in _PACKAGE_CACHE:
            _PACKAGE_CACHE.move_to_end(key)
            return _PACKAGE_CACHE[key]
    model: dict[str, Any] = {"resources": [], "properties": {}}
    project_py = root / "application" / "project.py"
    if project_py.is_file():
        try:
            if project_py.stat().st_size <= MAX_PROJECT_BYTES:
                model = parse_python_project(project_py.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            pass
    resource_root = root / "application" / "resources"
    if resource_root.is_dir():
        for path in sorted(resource_root.glob("*/*.json"))[:MAX_RESOURCES]:
            value = _read_json(path)
            if isinstance(value, dict) and value.get("id"):
                model["resources"].append({"id": str(value["id"]), "type": str(value.get("type") or path.parent.name),
                                           "name": str(value.get("name") or value["id"]),
                                           "config": value.get("config") if isinstance(value.get("config"), dict) else {}})
    environments = root / "environments"
    if environments.is_dir():
        for path in sorted(environments.glob("*.json"))[:50]:
            value = _read_json(path)
            if isinstance(value, list):
                # A stored profile (edited in the Control Plane) overrides the values compiled into project.py.
                merged = {str(row.get("key")): row for row in model["properties"].get(path.stem, []) if isinstance(row, dict)}
                merged.update({str(row.get("key")): row for row in value if isinstance(row, dict)})
                model["properties"][path.stem] = list(merged.values())
    with _CACHE_LOCK:
        _PACKAGE_CACHE[key] = model
        while len(_PACKAGE_CACHE) > _CACHE_PACKAGES:
            _PACKAGE_CACHE.popitem(last=False)
    return model


def environment_profile(package: dict[str, Any], environment: str) -> list[dict[str, Any]] | None:
    """Properties of one environment, or None when the package has none for it.

    ``environments/<name>.json`` counts when it exists. Engine Python packages have no such file: their
    properties are read from application/project.py as text, the code is never run. Password values are blank."""
    core = pc.core()
    path = core.stored_package_path(package) / "environments" / f"{core.safe(environment)}.json"
    if path.is_file():
        values = pc.once(("profile", str(path)), lambda: core.read_json(path, []))
    else:
        values = package_model(package)["properties"].get(environment)
        if values is None:
            return None
    rows = [value for value in values if isinstance(value, dict) and str(value.get("key") or "").strip()] if isinstance(values, list) else []
    return [{**row, "value": ""} if row.get("data_type") == "password" else row for row in rows]


def clear_cache() -> None:
    with _CACHE_LOCK:
        _PACKAGE_CACHE.clear()


# ------------------------------------------------------------------ endpoints

def _profile(model: dict[str, Any], environment: str | None) -> dict[str, str]:
    """Non-secret property values of an environment profile."""
    output = {}
    for row in model["properties"].get(environment or "", []) or []:
        key = str(row.get("key") or "")
        if not key or row.get("data_type") == "password":
            continue
        value = row.get("value")
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            output[key] = str(value)
    return output


def _resolve(value: Any, properties: dict[str, str], depth: int = 0) -> tuple[str | None, bool]:
    """(resolved text, needs deploy-time value)."""
    if isinstance(value, bool) or value is None:
        return None, False
    if isinstance(value, (int, float)):
        return str(value), False
    if not isinstance(value, str):
        return None, False
    missing = False

    def replace(match: re.Match) -> str:
        nonlocal missing
        # Studio writes ${properties.name}; ${connections.name} is short for a property of that name.
        name = (match.group(1) or match.group(2) or "").strip().removeprefix("properties.")
        resolved = properties.get(name)
        if resolved and depth < 5 and _REFERENCE.search(resolved):
            resolved, nested = _resolve(resolved, properties, depth + 1)
            missing = missing or nested
        if resolved in (None, ""):
            missing = True
            return ""
        return resolved

    text = _REFERENCE.sub(replace, value.strip())
    return (text or None), missing


def _valid_host(host: str | None) -> bool:
    return bool(host) and len(host) <= 253 and bool(_HOSTNAME.match(host))


def _oracle_address(text: str) -> list[dict[str, Any]]:
    """host:1522/service, host:1522:SID, //h1,h2:1522/service, tcps://host:2484/service or a (DESCRIPTION=...)."""
    if text.startswith("("):
        pairs = re.findall(r"\(\s*HOST\s*=\s*([^()\s]+)\s*\)\s*\(\s*PORT\s*=\s*(\d+)\s*\)", text, re.IGNORECASE)
    else:
        servers = re.split(r"[/?]", re.sub(r"^(?:\w+:)?//", "", text), maxsplit=1)[0]
        pairs = [(part.split(":") + [""])[:2] for part in servers.split(",")]
    return [{"scheme": "oracle", "host": host.strip().lower(), "port": int(port) if port.isdecimal() else 1521}
            for host, port in pairs[:10] if _valid_host(host.strip())]


def _sqlserver_address(server: str, port: str = "") -> list[dict[str, Any]]:
    """host, host:1433, host,1433 and host\\INSTANCE. Without a port, SQL Server Browser finds the instance."""
    match = re.fullmatch(r"(?:tcp:)?([^\\:,]+)(\\[^\\:,]+)?(?:[:,]\s*(\d+))?", server.strip(), re.IGNORECASE)
    if not match or not _valid_host(match[1]):
        return []
    number = match[3] or port
    return [{"scheme": "sqlserver", "host": match[1].lower(), "port": int(number) if number.isdecimal() else None if match[2] else 1433}]


def _sqlserver_url(text: str) -> list[dict[str, Any]]:
    """The part after sqlserver://, or an ODBC text such as Server=host,1433;Database=orders."""
    address, _, rest = text.partition(";")
    if "=" in address:
        address, rest = "", text
    settings = {key.strip().lower(): value.strip() for key, _, value in (item.partition("=") for item in rest.split(";"))}
    server = address.split("/", 1)[0] or next((settings[key] for key in ("servername", "server", "data source") if settings.get(key)), "")
    return _sqlserver_address(server, settings.get("portnumber") or settings.get("port") or "")


def _from_url(text: str, resource_type: str) -> list[dict[str, Any]]:
    candidate = text.strip()
    if candidate.lower().startswith("jdbc:"):
        candidate = candidate[5:]
        lowered = candidate.lower()
        if lowered.startswith("oracle:") and "@" in candidate:
            return _oracle_address(candidate.split("@", 1)[1].strip())
        if lowered.startswith("sqlserver://"):
            return _sqlserver_url(candidate[len("sqlserver://"):])
        candidate = re.sub(r"^(mysql|mariadb):[a-z]+:(?=//)", r"\1:", candidate, flags=re.IGNORECASE)  # mysql:loadbalance://a,b
        candidate = re.sub(r"^jtds:(?=sqlserver://)", "", candidate, flags=re.IGNORECASE)
        candidate = candidate.split(";", 1)[0]
    if "://" not in candidate:
        return []
    try:
        parts = urlsplit(candidate)
        scheme = (parts.scheme or "").lower()
        hosts = parts.netloc.rsplit("@", 1)[-1]
    except ValueError:
        return []
    output = []
    for chunk in hosts.split(",")[:10]:
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            sub = urlsplit(f"//{chunk}")
            host, port = sub.hostname, sub.port
        except ValueError:
            continue
        if not _valid_host(host):
            continue
        port = port or (7243 if scheme == "ssl" and resource_type.lower() == "ems" else None) or DEFAULT_PORTS.get(scheme) or TYPE_PORTS.get(resource_type.lower())
        output.append({"scheme": scheme, "host": host, "port": port})
    return output


def _urls(text: str) -> list[str]:
    """One entry per server of a broker list: ``tcp://a:7222,tcp://b:7222`` or ``failover:(tcp://a,tcp://b)?...``."""
    failover = _FAILOVER.fullmatch(text.strip())
    return _NEXT_URL.split(failover.group(1) if failover else text)[:10]


def endpoints_of(resource: dict[str, Any], properties: dict[str, str]) -> tuple[list[dict[str, Any]], bool]:
    """Endpoints (scheme/host/port only) of one resource and whether part of it is set at deploy time."""
    config = resource.get("config") or {}
    resource_type = str(resource.get("type") or "")
    flat = {str(key).lower(): value for key, value in config.items()} if isinstance(config, dict) else {}
    for nested in ("connection", "server", "settings"):
        if isinstance(flat.get(nested), dict):
            for key, value in flat[nested].items():
                flat.setdefault(str(key).lower(), value)
    found: list[dict[str, Any]] = []
    sap_gateway: list[dict[str, Any]] = []  # beside the application or message server
    deploy_time = False
    skipped = set()
    driver = str(flat.get("driver") or "").strip().lower() if resource_type.lower() == "jdbc" else ""
    if driver == "sqlite":
        return [], False  # a file
    if driver in ("mysql", "mariadb", "db2", "databricks") and (flat.get("host") or driver == "databricks" and flat.get("serverhostname")):
        skipped = {"url"}  # as the runtime: these drivers prefer Host, the others the URL
    if resource_type.lower() in ("ems", "jms"):  # the editor keeps the values of the way that is not used
        jndi = str(flat.get("connectionfactorytype") or "").strip().lower() == "jndi" or "jboss" in str(flat.get("provider") or "").lower()
        used, other = ("jndiproviderurl", "serverurl") if jndi else ("serverurl", "jndiproviderurl")
        if flat.get(used):
            skipped = {other}
    for key in URL_KEYS:
        if key in flat and key not in skipped:
            text, missing = _resolve(flat[key], properties)
            deploy_time = deploy_time or missing
            if text and not missing:
                if driver == "oracle" and "://" not in text and not text.lower().startswith("jdbc:"):
                    found.extend(_oracle_address(text))
                elif driver in ("sqlserver", "mssql") and "://" not in text:
                    found.extend(_sqlserver_url(text))
                else:
                    for url in _urls(text):
                        found.extend(_from_url(url, resource_type))
    if resource_type.lower() == "pubsub":
        emulator, missing = _resolve(flat.get("emulatorhost"), properties)
        deploy_time = deploy_time or missing
        if not missing:
            found.extend(_from_url(f"http://{emulator}" if emulator else "https://pubsub.googleapis.com", resource_type))
    if resource_type.lower() == "sap" and flat.get("gatewayhost"):
        gateway, missing = _resolve(flat["gatewayhost"], properties)
        service, service_missing = _resolve(flat.get("gatewayservice"), properties)
        deploy_time = deploy_time or missing or service_missing
        if not missing and _valid_host(gateway):
            number, _ = _resolve(flat.get("systemnumber"), properties)
            named = re.fullmatch(r"sapgw(\d{2})", (service or "").strip().lower())  # sapgw00 is port 3300
            text = f"33{named.group(1)}" if named else service or f"33{(number or '0').zfill(2)}"
            sap_gateway = [{"scheme": "sap", "host": gateway, "port": int(text) if text.isdecimal() else None}]
    if "snowflake" in (resource_type.lower(), driver) and flat.get("account"):
        account, missing = _resolve(flat["account"], properties)
        deploy_time = deploy_time or missing
        host = f"{account}".lower().removesuffix(".snowflakecomputing.com") + ".snowflakecomputing.com"
        if account and not missing and _valid_host(host):
            found.append({"scheme": "snowflake", "host": host, "port": 443})
    for key in LIST_KEYS:
        if key in flat:
            values = flat[key] if isinstance(flat[key], list) else [flat[key]]
            for value in values[:10]:
                text, missing = _resolve(value, properties)
                deploy_time = deploy_time or missing
                for chunk in (text or "").split(",")[:10]:
                    chunk = chunk.strip()
                    if chunk and not missing:
                        found.extend(_from_url(chunk if "://" in chunk else f"tcp://{chunk}", resource_type) or [])
    if not found:
        host_keys = HOST_KEYS
        if resource_type.lower() == "sap":  # as the runtime: the message server wins; the gateway is found above
            host_keys = ("messageserverhost", "applicationserverhost", "ashost", "host")
        if driver == "databricks":
            host_keys = ("serverhostname", "host")
        host_text = next((flat[key] for key in host_keys if flat.get(key) not in (None, "")), None)
        if host_text is not None:
            host, missing = _resolve(host_text, properties)
            deploy_time = deploy_time or missing
            port_value = next((flat[key] for key in PORT_KEYS if key in flat), None)
            port_text, port_missing = _resolve(port_value, properties) if port_value is not None else (None, False)
            deploy_time = deploy_time or port_missing
            if port_value is None and flat.get("systemnumber") and not flat.get("messageserverhost"):
                number, _ = _resolve(flat["systemnumber"], properties)  # SAP gateway: 33 and the system number
                port_text = f"33{number.zfill(2)}" if number and number.isdecimal() and len(number) <= 2 else None
            if port_value is None and flat.get("messageserverhost"):
                port_text = "3600"  # the usual port of sapms<SID>
            if host and "://" in host:
                found.extend(_from_url(host, resource_type))
            elif driver in ("sqlserver", "mssql"):
                found.extend(_sqlserver_address(host or "", port_text or ""))
            elif _valid_host(host):
                port = int(port_text) if port_text and port_text.isdecimal() else DEFAULT_PORTS.get(driver) or TYPE_PORTS.get(resource_type.lower())
                found.append({"scheme": driver or resource_type.lower() or "tcp", "host": host, "port": port})
    found.extend(sap_gateway)
    unique: dict[str, dict[str, Any]] = {}
    for endpoint in found:
        port = endpoint.get("port")
        endpoint["port"] = port if isinstance(port, int) and 0 < port < 65536 else None
        endpoint["host"] = endpoint["host"].lower().strip("[]")
        unique.setdefault(endpoint_key(endpoint), endpoint)
    return list(unique.values())[:20], deploy_time


def endpoint_key(endpoint: dict[str, Any]) -> str:
    return f"{endpoint.get('scheme') or 'tcp'}://{endpoint['host']}:{endpoint.get('port') or ''}"


def endpoint_id(key: str) -> str:
    return hashlib.sha1(key.encode()).hexdigest()[:16]


# ------------------------------------------------------------------- topology

def topology(deployments: list[dict[str, Any]]) -> dict[str, Any]:
    core = pc.core()
    packages = pc.package_index()
    checks = load_checks()
    planes = {plane["id"]: plane for plane in core.data_plane_inventory()}
    endpoints: dict[str, dict[str, Any]] = {}
    nodes_deployments = []
    with oc.read_pass():
        for item in deployments:
            team = item.get("teamId", core.TECHNOLOGY_TEAM_ID)
            package = packages.get((team, str(item.get("packageId")))) or {}
            model = package_model(package) if package else {"resources": [], "properties": {}}
            properties = _profile(model, item.get("environment"))
            live = oc.merged_starter_status(item["id"])
            starters = [{"taskId": value["taskId"], "name": value["name"], "kind": value["kind"], "eventType": value.get("eventType"),
                         "state": value.get("state"),
                         "live": {key: live.get(value["taskId"], {}).get(key) for key in ("inFlight", "completed", "failed", "breaker",
                                                                                         "paused", "waitingFor", "lastJobAt")}
                         if value["taskId"] in live else None}
                        for value in oc.starters(item)]
            resources = []
            for resource in model["resources"][:MAX_RESOURCES]:
                found, deploy_time = endpoints_of(resource, properties)
                ids = []
                for endpoint in found:
                    key = endpoint_key(endpoint)
                    identifier = endpoint_id(key)
                    ids.append(identifier)
                    entry = endpoints.setdefault(identifier, {"id": identifier, "key": key, **endpoint, "deployments": [],
                                                              "resourceTypes": [], "teams": []})
                    if item["id"] not in entry["deployments"]:
                        entry["deployments"].append(item["id"])
                    if resource["type"] not in entry["resourceTypes"]:
                        entry["resourceTypes"].append(resource["type"])
                    if team not in entry["teams"]:
                        entry["teams"].append(team)
                resources.append({"id": resource["id"], "name": resource["name"], "type": resource["type"],
                                  "endpointIds": ids, "setAtDeployTime": deploy_time and not ids})
            plane_id = pc.plane_of(item)
            nodes_deployments.append({"id": item["id"], "application": item.get("application"), "environment": item.get("environment"),
                                      "packageId": item.get("packageId"), "teamId": team, "dataPlaneId": plane_id,
                                      "state": item.get("state"), "health": (item.get("healthReport") or {}).get("status"),
                                      "instances": sum(1 for value in item.get("instances") or [] if value.get("state") == "RUNNING"),
                                      "desiredInstances": item.get("desiredInstances"), "starters": starters, "resources": resources,
                                      "packageRead": bool(package)})
    for identifier, entry in endpoints.items():
        last = checks.get(identifier) or {}
        entry["check"] = last.get("last")
        entry["status"] = (last.get("last") or {}).get("status") or "UNCHECKED"
        entry["checkable"] = bool(entry.get("port"))
        entry.pop("teams", None)
    plane_ids = sorted({value["dataPlaneId"] for value in nodes_deployments})
    return {"time": pc.stamp(), "dataPlanes": [{"id": plane_id, "name": (planes.get(plane_id) or {}).get("name") or plane_id,
                                                 "status": (planes.get(plane_id) or {}).get("status")} for plane_id in plane_ids],
            "deployments": nodes_deployments, "endpoints": sorted(endpoints.values(), key=lambda value: value["key"]),
            "checksEnabled": SETTINGS.get("intervalSeconds", 0) > 0}


def endpoint_owners(deployments: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Endpoint id -> endpoint with owning deployment ids and teams (internal, unfiltered by caller)."""
    core = pc.core()
    packages = pc.package_index()
    output: dict[str, dict[str, Any]] = {}
    for item in deployments:
        team = item.get("teamId", core.TECHNOLOGY_TEAM_ID)
        package = packages.get((team, str(item.get("packageId"))))
        if not package:
            continue
        model = package_model(package)
        properties = _profile(model, item.get("environment"))
        for resource in model["resources"]:
            for endpoint in endpoints_of(resource, properties)[0]:
                key = endpoint_key(endpoint)
                entry = output.setdefault(endpoint_id(key), {"key": key, **endpoint, "deployments": set(), "teams": set(), "planes": set()})
                entry["deployments"].add(item["id"])
                entry["teams"].add(team)
                entry["planes"].add(pc.plane_of(item))
    return output


# --------------------------------------------------------------------- checks

def load_checks() -> dict[str, dict[str, Any]]:
    value = pc.load(CHECKS_FILE, {})
    return value if isinstance(value, dict) else {}


def _certificate_days(certificate: dict[str, Any]) -> tuple[str | None, float | None]:
    not_after = certificate.get("notAfter") if isinstance(certificate, dict) else None
    if not not_after:
        return None, None
    try:
        expires = datetime.fromtimestamp(ssl.cert_time_to_seconds(not_after), timezone.utc)
    except (ValueError, OverflowError):
        return None, None
    return expires.isoformat(), round((expires - pc.utcnow()).total_seconds() / 86400, 1)


def probe(endpoint: dict[str, Any], allow_loopback: bool) -> dict[str, Any]:
    """TCP (and TLS) reachability of one endpoint; never sends application data."""
    started = time.monotonic()
    result: dict[str, Any] = {"checkedAt": pc.utcnow().isoformat(), "status": "DOWN", "latencyMs": None, "error": None,
                              "address": None, "tls": None}
    host, port = endpoint["host"], endpoint.get("port")
    if not port:
        result.update(status="UNKNOWN", error="No port is known for this endpoint")
        return result
    timeout = float(SETTINGS["timeoutSeconds"])
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError, OSError) as error:
        result.update(error=f"DNS lookup failed: {getattr(error, 'strerror', None) or type(error).__name__}")
        return result
    addresses = list(dict.fromkeys(info[4][0] for info in infos))[:8]
    for address in addresses:
        if blocked_address(address):
            result.update(status="BLOCKED", error="Resolves to a link-local, multicast or reserved address; not contacted")
            return result
        try:
            if ipaddress.ip_address(address.split("%", 1)[0]).is_loopback and not allow_loopback:
                result.update(status="BLOCKED", error="Loopback endpoints can be checked by the Technology Team only")
                return result
        except ValueError:
            pass
    failure = "Connection failed"
    for address in addresses:
        try:
            with socket.create_connection((address, port), timeout=timeout) as connection:
                result.update(status="UP", address=address, latencyMs=round((time.monotonic() - started) * 1000, 1))
                if (endpoint.get("scheme") or "") in TLS_SCHEMES or (port in (443, 636, 993, 995, 465, 990) and endpoint.get("scheme") != "http"):
                    context = ssl.create_default_context()
                    tls: dict[str, Any] = {"verified": True}
                    try:
                        with context.wrap_socket(connection, server_hostname=host) as secured:
                            tls["version"] = secured.version()
                            tls["expiresAt"], tls["daysRemaining"] = _certificate_days(secured.getpeercert() or {})
                    except ssl.SSLCertVerificationError as error:
                        tls.update(verified=False, error=pc.text(getattr(error, "verify_message", None) or "Certificate verification failed", 200))
                        result["status"] = "DEGRADED"
                    except (ssl.SSLError, OSError) as error:
                        tls.update(verified=False, error=f"TLS handshake failed: {type(error).__name__}")
                        result["status"] = "DEGRADED"
                    result["tls"] = tls
                return result
        except socket.timeout:
            failure = f"Timed out after {timeout:g} s"
        except ConnectionRefusedError:
            failure = "Connection refused"
        except OSError as error:
            failure = f"Network error: {type(error).__name__}"
    result.update(error=failure, latencyMs=round((time.monotonic() - started) * 1000, 1))
    return result


def run_checks(targets: dict[str, dict[str, Any]], technology: bool) -> dict[str, dict[str, Any]]:
    """Probe endpoints in parallel (bounded), store the results with a bounded history."""
    items = list(targets.items())[:MAX_CHECK_BATCH]
    results: dict[str, dict[str, Any]] = {}
    if not items:
        return results

    def one(pair):
        identifier, endpoint = pair
        return identifier, probe(endpoint, technology)

    with ThreadPoolExecutor(max_workers=max(1, int(SETTINGS["workers"]))) as pool:
        for identifier, result in pool.map(one, items):
            results[identifier] = result
    with _CHECK_LOCK:
        stored = load_checks()
        for identifier, result in results.items():
            entry = stored.get(identifier) or {"history": []}
            entry["key"] = targets[identifier]["key"]
            entry["last"] = result
            entry["history"] = (entry.get("history") or [])[-(HISTORY - 1):] + [
                {key: result.get(key) for key in ("checkedAt", "status", "latencyMs", "error")}]
            stored[identifier] = entry
        if len(stored) > MAX_ENDPOINTS_TRACKED:
            ordered = sorted(stored.items(), key=lambda pair: (pair[1].get("last") or {}).get("checkedAt") or "")
            stored = dict(ordered[-MAX_ENDPOINTS_TRACKED:])
        pc.save(CHECKS_FILE, stored)
    return results


def background_checks() -> int:
    """Check every endpoint of running deployments (system initiated)."""
    deployments = [item for item in pc.deployments() if item.get("state") == "RUNNING"]
    owners = endpoint_owners(deployments)
    technology_team = pc.core().TECHNOLOGY_TEAM_ID
    by_policy: dict[bool, dict[str, dict[str, Any]]] = {True: {}, False: {}}
    for identifier, endpoint in owners.items():
        if endpoint.get("port"):
            by_policy[endpoint["teams"] <= {technology_team}][identifier] = endpoint
    count = 0
    for technology, targets in by_policy.items():
        for start in range(0, len(targets), MAX_CHECK_BATCH):
            chunk = dict(list(targets.items())[start:start + MAX_CHECK_BATCH])
            count += len(run_checks(chunk, technology))
    return count
