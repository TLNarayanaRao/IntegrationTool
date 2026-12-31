"""Dependency map and change impact (blast radius).

``GET /api/reliability/dependencies`` lists the external endpoints (databases,
brokers, HTTP services, file servers - from the deployed packages' shared
resources, see insight_topology) with every deployment that uses them, so
shared dependencies are visible: when one endpoint is down, which
applications break.

``POST /api/reliability/impact`` answers "what is affected if I change or lose
this?" for a deployment (deploy, stop, undeploy), a package version about to
be released to an environment, an endpoint outage or a data-plane outage
(Technology Team). It reports the deployments involved, the endpoints they
share with other applications, the other deployments on the same machine,
attached SLOs and their budget, firing alerts, status-page components, API
consumers with active keys, freezes, and the on-call policy that would page,
with a LOW / MEDIUM / HIGH risk and the reasons. It is read-only and sends
nothing to the endpoints.

Delivery teams see their own deployments by name; deployments of other teams
that share an endpoint are counted, not named.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import alert_rules, change_control, insight_topology, maintenance, slo
from . import prod_common as pc

PRODUCTION_HINTS = ("prod", "production", "prd", "live")
MAX_LISTED = 200


class ImpactRequest(BaseModel):
    action: Literal["deploy", "stop", "undeploy", "outage"] = "deploy"
    deploymentId: str | None = Field(default=None, max_length=160)
    packageId: str | None = Field(default=None, max_length=300)
    environment: str | None = Field(default=None, max_length=120)
    teamId: str | None = Field(default=None, max_length=160)
    endpointId: str | None = Field(default=None, max_length=64)
    dataPlaneId: str | None = Field(default=None, max_length=160)


def is_production(environment: Any) -> bool:
    value = str(environment or "").lower()
    return any(value == hint or value.startswith(hint + "-") or value.endswith("-" + hint) for hint in PRODUCTION_HINTS)


def _artifact(package_id: str) -> str:
    return package_id.split(":", 1)[0]


def _brief(item: dict[str, Any]) -> dict[str, Any]:
    return {"id": item["id"], "application": item.get("application"), "environment": item.get("environment"),
            "teamId": item.get("teamId", pc.core().TECHNOLOGY_TEAM_ID), "dataPlaneId": pc.plane_of(item),
            "state": item.get("state"), "packageId": item.get("packageId"),
            "health": (item.get("healthReport") or {}).get("status")}


def _visible(identity: dict[str, Any], item: dict[str, Any]) -> bool:
    return pc.reads_team(identity, item.get("teamId", pc.core().TECHNOLOGY_TEAM_ID))


def dependencies(identity: dict[str, Any], environment: str | None = None, shared_only: bool = False) -> dict[str, Any]:
    everything = pc.deployments()
    owners = insight_topology.endpoint_owners(everything)
    checks = insight_topology.load_checks()
    by_id = {item["id"]: item for item in everything}
    output = []
    for identifier, endpoint in owners.items():
        users = [by_id[value] for value in endpoint["deployments"] if value in by_id]
        if environment:
            users = [item for item in users if item.get("environment") == environment]
        mine = [item for item in users if _visible(identity, item)]
        if not mine:
            continue  # never reveal endpoints only other teams use
        if shared_only and len(users) < 2:
            continue
        last = (checks.get(identifier) or {}).get("last") or {}
        output.append({"id": identifier, "key": endpoint["key"], "scheme": endpoint.get("scheme"), "host": endpoint.get("host"),
                       "port": endpoint.get("port"), "status": last.get("status") or "UNCHECKED", "checkedAt": last.get("checkedAt"),
                       "tlsDaysRemaining": (last.get("tls") or {}).get("daysRemaining"),
                       "usedBy": [_brief(item) for item in mine][:MAX_LISTED], "otherTeamDeployments": len(users) - len(mine),
                       "sharedBy": len(users), "environments": sorted({str(item.get("environment")) for item in mine}),
                       "running": sum(1 for item in users if item.get("state") == "RUNNING")})
    output.sort(key=lambda value: (-value["sharedBy"], value["key"]))
    return {"time": pc.stamp(), "endpoints": output, "count": len(output),
            "shared": sum(1 for value in output if value["sharedBy"] > 1),
            "down": sum(1 for value in output if value["status"] == "DOWN")}


def _targets(payload: ImpactRequest, request: Request, identity: dict[str, Any], everything: list[dict[str, Any]],
             owners: dict[str, dict[str, Any]]) -> tuple[str, str, list[dict[str, Any]]]:
    core = pc.core()
    if payload.deploymentId:
        item = next((value for value in everything if value["id"] == payload.deploymentId), None)
        if item is None:
            raise HTTPException(404, "Deployment not found")
        core.require_asset(request, item)
        return "deployment", f"{item.get('application')} in {item.get('environment')}", [item]
    if payload.packageId:
        if not payload.environment:
            raise HTTPException(422, "environment is required with packageId")
        team = payload.teamId or identity.get("teamId")
        if not pc.is_technology(identity) and team != identity.get("teamId"):
            raise HTTPException(403, "A delivery team cannot analyse another team's releases")
        artifact = _artifact(payload.packageId)
        found = [value for value in everything if value.get("environment") == payload.environment
                 and value.get("teamId", core.TECHNOLOGY_TEAM_ID) == team and _artifact(str(value.get("packageId") or "")) == artifact]
        return "release", f"{payload.packageId} to {payload.environment}", found
    if payload.endpointId:
        endpoint = owners.get(payload.endpointId)
        if endpoint is None:
            raise HTTPException(404, "Endpoint not found")
        users = [value for value in everything if value["id"] in endpoint["deployments"]]
        if not any(_visible(identity, value) for value in users):
            raise HTTPException(404, "Endpoint not found")
        return "endpoint", f"outage of {endpoint['key']}", users
    if payload.dataPlaneId:
        pc.require_technology(request)
        if not any(plane.get("id") == payload.dataPlaneId for plane in core.data_plane_inventory()):
            raise HTTPException(404, "Data plane not found")
        return "dataPlane", f"outage of data plane {payload.dataPlaneId}", [value for value in everything if pc.plane_of(value) == payload.dataPlaneId]
    raise HTTPException(422, "Give deploymentId, packageId with environment, endpointId or dataPlaneId")


def _oncall_route(incident_like: dict[str, Any]) -> dict[str, Any] | None:
    try:
        from . import oncall
        policy = oncall.match_policy(incident_like)
        return {"policyId": policy["id"], "name": policy["name"], "firstLevel": oncall.resolve_level(policy, 0)} if policy else None
    except Exception:  # on-call not installed or misconfigured: impact still works
        return None


def _status_components(target_ids: set[str]) -> list[dict[str, Any]]:
    try:
        from . import status_pages
        return status_pages.components_for(target_ids)
    except Exception:
        return []


def _api_consumers(targets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    try:
        from . import api_management as am
        values = am.store()
        consumers = {value.get("id"): value for value in values["consumers"]}
        output: dict[str, dict[str, Any]] = {}
        moment = pc.utcnow()
        for item in targets:
            if not am.deployment_routes(item):
                continue
            for key in values["keys"]:
                if am.key_applies(key, item, consumers, moment):
                    consumer = consumers.get(key.get("consumerId")) or {}
                    output.setdefault(str(key.get("consumerId")), {"id": key.get("consumerId"), "name": consumer.get("name"),
                                                                   "deployments": []})["deployments"].append(item["id"])
        return list(output.values())[:MAX_LISTED]
    except Exception:
        return []


def analyse(payload: ImpactRequest, request: Request) -> dict[str, Any]:
    identity = pc.caller(request)
    core = pc.core()
    everything = pc.deployments()
    owners = insight_topology.endpoint_owners(everything)
    checks = insight_topology.load_checks()
    kind, subject, targets = _targets(payload, request, identity, everything, owners)
    target_ids = {item["id"] for item in targets}
    # An endpoint can also serve other teams. The risk counts all of them; names and ids come from the caller's own only.
    listed = [item for item in targets if _visible(identity, item)]
    listed_ids = {item["id"] for item in listed}
    action = payload.action
    if kind in {"endpoint", "dataPlane"}:
        action = "outage"
    by_id = {item["id"]: item for item in everything}
    # Endpoints of the targets and the other deployments that share them.
    shared: list[dict[str, Any]] = []
    for identifier, endpoint in owners.items():
        if not (endpoint["deployments"] & target_ids):
            continue
        others = [by_id[value] for value in endpoint["deployments"] - target_ids if value in by_id]
        last = (checks.get(identifier) or {}).get("last") or {}
        named = [item for item in others if _visible(identity, item)]
        shared.append({"id": identifier, "key": endpoint["key"], "status": last.get("status") or "UNCHECKED",
                       "usedByTargets": sorted(endpoint["deployments"] & listed_ids),
                       "alsoUsedBy": [_brief(item) for item in named][:MAX_LISTED], "otherTeamDeployments": len(others) - len(named)})
    shared.sort(key=lambda value: -(len(value["alsoUsedBy"]) + value["otherTeamDeployments"]))
    # Neighbours on the same machines.
    planes = {pc.plane_of(item) for item in listed}
    neighbours = [item for item in everything if pc.plane_of(item) in planes and item["id"] not in target_ids and item.get("state") == "RUNNING"]
    inventory = {plane["id"]: plane for plane in core.data_plane_inventory()}
    machines = [{"id": plane_id, "status": (inventory.get(plane_id) or {}).get("status"),
                 "otherRunningDeployments": sum(1 for item in neighbours if pc.plane_of(item) == plane_id)} for plane_id in sorted(planes)]
    objectives = []
    for value in slo.slos():
        if value.get("deploymentId") in target_ids:
            try:
                evaluated = slo.evaluate(value)
            except Exception:
                continue
            objectives.append({"id": value.get("id"), "name": value.get("name"), "deploymentId": value.get("deploymentId"),
                               "status": evaluated.get("status"), "errorBudget": evaluated.get("errorBudget")})
    firing = [{"id": value.get("id"), "ruleName": value.get("ruleName"), "severity": value.get("severity"),
               "targetName": value.get("targetName"), "deploymentId": (value.get("scope") or {}).get("deploymentId")}
              for value in alert_rules.firing_for_deployments(sorted(target_ids))]
    freezes = []
    for item in listed:
        frozen = change_control.any_freeze(item)
        if frozen:
            freezes.append({"deploymentId": item["id"], **frozen})
    windows = [{"id": window.get("id"), "name": window.get("name"), "endsAt": window.get("endsAt")} for window in maintenance.active_windows()
               if any(maintenance.in_scope(window, deployment_id=item["id"], plane_id=pc.plane_of(item)) for item in listed)]
    components = _status_components(listed_ids)
    consumers = _api_consumers(targets)
    sample = listed[0] if listed else {}
    route = _oncall_route({"severity": "critical", "teamId": sample.get("teamId", core.TECHNOLOGY_TEAM_ID),
                           "scope": {"deploymentId": sample.get("id")}, "environment": sample.get("environment")}) if listed else None
    shown_objectives = [value for value in objectives if value["deploymentId"] in listed_ids]
    shown_firing = [value for value in firing if value["deploymentId"] in listed_ids]
    shown_consumers = consumers if len(listed) == len(targets) else _api_consumers(listed)
    production = any(is_production(item.get("environment")) for item in targets) or is_production(payload.environment)
    running_targets = [item for item in targets if item.get("state") == "RUNNING"]
    reasons: list[str] = []
    risk = 0
    sharing = sum(len(value["alsoUsedBy"]) + value["otherTeamDeployments"] for value in shared)
    if production:
        risk += 1; reasons.append("Production environment")
    if action in {"stop", "undeploy", "outage"} and running_targets:
        risk += 1; reasons.append(f"{len(running_targets)} running deployment(s) stop processing")
    if kind == "endpoint" and sharing == 0 and len(targets) > 1:
        risk += 1; reasons.append(f"{len(targets)} deployments depend on this endpoint")
    if sharing:
        risk += 1 if sharing < 5 else 2
        reasons.append(f"{sharing} other deployment(s) share {sum(1 for value in shared if value['alsoUsedBy'] or value['otherTeamDeployments'])} endpoint(s) with the target")
    if kind == "dataPlane" and len(targets) > 5:
        risk += 1; reasons.append(f"{len(targets)} deployments run on this machine")
    if any(value["status"] in {"BREACHED", "AT_RISK"} for value in objectives):
        risk += 1; reasons.append("An SLO error budget is exhausted or below 25 %")
    if any(value.get("severity") == "critical" for value in firing):
        risk += 1; reasons.append("A critical alert is firing for the target")
    if consumers:
        risk += 1; reasons.append(f"{len(consumers)} API consumer(s) hold active keys")
    if components:
        reasons.append(f"Shown on {len({value['pageId'] for value in components})} status page(s)")
    if freezes:
        reasons.append("A change freeze is active: changes are blocked")
    if not targets:
        reasons.append("Nothing is deployed for this target yet")
    level = "HIGH" if risk >= 3 else "MEDIUM" if risk >= 1 else "LOW"
    return {"time": pc.stamp(), "kind": kind, "action": action, "subject": subject, "risk": level, "reasons": reasons,
            "targets": [_brief(item) for item in listed][:MAX_LISTED], "hiddenTargets": len(targets) - len(listed),
            "sharedEndpoints": shared[:MAX_LISTED], "machines": machines,
            "neighbours": [_brief(item) for item in neighbours if _visible(identity, item)][:MAX_LISTED],
            "hiddenNeighbours": sum(1 for item in neighbours if not _visible(identity, item)),
            "slos": shown_objectives, "firingAlerts": shown_firing, "freezes": freezes, "maintenanceWindows": windows,
            "statusComponents": components, "apiConsumers": shown_consumers, "onCall": route}


def register(router: APIRouter) -> None:
    @router.get("/dependencies")
    def list_dependencies(request: Request, environment: str | None = None, sharedOnly: bool = False):
        return dependencies(pc.caller(request), environment, sharedOnly)

    @router.post("/impact")
    def impact(payload: ImpactRequest, request: Request):
        return analyse(payload, request)
