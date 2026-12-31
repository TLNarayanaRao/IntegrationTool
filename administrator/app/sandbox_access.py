"""Sandbox deployments without sign-in.

The Admin can open one space (a machine and a namespace) as the Sandbox. Studio
users then deploy to it without a directory account or an access key. The bypass
is off by default and stays small on purpose:

* only the routes under ``/api/sandbox`` skip sign-in, never the normal API;
* a package must be built for the ``sandbox`` environment and nothing else, so
  a dev, qa, pre or prod package is refused;
* the machine, namespace and team come from the Admin's setting, never from the
  caller;
* callers must connect from an allowed network;
* every deployment is audited with the address it came from.

DEV, QA, PRE and PROD are deployed by the Git Actions workflows, which sign in
with a service account (see governance.py and CICD/README.md).
"""
from __future__ import annotations

import ipaddress
import json
import re
import threading
from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, FastAPI, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from . import prod_common as pc

ENVIRONMENT = "sandbox"
SETTINGS_FILE = "sandbox-access.json"
PREFIX = "/api/sandbox"
# Browsers send this header across sites only after a CORS preflight, which the
# Control Plane refuses, so a web page cannot deploy through a visitor's network.
HEADER = "x-mina-sandbox"
PRIVATE_NETWORKS = ["10.0.0.0/8", "127.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fc00::/7"]
DEFAULTS: dict[str, Any] = {"enabled": False, "name": "Sandbox", "dataPlaneId": "", "namespace": "sandbox", "teamId": "",
                            "maxInstances": 2, "maxApplications": 50, "allowedNetworks": PRIVATE_NETWORKS,
                            "acceptSharedMachine": False}
OFF = "Sandbox deployments are turned off. The Admin turns them on in Control Plane > Access control > Sandbox deployments."
SHARED_MACHINE = ("The Control Plane's own machine runs applications as the Control Plane user, so Sandbox code could read its data. "
                  "Choose a separate machine, or accept the risk for this machine")
_DEPLOY_LOCK = threading.Lock()


class SandboxSettings(BaseModel):
    enabled: bool
    name: str = Field(default="Sandbox", min_length=1, max_length=80)
    dataPlaneId: str = Field(default="", max_length=160)
    namespace: str = Field(default="sandbox", pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,62}$")
    teamId: str = Field(default="", max_length=160)
    maxInstances: int = Field(default=2, ge=1, le=20)
    maxApplications: int = Field(default=50, ge=1, le=500)
    allowedNetworks: list[str] = Field(default_factory=lambda: list(PRIVATE_NETWORKS), max_length=50)
    acceptSharedMachine: bool = False


class SandboxDeployment(BaseModel):
    instances: int = Field(default=1, ge=1, le=100)
    secrets: dict[str, str] = Field(default_factory=dict, max_length=500)
    start: bool = True


def settings() -> dict[str, Any]:
    stored = pc.load(SETTINGS_FILE, {})
    value = {**DEFAULTS, **(stored if isinstance(stored, dict) else {})}
    value["teamId"] = value["teamId"] or pc.core().TECHNOLOGY_TEAM_ID
    return value


def covers(path: str) -> bool:
    """The only paths that may be used without a credential."""
    return path == PREFIX or path.startswith(PREFIX + "/")


def allowed_address(address: str | None, networks: list[str]) -> bool:
    if not networks:
        return True
    try:
        caller = ipaddress.ip_address(address or "")
        mapped = getattr(caller, "ipv4_mapped", None)
        return any((mapped or caller) in ipaddress.ip_network(value, strict=False) for value in networks)
    except ValueError:
        return False


def refusal(request: Request) -> JSONResponse | None:
    """Checked by the authentication middleware before a body is read."""
    value = settings()
    if not value["enabled"]:
        if request.method == "GET" and request.url.path == PREFIX:
            return JSONResponse({"enabled": False, "detail": OFF})
        return JSONResponse({"detail": OFF}, 403)
    if not allowed_address(request.client.host if request.client else None, value["allowedNetworks"]):
        return JSONResponse({"detail": "Sandbox deployments are not allowed from this network address"}, 403)
    if request.method in {"GET", "HEAD"}:
        return None
    if request.headers.get(HEADER) != "1":
        return JSONResponse({"detail": "Sandbox deployments need the X-MINA-Sandbox header"}, 403)
    length = request.headers.get("content-length", "")
    if not length.isdecimal():
        return JSONResponse({"detail": "Content-Length is required"}, 411)
    limit = pc.core().MAX_PACKAGE_BYTES
    if int(length) > limit + 2 * 1024 * 1024:  # room for the form fields around the package
        return JSONResponse({"detail": f"Package exceeds {limit // 1024 // 1024} MB"}, 413)
    return None


