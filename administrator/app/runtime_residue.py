"""Runtime residue: workers, threads and records left behind after a stop or undeploy.

A stopped or undeployed application should leave nothing running. The
Control Plane keeps its own record consistent - a report from an agent that
contradicts a stop is ignored so it cannot undo the stop - but until now those
contradicting reports were thrown away, so a data plane that failed to stop a
worker (a hung thread that ignores the drain signal, a process the agent lost
track of) stayed invisible. This module records them and checks local workers
directly:

* ``stop-not-applied`` - the deployment is STOPPED or UNDEPLOYED but its data
  plane still reports running workers. Action: force stop (the agent kills the
  process tree instead of draining it).
* ``previous-generation`` - a RUNNING deployment was restarted or upgraded but
  the data plane still reports workers of the previous runtime generation.
  Action: restart.
* ``unknown-deployment`` - a data plane reports workers for a deployment the
  Control Plane no longer has (deleted). Agents stop unlisted workers on their
  own; one that keeps reporting is outdated or stuck. Action: dismiss.
* ``local-workers-alive`` - a localhost deployment is not RUNNING, yet one of
  its worker processes is still alive. Action: force stop.
* ``stale-instance-records`` - a deployment that is not running still lists
  workers as RUNNING although none is alive. Action: clear the records.
* ``stop-unconfirmed`` - a remote stop was requested a while ago and the data
  plane has not confirmed it (machine offline or silent). Action: force stop.

Contradicting reports are kept in memory only (the agents repeat them every
few seconds) and must persist for ``MINA_ADMIN_RESIDUE_GRACE_SECONDS`` (default
120) before they count, so the normal stop drain never shows up as residue.
"""
from __future__ import annotations

import threading
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import change_control
from . import prod_common as pc

LOCK = threading.Lock()
OBSERVED: dict[tuple[str, str], dict[str, Any]] = {}  # (plane, deployment) -> last contradicting report
MAX_OBSERVED = 5000
LIVE_STATES = {"RUNNING", "STARTING", "PENDING", "RESTART_PENDING"}
SETTINGS = {"graceSeconds": 120}


class ActionRequest(BaseModel):
    comment: str = Field(default="", max_length=1000)


def grace_seconds() -> int:
    return int(SETTINGS["graceSeconds"])


def expiry_seconds() -> int:
    """Observations older than this no longer describe the data plane."""
    return max(grace_seconds() * 2, int(getattr(pc.core(), "AGENT_HEALTH_STALE_SECONDS", 180)))


