"""Release API: deploy a package version to an environment with one call (CI/CD pipelines).

A CI job uploads the package (``POST /api/packages``) and then asks for a
release of that version into an environment (``POST /api/releases``). The
Control Plane picks the safest path that already exists for that environment
and returns one record the job can poll (``GET /api/releases/{id}?waitSeconds=``):

* ``promotion`` - the environment is a stage of the promotion pipeline: a
  promotion request is created (with that stage's approvals and checks, e.g.
  "this version runs HEALTHY in the previous stage"). Once approved, the
  release executes it automatically (a staged rollout with health gates and
  automatic rollback), waiting while a change freeze is active.
* ``rollout`` - no pipeline stage covers the environment: the RUNNING
  deployments of the application in it are upgraded with a staged rollout.
* ``create`` - the application is not deployed in the environment yet and the
  request carries ``create`` (data plane, namespace, instances, secrets): the
  deployment is created and started; the release succeeds when it reports
  HEALTHY.
* ``noop`` - every running deployment already runs the version.

Releases honour the change-freeze calendar, maintenance-window freezes and the
change policy's protected environments (direct releases into a protected
environment are refused; use a pipeline stage with approvals). An
``idempotencyKey`` makes a retried CI step return the release it already
created. Release records never contain secrets. Every transition is audited.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import change_control, maintenance, notifications, promotions, rollouts
from . import prod_common as pc

RELEASES_FILE = "releases.json"
RETAIN = 2000
OPEN = {"PENDING_APPROVAL", "IN_PROGRESS"}
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED", "REJECTED"}
EVENT_LIMIT = 100
WAIT_LIMIT_SECONDS = 120
POLL_SECONDS = 2.0
SYNC_LOCK = threading.Lock()
CREATE_LOCK = threading.Lock()
LOG = logging.getLogger(__name__)
KEY_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}$"


class CreateTarget(BaseModel):
    """Where to deploy the application when the environment has no deployment of it yet."""
    dataPlaneId: str = Field(min_length=1, max_length=160)
    namespace: str = Field(default="default", min_length=1, max_length=120)
    instances: int = Field(default=1, ge=1, le=100)
    capabilityId: str | None = Field(default=None, max_length=160)
    secrets: dict[str, str] = Field(default_factory=dict)


class SourceInfo(BaseModel):
    """Provenance shown with the release (never interpreted)."""
    repository: str = Field(default="", max_length=300)
    ref: str = Field(default="", max_length=200)
    commit: str = Field(default="", max_length=80)
    committedAt: str | None = Field(default=None, max_length=64)
    runId: str = Field(default="", max_length=200)
    runUrl: str = Field(default="", max_length=1000)
    actor: str = Field(default="", max_length=200)


class ReleaseRequest(BaseModel):
    packageId: str = Field(min_length=1, max_length=300)
    environment: str = Field(min_length=1, max_length=120)
    teamId: str | None = Field(default=None, max_length=160)
    application: str | None = Field(default=None, max_length=200)
    idempotencyKey: str | None = Field(default=None, pattern=KEY_PATTERN)
    strategy: Literal["canary", "staged", "all-at-once"] | None = None
    canaryCount: int = Field(default=1, ge=1, le=100)
    batchSize: int | None = Field(default=None, ge=1, le=100)
    bakeSeconds: int = Field(default=60, ge=0, le=86_400)
    healthTimeoutSeconds: int = Field(default=600, ge=30, le=86_400)
    autoRollback: bool = True
    gates: rollouts.GateConfig | None = None
    create: CreateTarget | None = None
    comment: str = Field(default="", max_length=2000)
    source: SourceInfo = Field(default_factory=SourceInfo)
    dryRun: bool = False


class CancelRequest(BaseModel):
    comment: str = Field(default="", max_length=1000)
    rollback: bool = True


# ------------------------------------------------------------------ storage

def releases() -> list[dict[str, Any]]:
    return pc.load(RELEASES_FILE, [])


def find(release_id: str) -> dict[str, Any] | None:
    return next((value for value in releases() if value.get("id") == release_id), None)


def store(updated: dict[str, Any]) -> None:
    with pc.core().STATE_LOCK:
        values = releases()
        index = next((position for position, value in enumerate(values) if value.get("id") == updated["id"]), None)
        if index is None:
            values.append(updated)
        else:
            values[index] = updated
        active = {value["id"] for value in values if value.get("status") in OPEN}
        finished = [value for value in values if value["id"] not in active]
        keep = active | {value["id"] for value in finished[-RETAIN:]}
        pc.save(RELEASES_FILE, [value for value in values if value["id"] in keep])


def event(release: dict[str, Any], message: str, level: str = "info") -> None:
    release.setdefault("events", []).append({"time": pc.stamp(), "level": level, "message": pc.text(message, 1000)})
    release["events"] = pc.bounded(release["events"], EVENT_LIMIT)
    release["updatedAt"] = pc.stamp()


def visible(identity: dict[str, Any], release: dict[str, Any]) -> bool:
    return pc.reads_team(identity, release.get("teamId"))


def ci_summary(release: dict[str, Any]) -> dict[str, Any]:
    status = release.get("status")
    return {"done": status in TERMINAL, "success": status == "SUCCEEDED",
            "exitCode": 0 if status == "SUCCEEDED" else (1 if status in TERMINAL else None)}


def public(release: dict[str, Any]) -> dict[str, Any]:
    output = {key: value for key, value in release.items() if key not in {"runAs"}}
    output["ci"] = ci_summary(release)
    return output


def notify(release: dict[str, Any], title: str, severity: str = "info") -> None:
    try:
        notifications.enqueue(None, {"kind": "release", "severity": severity, "title": title,
                                     "text": f"{release['packageId']} → {release['environment']}: {release['status']}",
                                     "fields": {"Release": release["id"], "Mode": release.get("mode"),
                                                "Requested by": (release.get("createdBy") or {}).get("name"),
                                                "Source": (release.get("source") or {}).get("runUrl") or (release.get("source") or {}).get("commit") or "—"}})
    except Exception:
        LOG.exception("Release notification failed")


# ------------------------------------------------------------------ planning

def _target_view(item: dict[str, Any]) -> dict[str, Any]:
    return {"deploymentId": item["id"], "application": item.get("application"), "state": item.get("state"),
            "packageId": item.get("packageId"), "dataPlaneId": pc.plane_of(item), "namespace": item.get("namespace")}


def freeze_for(items: list[dict[str, Any]], environment: str, plane_id: str | None) -> dict[str, Any] | None:
    """Calendar or maintenance freeze covering the deployments (or a new deployment on ``plane_id``)."""
    for item in items:
        found = change_control.any_freeze(item)
        if found:
            return found
    if not items:
        rule = change_control.freeze_rule(environment=environment, plane_id=plane_id)
        if rule:
            return {"source": "calendar", "id": rule.get("id"), "name": rule.get("name"), "until": rule.get("activeUntil")}
        window = maintenance.freezing(plane_id=plane_id)
        if window:
            return {"source": "maintenance", "id": window.get("id"), "name": window.get("name"), "until": window.get("endsAt")}
    return None


def plan(identity: dict[str, Any], team: str, payload: ReleaseRequest) -> dict[str, Any]:
    """What a release would do, and why it cannot (``problems``), without changing anything."""
    core = pc.core()
    package = next((value for value in core.package_inventory() if value.get("packageId") == payload.packageId
                    and value.get("teamId", core.TECHNOLOGY_TEAM_ID) == team), None)
    if package is None:
        raise HTTPException(404, "Package not found for this team; upload it with POST /api/packages first")
    environment = payload.environment.strip()
    if environment not in core.package_environments(package):
        raise HTTPException(422, f"Environment {environment} is not in {package['packageId']} "
                                 f"(profiles: {', '.join(core.package_environments(package)) or 'none'})")
    candidates = [item for item in pc.deployments()
                  if item.get("teamId", core.TECHNOLOGY_TEAM_ID) == team and item.get("environment") == environment
                  and core.same_application(package, item) and item.get("target") == package.get("target")
                  and (not payload.application or item.get("application") == payload.application)]
    running = [item for item in candidates if item.get("state") == "RUNNING"]
    outdated = [item for item in running if item.get("packageId") != package["packageId"]]
    current = [item for item in running if item.get("packageId") == package["packageId"]]
    idle = [item for item in candidates if item.get("state") != "RUNNING"]
    stage = promotions.stage_for_environment(environment)
    approvals = int(stage.get("requiredApprovals", 1)) if stage else 0
    guarded = change_control.protected(environment) and bool(change_control.policy().get("enforceDirectChanges"))
    technology = pc.is_technology(identity)
    problems: list[str] = []
    checks: list[dict[str, Any]] = []
    targets: list[dict[str, Any]] = []
    if outdated:
        mode = "promotion" if stage else "rollout"
        targets = outdated
        if mode == "rollout" and guarded:
            problems.append(f"Environment {environment} is protected by the change policy: add a promotion-pipeline stage "
                            "with approvals for it, or use a change request")
        if mode == "promotion":
            probe = {"packageId": package["packageId"], "toStage": stage["name"], "teamId": team}
            checks = promotions.run_checks(probe)
    elif not candidates:
        mode = "create"
        if payload.create is None:
            problems.append(f"{package.get('applicationName') or package['packageId']} is not deployed in {environment}; "
                            "pass create.dataPlaneId (and namespace, instances, secrets) to deploy it for the first time")
        elif (approvals or guarded) and not technology:
            problems.append(f"The first deployment to {environment} needs approval (pipeline stage or protected environment); "
                            "ask the Technology Team to deploy it once, then release new versions")
    elif current and not outdated:
        mode = "noop"
    else:
        mode = "blocked"
        problems.append(f"The deployments of this application in {environment} are not running "
                        f"({', '.join(sorted({str(item.get('state')) for item in idle}))}); start them before releasing")
    freeze = None
    if mode in {"promotion", "rollout", "create"}:
        freeze = freeze_for(targets, environment, payload.create.dataPlaneId if payload.create and mode == "create" else None)
    return {"mode": mode, "packageId": package["packageId"], "teamId": team, "environment": environment,
            "applicationName": package.get("applicationName"), "stage": stage["name"] if stage else None,
            "requiredApprovals": approvals if mode == "promotion" else 0, "protected": guarded,
            "targets": [_target_view(item) for item in targets], "unchanged": [_target_view(item) for item in current],
            "skipped": [_target_view(item) for item in idle] if mode != "blocked" else [],
            "freeze": freeze, "checks": checks, "problems": problems,
            "packageReceivedAt": package.get("receivedAt")}


def run_as(identity: dict[str, Any]) -> dict[str, Any]:
    stored = pc.actor(identity)
    stored.update(controlPlaneAccess=bool(identity.get("controlPlaneAccess")), teamKind=identity.get("teamKind"))
    return stored


# ------------------------------------------------------------------ creation

def create(payload: ReleaseRequest, request: Request) -> dict[str, Any]:
    identity = pc.require_manager(request)
    team = pc.core().requested_asset_team(request, payload.teamId)
    # One release is created at a time, so two retries of one CI step cannot both pass the idempotency check.
    with CREATE_LOCK:
        return _create(payload, request, identity, team)


def _create(payload: ReleaseRequest, request: Request, identity: dict[str, Any], team: str) -> dict[str, Any]:
    core = pc.core()
    if payload.idempotencyKey:
        existing = next((value for value in releases() if value.get("teamId") == team
                         and value.get("idempotencyKey") == payload.idempotencyKey), None)
        if existing is not None:
            if (existing.get("packageId"), existing.get("environment")) != (payload.packageId, payload.environment.strip()):
                raise HTTPException(409, "idempotencyKey was already used for a different package or environment")
            return {**public(existing), "replayed": True}
    proposal = plan(identity, team, payload)
    if payload.dryRun:
        return {"dryRun": True, "plan": proposal}
    if proposal["problems"]:
        raise HTTPException(409, "; ".join(proposal["problems"]))
    if proposal["freeze"] is not None:
        freeze = proposal["freeze"]
        override = (request.headers.get("x-mina-freeze-override") or "").strip()
        if not (override and pc.is_technology(identity)):
            raise HTTPException(423, f"Change freeze '{freeze.get('name')}' ({freeze.get('source')}) is active until "
                                     f"{freeze.get('until')}. Retry after it ends; Technology Team operators can override "
                                     "with the X-MINA-Freeze-Override header.")
        pc.audit("release.freeze-override", payload.packageId, f"{freeze.get('name')}: {override[:500]}", identity=identity, team_id=team)
    source = payload.source.model_dump()
    release: dict[str, Any] = {
        "id": pc.new_id(), "teamId": team, "packageId": proposal["packageId"], "environment": proposal["environment"],
        "applicationName": proposal["applicationName"], "application": payload.application, "mode": proposal["mode"],
        "stage": proposal["stage"], "requiredApprovals": proposal["requiredApprovals"], "status": "IN_PROGRESS",
        "idempotencyKey": payload.idempotencyKey, "comment": payload.comment, "source": source,
        "deploymentIds": [value["deploymentId"] for value in proposal["targets"]],
        "unchangedDeploymentIds": [value["deploymentId"] for value in proposal["unchanged"]],
        "skippedDeploymentIds": [value["deploymentId"] for value in proposal["skipped"]],
        "healthTimeoutSeconds": payload.healthTimeoutSeconds, "packageReceivedAt": proposal["packageReceivedAt"],
        "createdBy": pc.actor(identity), "runAs": run_as(identity), "createdAt": pc.stamp(), "updatedAt": pc.stamp(),
        "events": [], "promotionId": None, "rolloutId": None, "message": "",
    }
    if payload.create is not None and proposal["mode"] == "create":
        release["create"] = {"dataPlaneId": payload.create.dataPlaneId, "namespace": payload.create.namespace,
                             "instances": payload.create.instances}  # secrets are never stored on the release
    event(release, f"Requested by {identity.get('name')} ({proposal['mode']})")
    mode = proposal["mode"]
    if mode == "noop":
        release.update(status="SUCCEEDED", completedAt=pc.stamp(), message=f"Every running deployment already runs {release['packageId']}")
        event(release, release["message"])
    elif mode == "promotion":
        promotion = promotions.request_promotion(identity, team, release["packageId"], proposal["stage"],
                                                 payload.comment or f"Release {release['id']}")
        release["promotionId"] = promotion["id"]
        release["status"] = "PENDING_APPROVAL" if promotion["status"] == "PENDING_APPROVAL" else "IN_PROGRESS"
        release["message"] = (f"Waiting for {promotion['requiredApprovals']} approval(s) on promotion {promotion['id']}"
                              if release["status"] == "PENDING_APPROVAL" else "Promotion approved; starting")
        event(release, f"Promotion {promotion['id']} requested for stage {proposal['stage']}")
    elif mode == "rollout":
        if len(release["deploymentIds"]) > rollouts.MAX_DEPLOYMENTS:
            raise HTTPException(409, f"This release changes {len(release['deploymentIds'])} deployments; one rollout can change at most "
                                     f"{rollouts.MAX_DEPLOYMENTS}. Release them in groups with application (one application at a time).")
        strategy = payload.strategy or ("canary" if len(release["deploymentIds"]) > 1 else "all-at-once")
        rollout = rollouts.create(rollouts.RolloutRequest(
            name=f"Release {release['packageId']} to {release['environment']}", targetPackageId=release["packageId"],
            teamId=team, deploymentIds=release["deploymentIds"], strategy=strategy, canaryCount=payload.canaryCount,
            batchSize=payload.batchSize, bakeSeconds=payload.bakeSeconds, healthTimeoutSeconds=payload.healthTimeoutSeconds,
            autoRollback=payload.autoRollback, gates=payload.gates or rollouts.GateConfig()), identity)
        release.update(rolloutId=rollout["id"], strategy=strategy, message=f"Rollout {rollout['id']} started ({strategy})")
        event(release, release["message"])
    elif mode == "create":
        target = payload.create
        item = core.create_deployment(core.DeploymentRequest(
            packageId=release["packageId"], teamId=team, environment=release["environment"], dataPlaneId=target.dataPlaneId,
            machine=target.dataPlaneId, namespace=target.namespace, capabilityId=target.capabilityId,
            instances=target.instances, secrets=target.secrets), request)
        release["deploymentIds"] = [item["id"]]
        event(release, f"Created deployment {item.get('application')} ({item['id']}) on {target.dataPlaneId}/{target.namespace}")
        try:
            core.lifecycle(item["id"], "start", request)
            release.update(startedAt=pc.utcnow().isoformat(), message="Deployment started; waiting for a HEALTHY report")
            event(release, release["message"])
        except HTTPException as error:
            release.update(status="FAILED", completedAt=pc.stamp(), message=f"Start failed: {pc.text(error.detail, 500)}")
            event(release, release["message"], "error")
    store(release)
    pc.audit("release.create", release["id"], f"{release['packageId']} -> {release['environment']} ({mode})",
             identity=identity, team_id=team, outcome="failure" if release["status"] == "FAILED" else "success")
    if release["status"] in OPEN:
        sync(release["id"])
        release = find(release["id"]) or release
    elif release["status"] == "FAILED":
        notify(release, f"Release failed: {release['packageId']} → {release['environment']}", "critical")
    return public(release)


# ------------------------------------------------------------------ progress

def _finish(release: dict[str, Any], status: str, message: str, level: str = "info") -> None:
    release.update(status=status, message=message, completedAt=pc.stamp())
    event(release, message, level)


def _follow_rollout(release: dict[str, Any]) -> None:
    rollout = rollouts.find(release.get("rolloutId") or "")
    if rollout is None:
        _finish(release, "FAILED", f"Rollout {release.get('rolloutId')} no longer exists", "error")
        return
    release["rollout"] = {"id": rollout["id"], "status": rollout.get("status"), "currentWave": rollout.get("currentWave"),
                          "waves": len(rollout.get("waves") or [])}
    status = rollout.get("status")
    if status == "SUCCEEDED":
        _finish(release, "SUCCEEDED", f"Rollout {rollout['id']} succeeded")
    elif status in rollouts.TERMINAL:
        if release.get("cancelRequested"):
            _finish(release, "CANCELLED", f"Cancelled; rollout ended {status}", "warning")
        else:
            last = next((value.get("message") for value in reversed(rollout.get("events") or []) if value.get("level") == "error"), "")
            _finish(release, "FAILED", f"Rollout ended {status}" + (f": {last}" if last else ""), "error")
    elif status == "WAITING_APPROVAL":
        release["message"] = f"Rollout {rollout['id']} waits for approval of the next wave"
    else:
        release["message"] = f"Rollout {rollout['id']} is {status}"


def _sync_promotion(release: dict[str, Any]) -> None:
    identity = release.get("runAs") or {}
    promotion = next((value for value in promotions.promotions() if value.get("id") == release.get("promotionId")), None)
    if promotion is None:
        _finish(release, "FAILED", f"Promotion {release.get('promotionId')} no longer exists", "error")
        return
    status = promotion.get("status")
    approved = len([value for value in promotion.get("approvals") or [] if value.get("decision") == "approve"])
    release["approvals"] = {"received": approved, "required": promotion.get("requiredApprovals")}
    if status == "PENDING_APPROVAL":
        release.update(status="PENDING_APPROVAL", message=f"Waiting for approvals ({approved}/{promotion.get('requiredApprovals')})")
    elif status == "APPROVED":
        release["status"] = "IN_PROGRESS"
        targets = [item for item in (pc.deployment(value) for value in promotion.get("targetDeploymentIds") or []) if item]
        frozen = freeze_for(targets, release["environment"], None) if targets else None
        if frozen:
            message = f"Approved; waiting for change freeze '{frozen.get('name')}' to end ({frozen.get('until')})"
            if release.get("message") != message:
                release["message"] = message
                event(release, message, "warning")
            return
        try:
            promotion = promotions.execute_promotion(promotion["id"], identity)
        except HTTPException as error:
            detail = pc.text(error.detail, 800)
            try:
                promotions.cancel_promotion(promotion["id"], identity, f"Release {release['id']} failed: {detail}"[:1000])
            except HTTPException:
                pass
            _finish(release, "FAILED", f"Could not execute the approved promotion: {detail}", "error")
            return
        release.update(rolloutId=promotion.get("rolloutId"), message=f"Promotion executing (rollout {promotion.get('rolloutId')})")
        event(release, release["message"])
    elif status == "EXECUTING":
        release["status"] = "IN_PROGRESS"
        release["rolloutId"] = promotion.get("rolloutId")
        _follow_rollout(release)  # promotions.sync marks the promotion PROMOTED/FAILED on its next pass
    elif status == "PROMOTED":
        release["rolloutId"] = promotion.get("rolloutId") or release.get("rolloutId")
        _finish(release, "SUCCEEDED", f"Promoted to stage {promotion.get('toStage')}")
    elif status == "REJECTED":
        who = next((value.get("by", {}).get("name") for value in promotion.get("approvals") or [] if value.get("decision") == "reject"), "an approver")
        _finish(release, "REJECTED", f"Promotion rejected by {who}", "warning")
    elif status == "CANCELLED":
        _finish(release, "CANCELLED", "Promotion cancelled", "warning")
    elif status == "FAILED":
        release["rolloutId"] = promotion.get("rolloutId") or release.get("rolloutId")
        if release.get("cancelRequested"):
            _finish(release, "CANCELLED", "Cancelled; promotion rollout stopped", "warning")
        else:
            _finish(release, "FAILED", "Promotion failed (its rollout did not succeed)", "error")


def _sync_create(release: dict[str, Any]) -> None:
    core = pc.core()
    deployment_id = (release.get("deploymentIds") or [None])[0]
    item = pc.deployment(deployment_id or "")
    if item is None or item.get("state") == "UNDEPLOYED":
        _finish(release, "FAILED", "The new deployment was removed", "error")
        return
    if item.get("state") == "FAILED":
        _finish(release, "FAILED", f"Deployment FAILED: {pc.text(item.get('lastError'), 500)}", "error")
        return
    health = core.deployment_health(item)
    release["health"] = {"status": health.get("status"), "message": pc.text(health.get("message"), 300)}
    if item.get("state") == "RUNNING" and health.get("status") in {"HEALTHY", "DISABLED"}:
        _finish(release, "SUCCEEDED", f"Deployment {item.get('application')} is RUNNING and {health.get('status')}")
        return
    started = pc.parse_time(release.get("startedAt"))
    elapsed = (pc.utcnow() - started).total_seconds() if started else 0
    if elapsed > int(release.get("healthTimeoutSeconds") or 600):
        _finish(release, "FAILED", f"Deployment did not report HEALTHY within {release.get('healthTimeoutSeconds')} s "
                                   f"(now {health.get('status')}: {pc.text(health.get('message'), 200)})", "error")
    else:
        release["message"] = f"Waiting for a HEALTHY report (now {health.get('status')})"


def sync_one(release: dict[str, Any]) -> bool:
    """Advance one open release from its promotion, rollout or deployment. True when it changed."""
    before = (release.get("status"), release.get("message"), release.get("rolloutId"), str(release.get("rollout")),
              str(release.get("approvals")), str(release.get("health")))
    mode = release.get("mode")
    if mode == "promotion":
        _sync_promotion(release)
    elif mode == "rollout":
        _follow_rollout(release)
    elif mode == "create":
        _sync_create(release)
    after = (release.get("status"), release.get("message"), release.get("rolloutId"), str(release.get("rollout")),
             str(release.get("approvals")), str(release.get("health")))
    return before != after


def sync(release_id: str | None = None) -> int:
    """Advance open releases (all, or one). Called by the production runner and on read."""
    changed_count = 0
    with SYNC_LOCK:
        ids = [value["id"] for value in releases() if value.get("status") in OPEN and (release_id is None or value["id"] == release_id)]
        for current_id in ids:
            release = find(current_id)
            if release is None or release.get("status") not in OPEN:
                continue
            try:
                changed = sync_one(release)
            except Exception as error:  # never leave a release silently stuck
                LOG.exception("Release sync failed")
                _finish(release, "FAILED", f"Internal error: {type(error).__name__}: {pc.text(error, 300)}", "error")
                changed = True
            if not changed:
                continue
            changed_count += 1
            store(release)
            if release.get("status") in TERMINAL:
                outcome = "success" if release["status"] == "SUCCEEDED" else "failure"
                pc.audit(f"release.{release['status'].lower()}", release["id"], f"{release['packageId']} -> {release['environment']}: "
                         f"{release.get('message', '')}", identity=release.get("createdBy"), team_id=release.get("teamId"), outcome=outcome)
                notify(release, f"Release {release['status'].lower()}: {release['packageId']} → {release['environment']}",
                       "info" if release["status"] == "SUCCEEDED" else "critical" if release["status"] == "FAILED" else "warning")
    return changed_count


def cancel(release_id: str, payload: CancelRequest, request: Request) -> dict[str, Any]:
    identity = pc.require_manager(request)
    release = find(release_id)
    if release is None or not visible(identity, release):
        raise HTTPException(404, "Release not found")
    if release.get("status") in TERMINAL:
        raise HTTPException(409, f"The release is already {release.get('status')}")
    if release.get("mode") == "create":
        raise HTTPException(409, "A first deployment cannot be cancelled; stop or undeploy the deployment instead")
    promotion = next((value for value in promotions.promotions() if value.get("id") == release.get("promotionId")), None) \
        if release.get("mode") == "promotion" else None
    with SYNC_LOCK:
        release = find(release_id) or release
        if promotion is not None:  # it can have been executed since the last sync
            promotion = next((value for value in promotions.promotions() if value.get("id") == promotion["id"]), promotion)
            if promotion.get("rolloutId") and not release.get("rolloutId"):
                release["rolloutId"] = promotion["rolloutId"]
        if promotion is not None and promotion.get("status") in {"PENDING_APPROVAL", "APPROVED"}:
            promotions.cancel_promotion(promotion["id"], identity, payload.comment or f"Release {release_id} cancelled")
            _finish(release, "CANCELLED", f"Cancelled by {identity.get('name')}: {payload.comment}".rstrip(": "), "warning")
        elif release.get("rolloutId"):
            rollout = rollouts.find(release["rolloutId"])
            if rollout is not None and rollout.get("status") in rollouts.ACTIVE - {"ROLLING_BACK"}:
                rollouts.request_action(release["rolloutId"], "abort",
                                        rollouts.ActionRequest(comment=payload.comment or f"Release {release_id} cancelled",
                                                               rollback=payload.rollback), pc.service_request(identity))
            release["cancelRequested"] = True
            event(release, f"Cancel requested by {identity.get('name')}{' with rollback' if payload.rollback else ''}", "warning")
        else:
            _finish(release, "CANCELLED", f"Cancelled by {identity.get('name')}", "warning")
        store(release)
    pc.audit("release.cancel", release_id, payload.comment, identity=identity, team_id=release.get("teamId"))
    return public(release)


# ------------------------------------------------------------------ routes

def register(app: Any) -> None:
    router = APIRouter(prefix="/api/releases", tags=["releases"])

    @router.post("/plan")
    def plan_release(payload: ReleaseRequest, request: Request):
        """Dry run: what POST /api/releases would do now (read access is enough)."""
        identity = pc.caller(request)
        team = pc.core().requested_asset_team(request, payload.teamId)
        return plan(identity, team, payload)

    @router.post("")
    def create_release(payload: ReleaseRequest, request: Request):
        return create(payload, request)

    @router.get("")
    def list_releases(request: Request, status: str | None = None, environment: str | None = None,
                      packageId: str | None = None, limit: int = 200):
        identity = pc.caller(request)
        if any(value.get("status") in OPEN for value in releases()):
            sync()
        values = [value for value in releases() if visible(identity, value)
                  and (not status or value.get("status") == status.upper())
                  and (not environment or value.get("environment") == environment)
                  and (not packageId or value.get("packageId") == packageId)]
        return [public(value) for value in reversed(values[-max(1, min(limit, 2000)):])]

    @router.get("/{release_id}")
    async def get_release(release_id: str, request: Request, waitSeconds: int = 0):
        """The release; with waitSeconds (at most 120) the call returns early only when it finishes."""
        identity = pc.caller(request)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0, min(int(waitSeconds), WAIT_LIMIT_SECONDS))
        while True:
            await asyncio.to_thread(sync, release_id)
            release = await asyncio.to_thread(find, release_id)
            if release is None or not visible(identity, release):
                raise HTTPException(404, "Release not found")
            remaining = deadline - loop.time()
            if release.get("status") in TERMINAL or remaining <= 0 or await request.is_disconnected():
                return public(release)
            await asyncio.sleep(min(POLL_SECONDS, remaining))

    @router.post("/{release_id}/cancel")
    def cancel_release(release_id: str, request: Request, payload: CancelRequest | None = None):
        return cancel(release_id, payload or CancelRequest(), request)

    app.include_router(router)