def sandbox_request(value: dict[str, Any]) -> Any:
    """The identity Sandbox work runs with: an application manager of the Sandbox team."""
    team = pc.core().team_record(value["teamId"])
    return pc.service_request({"principalId": "sandbox", "name": "Sandbox (no sign-in)", "teamId": team["id"],
                               "teamKind": team.get("kind"), "controlPlaneAccess": False, "roles": ["Application Manager"]})


def sandbox_plane(value: dict[str, Any]) -> dict[str, Any] | None:
    return next((item for item in pc.core().data_plane_inventory() if item.get("id") == value["dataPlaneId"]), None)


def problem(value: dict[str, Any]) -> str:
    """Why the configured space cannot take a deployment now ('' when it can)."""
    plane = sandbox_plane(value)
    if plane is None:
        return "The Sandbox machine is no longer registered"
    if value["dataPlaneId"] == "localhost" and not value["acceptSharedMachine"]:
        return SHARED_MACHINE
    try:
        pc.core().runtime_placement(value["teamId"], plane, value["namespace"], None)
        pc.core().check_machine_capacity(plane, ENVIRONMENT, 0)
    except HTTPException as error:
        return str(error.detail)
    return ""


def is_sandbox(item: dict[str, Any]) -> bool:
    return item.get("sandbox") is True and item.get("environment") == ENVIRONMENT


def sandbox_deployments() -> list[dict[str, Any]]:
    return [item for item in pc.deployments() if is_sandbox(item)]


def public_deployment(item: dict[str, Any]) -> dict[str, Any]:
    output = {key: item.get(key) for key in ("id", "application", "packageId", "environment", "state", "namespace", "dataPlaneId",
                                             "desiredInstances", "createdAt", "updatedAt", "message", "lastError")}
    output["health"] = pc.core().deployment_health(item)
    return output


def info() -> dict[str, Any]:
    value = settings()
    plane = sandbox_plane(value) or {}
    return {"enabled": True, "name": value["name"], "environment": ENVIRONMENT, "dataPlaneId": value["dataPlaneId"],
            "dataPlaneName": plane.get("name") or value["dataPlaneId"], "status": plane.get("status") or "UNKNOWN",
            "namespace": value["namespace"], "target": "cloud" if plane.get("type") == "kubernetes" else "on-prem",
            "maxInstances": value["maxInstances"], "problem": problem(value)}


# ---------------------------------------------------------------------- deploy

def application_key(record: dict[str, Any]) -> str:
    return str(record.get("applicationId") or record.get("applicationName") or record.get("artifact") or "").casefold()


def retire(item: dict[str, Any], request: Any) -> None:
    """Stop and remove the Sandbox deployment a new one replaces, and its package."""
    core = pc.core()
    if item.get("state") == "RUNNING":
        core.lifecycle(item["id"], "stop", request)
    core.lifecycle(item["id"], "undeploy", request)
    core.delete_application(item["id"], request)
    drop_package(item.get("packageId"), request)


def drop_package(package_id: str | None, request: Any) -> None:
    artifact, _, version = str(package_id or "").rpartition(":")
    if not artifact:
        return
    try:
        pc.core().delete_package(artifact, version, request)
    except HTTPException:
        pass  # still used elsewhere, or already gone; package retention cleans it up


def update_record(deployment_id: str, change: dict[str, Any]) -> None:
    core = pc.core()
    with core.STATE_LOCK:
        values = core.read_json(core.DEPLOYMENTS_FILE, [])
        for item in values:
            if item.get("id") == deployment_id:
                item.update(change)
        core.write_json(core.DEPLOYMENTS_FILE, values)


