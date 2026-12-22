"""Log file limits of deployed applications: size of one file (MB) and files kept.

``install(app, core)`` registers:

* ``GET/PUT /api/app-logging/defaults`` - the Control Plane default, used by
  every deployment without its own limits (changed by the Technology Team);
* ``GET/PUT /api/deployments/{id}/logging`` - a deployment's own limits
  (``{"maxFileSizeMb": 25, "maxFiles": 10}``) or ``{"useDefault": true}``;
  changed by callers with write access to the deployment's team;
* an agent record hook: data-plane agents receive the effective limits as
  ``runtimeLogging`` with each deployment.

Limits are read when a worker instance starts, so a change applies at the next
start, restart or redeploy; running workers are not restarted. See
administrator/app/log_files.py for how workers obey them.
"""
from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request
from pydantic import BaseModel

from . import log_files
from . import prod_common as pc

SETTINGS_FILE = "app-logging.json"
APPLIES = "Applies when a worker instance next starts (start, restart or redeploy). Running workers keep their current limits."


class LogLimitsRequest(BaseModel):
    maxFileSizeMb: Any = None
    maxFiles: Any = None
    useDefault: bool = False


def builtin_defaults() -> dict[str, Any]:
    """10 MB x 5 files, or MINA_ADMIN_WORKER_LOG_MAX_MB (the earlier Control Plane-wide size) when set."""
    size: Any = log_files.DEFAULT_FILE_SIZE_MB
    try:
        configured = os.getenv("MINA_ADMIN_WORKER_LOG_MAX_MB", "").strip()
        if configured:
            size = log_files.validate(float(configured), 1)["maxFileSizeMb"]
    except ValueError:
        pass
    return {"maxFileSizeMb": size, "maxFiles": log_files.DEFAULT_FILES}


def defaults() -> dict[str, Any]:
    return log_files.normalize(pc.load(SETTINGS_FILE, {})) or builtin_defaults()


def effective(item: dict[str, Any]) -> dict[str, Any]:
    """Limits a worker of ``item`` starts with, and where they come from."""
    own = log_files.normalize(item.get("logging"))
    return {**own, "source": "deployment"} if own else {**defaults(), "source": "default"}


def checked(payload: LogLimitsRequest) -> dict[str, Any]:
    try:
        return log_files.validate(payload.maxFileSizeMb, payload.maxFiles)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None


def enforcement(item: dict[str, Any]) -> dict[str, str]:
    """How the limits reach this deployment's workers (shown in the console)."""
    core = pc.core()
    plane = pc.plane_of(item)
    if plane != "localhost":
        kind = next((value.get("type") for value in core.data_plane_inventory() if value.get("id") == plane), None)
        if kind == "kubernetes":
            return {"mode": "unsupported", "message": "Kubernetes workers log to the container output; the cluster's "
                                                      "kubelet log rotation applies, not these limits."}
        return {"mode": "agent", "message": "The data-plane agent applies these limits when it starts the workers "
                                            "(agents of this release or later)."}
    if (item.get("pythonSource") or {}).get("entrypoint") == "application/main.py":
        try:
            application = core.deployment_package_path(item) / "application"
        except Exception:  # noqa: BLE001 - package missing: report the fallback
            application = None
        if application is not None and log_files.engine_rotates(application):
            return {"mode": "engine", "message": "The application rotates its log file while it runs."}
    return {"mode": "restart", "message": "This application's engine does not rotate its own log (exported before "
                                          "this release, or a custom runtime command): the log is rotated when a "
                                          "worker starts. Re-export the application to enforce the size while it runs."}


def view(request: Request, item: dict[str, Any]) -> dict[str, Any]:
    identity = pc.caller(request)
    manager = identity.get("teamId") == pc.core().TECHNOLOGY_TEAM_ID or "Application Manager" in (identity.get("roles") or [])
    current = effective(item)
    return {"deploymentId": item["id"], "deployment": log_files.normalize(item.get("logging")), "default": defaults(),
            "effective": {key: current[key] for key in ("maxFileSizeMb", "maxFiles")}, "source": current["source"],
            "limits": log_files.LIMITS, "applies": APPLIES, "enforcement": enforcement(item),
            "canEdit": bool(manager and pc.can_write(identity, item)), "canEditDefault": pc.is_technology(identity)}


def agent_record(record: dict[str, Any]) -> None:
    """AGENT_RECORD_HOOKS: data-plane agents get the effective limits with the deployment."""
    current = effective(record)
    record["runtimeLogging"] = {"maxFileSizeMb": current["maxFileSizeMb"], "maxFiles": current["maxFiles"],
                                "maxBytes": log_files.max_bytes(current)}


def describe(settings: dict[str, Any] | None) -> str:
    return "Control Plane default" if not settings else f"{settings['maxFileSizeMb']} MB x {settings['maxFiles']} files"


def install(app: FastAPI, core: Any) -> None:
    pc.bind(core)
    router = APIRouter(prefix="/api", tags=["app-logging"])

    @router.get("/app-logging/defaults")
    def get_defaults(request: Request):
        identity = pc.caller(request)
        return {**defaults(), "limits": log_files.LIMITS, "applies": APPLIES, "canEdit": pc.is_technology(identity)}

    @router.put("/app-logging/defaults")
    def put_defaults(payload: LogLimitsRequest, request: Request):
        identity = pc.require_technology(request)
        if payload.useDefault:
            raise HTTPException(422, "Give maxFileSizeMb and maxFiles for the Control Plane default")
        value = checked(payload)
        with core.STATE_LOCK:
            previous = defaults()
            pc.save(SETTINGS_FILE, value)
        pc.audit("app-logging.defaults", "control-plane", f"{describe(previous)} -> {describe(value)}", identity=identity)
        return {**value, "limits": log_files.LIMITS, "applies": APPLIES, "canEdit": True}

    @router.get("/deployments/{deployment_id}/logging")
    def get_deployment_logging(deployment_id: str, request: Request):
        item = pc.deployment(deployment_id)
        if item is None:
            raise HTTPException(404, "Deployment not found")
        core.require_asset(request, item)
        return view(request, item)

    @router.put("/deployments/{deployment_id}/logging")
    def put_deployment_logging(deployment_id: str, payload: LogLimitsRequest, request: Request):
        core.require_application_manager(request)
        value = None if payload.useDefault else checked(payload)
        with core.STATE_LOCK:
            deployments = core.read_json(core.DEPLOYMENTS_FILE, [])
            item = next((entry for entry in deployments if entry.get("id") == deployment_id), None)
            if item is None:
                raise HTTPException(404, "Deployment not found")
            core.require_application_write(request, item)
            core.require_no_rollout(item)
            previous = log_files.normalize(item.get("logging"))
            if value is None:
                item.pop("logging", None)
            else:
                item["logging"] = value
            item["updatedAt"] = core.now()
            core.write_json(core.DEPLOYMENTS_FILE, deployments)
            caller = core.identity(request)
            team = item.get("teamId", core.TECHNOLOGY_TEAM_ID)
            detail = f"{describe(previous)} -> {describe(value)}"
            core.record_revision("deployment", deployment_id, "deployment.logging", {"logging": value},
                                 actor=caller["name"], team_id=team, detail=detail)
            core.audit("deployment.logging", deployment_id, detail=detail, actor=caller["name"], team_id=team)
            return view(request, item)

    app.include_router(router)
    hooks = getattr(core, "AGENT_RECORD_HOOKS", None)
    if hooks is not None and agent_record not in hooks:
        hooks.append(agent_record)
