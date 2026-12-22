"""Configuration drift: desired state in the Control Plane vs what the runtime reports.

Findings per deployment:

* ``configuration-pending`` – a saved configuration/profile is not yet running,
* ``instance-shortfall`` – fewer workers run than desired,
* ``agent-not-reporting`` – a remote deployment has no fresh agent report,
* ``stop-not-applied`` – desired STOPPED but the agent still reports running workers,
* ``failed`` – the deployment is FAILED.

``reconcile`` applies the matching Control Plane action (redeploy or restart)
with the caller's permissions; it is audited like any lifecycle action.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from . import notifications, rollouts
from . import prod_common as pc


# Deployment states with live workers: a saved configuration is applied to them by a redeploy.
ACTIVE_STATES = ("RUNNING", "DEGRADED", "STARTING")


def findings(item: dict[str, Any]) -> list[dict[str, Any]]:
    core = pc.core()
    output = []
    local = pc.plane_of(item) == "localhost"
    desired = int(item.get("desiredInstances") or 1)
    running = [worker for worker in item.get("instances") or [] if worker.get("state") == "RUNNING"]
    # A stopped application applies its saved configuration on its next start;
    # reconciling it here would start an application an operator stopped.
    if item.get("configurationPending") and item.get("state") in ACTIVE_STATES:
        output.append({"kind": "configuration-pending", "detail": "A saved configuration is not running yet", "reconcile": "redeploy"})
    if item.get("state") == "FAILED":
        output.append({"kind": "failed", "detail": pc.text(item.get("lastError") or "Deployment failed", 300), "reconcile": "start"})
    if item.get("state") == "RUNNING":
        if local and len(running) < desired:
            output.append({"kind": "instance-shortfall", "detail": f"{len(running)}/{desired} workers running", "reconcile": "restart"})
        if not local:
            health = core.deployment_health(item)
            if health.get("status") == "STALE":
                output.append({"kind": "agent-not-reporting", "detail": pc.text(health.get("message"), 300), "reconcile": "restart"})
            elif item.get("instances") and len(running) < desired:
                output.append({"kind": "instance-shortfall", "detail": f"{len(running)}/{desired} workers reported running", "reconcile": "restart"})
    if item.get("state") == "STOPPED" and not local and running:
        output.append({"kind": "stop-not-applied", "detail": f"Agent still reports {len(running)} running worker(s)", "reconcile": None})
    return output


def report(request: Request) -> list[dict[str, Any]]:
    output = []
    for item in pc.visible_deployments(request):
        found = findings(item)
        if found:
            output.append({"deploymentId": item["id"], "application": item.get("application"), "environment": item.get("environment"),
                           "dataPlaneId": pc.plane_of(item), "state": item.get("state"), "packageId": item.get("packageId"),
                           "findings": found})
    return output


def register(router: APIRouter) -> None:
    @router.get("/drift")
    def drift(request: Request):
        values = report(request)
        return {"checkedAt": pc.stamp(), "deployments": values, "count": len(values)}

    @router.post("/drift/{deployment_id}/reconcile")
    def reconcile(deployment_id: str, request: Request):
        core = pc.core()
        item = pc.deployment(deployment_id)
        if item is None:
            raise HTTPException(404, "Deployment not found")
        core.require_application_write(request, item)
        if rollouts.active_rollout_for(deployment_id):
            raise HTTPException(409, "A staged rollout manages this deployment; abort it before reconciling")
        actions = [finding["reconcile"] for finding in findings(item) if finding.get("reconcile")]
        if not actions:
            return {"deploymentId": deployment_id, "action": None, "detail": "No reconcilable drift"}
        action = "redeploy" if "redeploy" in actions else "start" if "start" in actions else "restart"
        if action == "redeploy":
            # configuration-pending is only reported for ACTIVE_STATES; a lifecycle
            # start would be refused there (and would not apply the configuration).
            core.update_deployment_configuration(deployment_id, core.DeploymentConfigurationRequest(redeploy=True), request)
        else:
            core.lifecycle(deployment_id, "start" if item.get("state") != "RUNNING" else "restart", request)
        pc.audit("drift.reconcile", deployment_id, action, identity=pc.caller(request), team_id=item.get("teamId"))
        remaining = findings(pc.deployment(deployment_id) or {})
        notifications.notify("drift", f"Drift reconciled: {item.get('application') or deployment_id}", severity="info",
                             text=f"{action} applied by {pc.caller(request).get('name')}; {len(remaining)} finding(s) remain.",
                             fields={"Deployment": deployment_id, "Environment": item.get("environment"),
                                     "Machine": pc.plane_of(item)})
        return {"deploymentId": deployment_id, "action": action, "remaining": remaining}