def deploy(body: bytes, filename: str, options: SandboxDeployment, address: str) -> dict[str, Any]:
    core = pc.core()
    value = settings()
    reason = problem(value)
    if reason:
        raise HTTPException(409, reason)
    if options.instances > value["maxInstances"]:
        raise HTTPException(422, f"The Sandbox allows at most {value['maxInstances']} instance(s) per application")
    if filename.lower().endswith(".ifpkg"):
        raise HTTPException(400, "Unsupported deployment package. Export the project as .mpkg.")
    try:
        manifest, _ = core.inspect_archive(body)
    except Exception as error:
        raise HTTPException(400, f"Invalid MINA deployment package: {error}") from error
    if manifest["environments"] != [ENVIRONMENT]:
        raise HTTPException(422, "Only packages built for the Sandbox can be deployed here. "
                                 "Use the Git Actions workflow for dev, qa, pre and prod")
    if value["dataPlaneId"] == "localhost" and options.start:
        # Checked now: a version that cannot start here must not replace the running one.
        try:
            core.require_local_runtime({**manifest, "machine": "localhost"})
        except HTTPException as error:
            raise HTTPException(409, "The Sandbox machine has no MINA runtime for this archive format. Choose Engine Python archive "
                                     "(.pympkg), or ask the Admin to set MINA_ADMIN_RUNTIME_COMMAND") from error
    request = sandbox_request(value)
    with _DEPLOY_LOCK:
        active = sandbox_deployments()
        previous = [item for item in active if application_key(item) == application_key(manifest)]
        if not previous and len({application_key(item) for item in active}) >= value["maxApplications"]:
            raise HTTPException(409, f"The Sandbox already runs {value['maxApplications']} applications. "
                                     "Ask the Admin to remove unused ones")
        package = core.store_uploaded_package(request, SimpleNamespace(filename=filename), body, value["teamId"], False)
        try:
            created = core.create_deployment(core.DeploymentRequest(
                packageId=package["packageId"], teamId=value["teamId"], environment=ENVIRONMENT, dataPlaneId=value["dataPlaneId"],
                namespace=value["namespace"], instances=options.instances, secrets=options.secrets), request)
        except Exception:
            drop_package(package["packageId"], request)
            raise
        update_record(created["id"], {"sandbox": True, "requestedFrom": pc.text(address, 80)})
        # The new version is accepted, so the one it replaces can go. Its ports
        # and name are free before the new workers start.
        try:
            for item in previous:
                retire(item, request)
        except Exception:
            update_record(created["id"], {"sandbox": False})
            core.lifecycle(created["id"], "undeploy", request)
            core.delete_application(created["id"], request)
            drop_package(package["packageId"], request)
            raise
        if previous:
            update_record(created["id"], {"application": previous[0]["application"]})
        pc.audit("sandbox.deploy", created["id"], f"{package['packageId']} from {address} on {value['dataPlaneId']}/{value['namespace']}",
                 identity=request.state.identity)
        if options.start:
            core.lifecycle(created["id"], "start", request)
    return {"packageId": package["packageId"], "replaced": len(previous),
            "deployment": public_deployment(pc.deployment(created["id"]) or created)}


# -------------------------------------------------------------------- settings

def provision(value: dict[str, Any], request: Request) -> None:
    """Register the namespace, its runtime capability and the team's right to use it."""
    core = pc.core()
    machines = core.read_json(core.MACHINES_FILE, [])
    machine = next((item for item in machines if item.get("id") == value["dataPlaneId"]), None)
    if machine is None:
        raise HTTPException(422, "Choose the machine for Sandbox deployments")
    if machine.get("environments") and ENVIRONMENT not in machine["environments"]:
        raise HTTPException(409, f"{machine.get('name') or machine['id']} accepts only {', '.join(machine['environments'])}. "
                                 f"Add {ENVIRONMENT} to its environments first")
    team = core.team_record(value["teamId"])
    wanted = {"dataPlaneId": value["dataPlaneId"], "namespace": value["namespace"]}
    if value["namespace"] not in (machine.get("namespaces") or ["default"]):
        machine["namespaces"] = [*(machine.get("namespaces") or ["default"]), value["namespace"]]
        machine["updatedAt"] = core.now()
        core.write_json(core.MACHINES_FILE, machines)
        pc.audit("data-plane.update", value["dataPlaneId"], f"namespace {value['namespace']} added for the Sandbox",
                 identity=pc.caller(request))
    if not core.team_can_use_namespace(team["id"], value["dataPlaneId"], value["namespace"]):
        scopes = team.get("namespaceScopes") or []
        granted = core.validate_team_scopes(team["id"], [*scopes, wanted], scopes)
        teams = core.read_json(core.TEAMS_FILE, [])
        next(item for item in teams if item.get("id") == team["id"]).update(namespaceScopes=granted, updatedAt=core.now())
        core.write_json(core.TEAMS_FILE, teams)
        pc.audit("team.update", team["id"], f"Sandbox namespace {value['dataPlaneId']}/{value['namespace']} assigned",
                 identity=pc.caller(request), team_id=team["id"])
    capabilities = core.read_json(core.CAPABILITIES_FILE, [])
    if not any(item.get("type") == "integration-runtime" and item.get("dataPlaneId") == value["dataPlaneId"]
               and item.get("namespace") == value["namespace"] for item in capabilities):
        core.provision_capability(core.CapabilityRequest(name="Sandbox Runtime", **wanted), request)