def _running_workers(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [worker for worker in payload.get("instances") or [] if isinstance(worker, dict) and worker.get("state") in LIVE_STATES]


def on_report(plane_id: str, deployment_id: str, item: dict[str, Any] | None, payload: dict[str, Any], accepted: bool) -> None:
    """main.AGENT_REPORT_HOOKS entry (STATE_LOCK held): remember reports that contradict the stored state."""
    key = (str(plane_id), str(deployment_id))
    if accepted:
        if OBSERVED:
            with LOCK:
                OBSERVED.pop(key, None)
        return
    workers = _running_workers(payload)
    reported_state = str(payload.get("state") or "")
    if not workers and reported_state != "RUNNING":
        with LOCK:
            OBSERVED.pop(key, None)  # e.g. a late STOPPED/UNDEPLOYED confirmation; nothing is running
        return
    if item is None:
        reason = "unknown-deployment"
    elif item.get("state") in {"STOPPED", "UNDEPLOYED"}:
        reason = "stop-not-applied"
    else:
        reason = "previous-generation"
    now = time.time()
    with LOCK:
        entry = OBSERVED.get(key)
        if entry is None or entry.get("reason") != reason:
            if len(OBSERVED) >= MAX_OBSERVED:
                oldest = min(OBSERVED, key=lambda value: OBSERVED[value]["lastSeen"])
                OBSERVED.pop(oldest, None)
            entry = {"reason": reason, "firstSeen": now, "reports": 0}
            OBSERVED[key] = entry
        entry.update(lastSeen=now, reports=entry["reports"] + 1, reportedState=reported_state[:40],
                     workers=[{"id": str(worker.get("id"))[:160], "state": worker.get("state"),
                               **({"pid": worker["pid"]} if isinstance(worker.get("pid"), int) else {})} for worker in workers[:20]],
                     storedState=(item or {}).get("state"), teamId=(item or {}).get("teamId"),
                     application=(item or {}).get("application"), environment=(item or {}).get("environment"))


def observations() -> dict[tuple[str, str], dict[str, Any]]:
    cutoff = time.time() - expiry_seconds()
    with LOCK:
        for key in [key for key, value in OBSERVED.items() if value["lastSeen"] < cutoff]:
            OBSERVED.pop(key, None)
        return {key: dict(value) for key, value in OBSERVED.items()}


def _iso(seconds: float) -> str:
    from datetime import datetime, timezone
    return pc.stamp(datetime.fromtimestamp(seconds, timezone.utc))


def _finding(kind: str, severity: str, detail: str, action: str | None, item: dict[str, Any] | None, **extra: Any) -> dict[str, Any]:
    return {"kind": kind, "severity": severity, "detail": detail, "action": action,
            "deploymentId": (item or {}).get("id") or extra.pop("deploymentId", None),
            "application": (item or {}).get("application") or extra.pop("application", None),
            "environment": (item or {}).get("environment") or extra.pop("environment", None),
            "dataPlaneId": pc.plane_of(item) if item else extra.pop("dataPlaneId", None),
            "state": (item or {}).get("state"), "teamId": (item or {}).get("teamId") or extra.pop("teamId", None), **extra}


def findings() -> list[dict[str, Any]]:
    """Every residue finding (unscoped; callers filter by team)."""
    core = pc.core()
    records = core.read_json(core.DEPLOYMENTS_FILE, [])
    by_id = {item.get("id"): item for item in records}
    output: list[dict[str, Any]] = []
    now = time.time()
    grace = grace_seconds()
    for (plane_id, deployment_id), seen in observations().items():
        if now - seen["firstSeen"] < grace:
            continue
        item = by_id.get(deployment_id)
        if item is not None and pc.plane_of(item) != plane_id:
            item = None
        count = len(seen.get("workers") or [])
        since = _iso(seen["firstSeen"])
        common = {"reportedState": seen.get("reportedState"), "workers": seen.get("workers") or [], "since": since,
                  "lastReportAt": _iso(seen["lastSeen"]), "reports": seen.get("reports")}
        if seen["reason"] == "unknown-deployment" or item is None:
            output.append(_finding("unknown-deployment", "warning",
                                   f"Data plane {plane_id} still reports {count} running worker(s) for a deployment the Control "
                                   "Plane no longer has. Agents stop unlisted workers themselves; update or restart the agent if this persists.",
                                   "dismiss", None, deploymentId=deployment_id, dataPlaneId=plane_id,
                                   application=seen.get("application"), environment=seen.get("environment"),
                                   teamId=seen.get("teamId"), **common))
        elif item.get("state") in {"STOPPED", "UNDEPLOYED"}:
            output.append(_finding("stop-not-applied", "critical",
                                   f"The deployment is {item.get('state')} but data plane {plane_id} still reports {count} running "
                                   f"worker(s) (reported state {seen.get('reportedState') or 'n/a'}) since {since}.",
                                   "force-stop", item, forceStopRequested=bool(item.get("forceStop")), **common))
        elif item.get("state") == "RUNNING":
            output.append(_finding("previous-generation", "warning",
                                   f"Data plane {plane_id} still reports {count} worker(s) of a previous runtime generation since {since}.",
                                   "restart", item, **common))
    reported = {key[1] for key in observations()}
    for item in records:
        state = item.get("state")
        if state == "RUNNING":
            continue
        listed = [worker for worker in item.get("instances") or [] if isinstance(worker, dict)]
        if pc.plane_of(item) == "localhost":
            alive = [worker for worker in listed if core.instance_running(worker)]
            if alive:
                output.append(_finding("local-workers-alive", "critical",
                                       f"The deployment is {state} but {len(alive)} local worker process(es) are still alive: "
                                       f"{', '.join(str(worker.get('id')) for worker in alive[:5])}.",
                                       "force-stop", item, workers=[{"id": worker.get("id"), "pid": worker.get("pid")} for worker in alive[:20]]))
                continue
            stale = [worker for worker in listed if worker.get("state") in LIVE_STATES]
            if stale:
                output.append(_finding("stale-instance-records", "info",
                                       f"{len(stale)} worker record(s) still say RUNNING although no process is alive.",
                                       "clear", item, workers=[{"id": worker.get("id")} for worker in stale[:20]]))
            continue
        stale = [worker for worker in listed if worker.get("state") in LIVE_STATES]
        settled = (pc.age_seconds(item.get("updatedAt")) or 0) >= grace  # the agent confirms a stop on its next poll
        if stale and settled and item["id"] not in reported:
            output.append(_finding("stale-instance-records", "info",
                                   f"{len(stale)} worker record(s) still say RUNNING; the data plane no longer reports them.",
                                   "clear", item, workers=[{"id": worker.get("id")} for worker in stale[:20]]))
        if state == "STOPPED" and item["id"] not in reported and str(item.get("message") or "").startswith(("Stop requested", "Force stop requested")):
            age = pc.age_seconds(item.get("updatedAt"))
            if age is not None and age >= max(grace, 300):
                planes = {plane["id"]: plane for plane in core.data_plane_inventory()}
                plane = planes.get(pc.plane_of(item)) or {}
                output.append(_finding("stop-unconfirmed", "warning",
                                       f"The stop was requested {int(age // 60)} min ago and data plane {pc.plane_of(item)} "
                                       f"({plane.get('status', 'UNKNOWN')}) has not confirmed it.",
                                       "force-stop", item, planeStatus=plane.get("status"),
                                       forceStopRequested=bool(item.get("forceStop"))))
    order = {"critical": 0, "warning": 1, "info": 2}
    return sorted(output, key=lambda value: (order.get(value["severity"], 3), str(value.get("application") or "")))


def count_for(deployment_id: str) -> int:
    return sum(1 for value in findings() if value.get("deploymentId") == deployment_id and value["severity"] != "info")


def visible_findings(identity: dict[str, Any]) -> list[dict[str, Any]]:
    values = findings()
    if pc.is_technology(identity):
        return values
    return [value for value in values if value.get("teamId") == identity.get("teamId")]


# ------------------------------------------------------------------ actions

def force_stop(deployment_id: str, identity: dict[str, Any], request: Request, comment: str) -> dict[str, Any]:
    core = pc.core()
    with core.STATE_LOCK:
        deployments = core.read_json(core.DEPLOYMENTS_FILE, [])
        item = next((value for value in deployments if value.get("id") == deployment_id), None)
        if item is None:
            raise HTTPException(404, "Deployment not found")
        core.require_application_write(request, item)
        if item.get("state") == "RUNNING":
            raise HTTPException(409, "The deployment is RUNNING; use Stop or Kill on the deployment instead")
        if pc.plane_of(item) == "localhost":
            core.terminate_instances(item, force=True)
            alive = [worker.get("id") for worker in item.get("instances") or [] if isinstance(worker, dict) and core.instance_running(worker)]
            detail = (f"{len(alive)} local worker(s) did not exit: {', '.join(map(str, alive[:5]))}" if alive
                      else "Local workers killed")
            item.update(updatedAt=core.now(), message=f"Force stop: {detail}")
        else:
            item["forceStop"] = True
            detail = "Force stop requested; the agent kills the workers on its next poll"
            item.update(updatedAt=core.now(), message=f"Force stop requested by {identity.get('name')}; awaiting the remote data-plane agent")
        core.write_json(core.DEPLOYMENTS_FILE, deployments)
    pc.audit("runtime-residue.force-stop", deployment_id, f"{detail}. {comment}".strip(), identity=identity, team_id=item.get("teamId"))
    return {"deploymentId": deployment_id, "action": "force-stop", "detail": detail}


def clear_records(deployment_id: str, identity: dict[str, Any], request: Request, comment: str) -> dict[str, Any]:
    core = pc.core()
    with core.STATE_LOCK:
        deployments = core.read_json(core.DEPLOYMENTS_FILE, [])
        item = next((value for value in deployments if value.get("id") == deployment_id), None)
        if item is None:
            raise HTTPException(404, "Deployment not found")
        core.require_application_write(request, item)
        if item.get("state") == "RUNNING":
            raise HTTPException(409, "The deployment is RUNNING; its worker records are live")
        local = pc.plane_of(item) == "localhost"
        cleared = 0
        for worker in item.get("instances") or []:
            if not isinstance(worker, dict) or worker.get("state") not in LIVE_STATES:
                continue
            if local and core.instance_running(worker):
                raise HTTPException(409, f"Worker {worker.get('id')} is still alive; force stop it first")
            worker.update(state="STOPPED", stoppedAt=core.now())
            cleared += 1
        item["updatedAt"] = core.now()
        core.write_json(core.DEPLOYMENTS_FILE, deployments)
    pc.audit("runtime-residue.clear", deployment_id, f"{cleared} stale worker record(s) cleared. {comment}".strip(),
             identity=identity, team_id=item.get("teamId"))
    return {"deploymentId": deployment_id, "action": "clear", "cleared": cleared}


def dismiss(deployment_id: str, identity: dict[str, Any]) -> dict[str, Any]:
    with LOCK:
        keys = [key for key, value in OBSERVED.items() if key[1] == deployment_id
                and (pc.is_technology(identity) or value.get("teamId") == identity.get("teamId"))]
        for key in keys:
            OBSERVED.pop(key, None)
    if not keys:
        raise HTTPException(404, "No residue observation for this deployment")
    pc.audit("runtime-residue.dismiss", deployment_id, f"{len(keys)} observation(s)", identity=identity)
    return {"deploymentId": deployment_id, "action": "dismiss", "dismissed": len(keys)}


def register(router: APIRouter) -> None:
    @router.get("/runtime-residue")
    def list_residue(request: Request):
        identity = pc.caller(request)
        values = visible_findings(identity)
        return {"checkedAt": pc.stamp(), "graceSeconds": grace_seconds(), "count": len(values),
                "critical": sum(value["severity"] == "critical" for value in values), "findings": values}

    @router.post("/runtime-residue/{deployment_id}/force-stop")
    def force_stop_route(deployment_id: str, request: Request, payload: ActionRequest | None = None):
        identity = pc.require_manager(request)
        return force_stop(deployment_id, identity, request, (payload or ActionRequest()).comment)

    @router.post("/runtime-residue/{deployment_id}/clear")
    def clear_route(deployment_id: str, request: Request, payload: ActionRequest | None = None):
        identity = pc.require_manager(request)
        return clear_records(deployment_id, identity, request, (payload or ActionRequest()).comment)

    @router.post("/runtime-residue/{deployment_id}/dismiss")
    def dismiss_route(deployment_id: str, request: Request):
        identity = pc.require_manager(request)
        return dismiss(deployment_id, identity)

    @router.post("/runtime-residue/{deployment_id}/restart")
    def restart_route(deployment_id: str, request: Request):
        identity = pc.require_manager(request)
        item = pc.deployment(deployment_id)
        if item is None:
            raise HTTPException(404, "Deployment not found")
        pc.core().require_application_write(request, item)
        if item.get("state") != "RUNNING":
            raise HTTPException(409, "Only RUNNING deployments are restarted to replace a previous generation")
        frozen = change_control.any_freeze(item)
        if frozen:
            raise HTTPException(423, f"Change freeze '{frozen.get('name')}' is active until {frozen.get('until')}")
        pc.core().lifecycle(deployment_id, "restart", request)
        pc.audit("runtime-residue.restart", deployment_id, "Restarted to replace previous-generation workers", identity=identity,
                 team_id=item.get("teamId"))
        return {"deploymentId": deployment_id, "action": "restart"}