def admin_view() -> dict[str, Any]:
    core = pc.core()
    value = settings()
    return {**value, "environment": ENVIRONMENT, "problem": problem(value) if value["enabled"] else "",
            "applications": len({application_key(item) for item in sandbox_deployments()}),
            "machines": [{"id": item["id"], "name": item.get("name") or item["id"], "status": item.get("status")}
                         for item in core.data_plane_inventory()],
            "teams": [{"id": item["id"], "name": item.get("name") or item["id"]}
                      for item in core.read_json(core.TEAMS_FILE, []) if item.get("status") == "ACTIVE"]}


def install(app: FastAPI, module: Any) -> None:
    pc.bind(module)
    router = APIRouter(prefix="/api", tags=["sandbox"])

    @router.get("/sandbox-access")
    def get_settings(request: Request):
        pc.require_technology(request)
        return admin_view()

    @router.put("/sandbox-access")
    def put_settings(payload: SandboxSettings, request: Request):
        identity = pc.require_technology(request)
        if identity.get("serviceAccountId"):
            raise HTTPException(403, "A service account cannot change who may deploy without signing in")
        from .governance import checked_networks
        value = {**payload.model_dump(), "name": payload.name.strip() or "Sandbox",
                 "allowedNetworks": checked_networks([item for item in payload.allowedNetworks if str(item).strip()]),
                 "teamId": payload.teamId or module.TECHNOLOGY_TEAM_ID, "updatedAt": pc.stamp(),
                 "updatedBy": identity.get("name")}
        if re.search(r"(?<![a-z])(dev|qa|pre|prd|prod|production)(?![a-z])", value["namespace"].casefold()):
            raise HTTPException(422, "Choose a namespace that is only for the Sandbox")
        with module.STATE_LOCK:
            if value["enabled"]:
                if value["dataPlaneId"] == "localhost" and not value["acceptSharedMachine"]:
                    raise HTTPException(422, SHARED_MACHINE)
                provision(value, request)
            pc.save(SETTINGS_FILE, value)
        pc.audit("sandbox.access", value["dataPlaneId"] or "sandbox",
                 f"{'on' if value['enabled'] else 'off'}: {value['dataPlaneId'] or '-'}/{value['namespace']} team={value['teamId']} "
                 f"networks={', '.join(value['allowedNetworks']) or 'any'}", identity=identity)
        return admin_view()

    # The routes below need no credential; refusal() has already checked the caller.
    @router.get("/sandbox")
    def sandbox_info():
        return info()

    @router.get("/sandbox/deployments")
    def list_sandbox():
        return [public_deployment(item) for item in sandbox_deployments()]

    @router.get("/sandbox/deployments/{deployment_id}")
    def get_sandbox(deployment_id: str):
        item = next((value for value in sandbox_deployments() if value["id"] == deployment_id), None)
        if item is None:
            raise HTTPException(404, "Sandbox deployment not found")
        return public_deployment(item)

    @router.post("/sandbox/deployments")
    async def create_sandbox(request: Request, file: UploadFile = File(...), options: str = Form("{}", max_length=1024 * 1024)):
        try:
            chosen = SandboxDeployment.model_validate(json.loads(options))
        except (ValueError, ValidationError):  # never echo the text: it holds secrets
            raise HTTPException(422, "Invalid Sandbox deployment options") from None
        body = await file.read(module.MAX_PACKAGE_BYTES + 1)
        if len(body) > module.MAX_PACKAGE_BYTES:
            raise HTTPException(413, f"Package exceeds {module.MAX_PACKAGE_BYTES // 1024 // 1024} MB")
        address = request.client.host if request.client else "unknown"
        return await run_in_threadpool(deploy, body, file.filename or "deployment.mpkg", chosen, address)

    app.include_router(router)
