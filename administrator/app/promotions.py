"""Promotion pipeline: dev -> test -> production with approvals and checks.

The pipeline is an ordered list of stages, each bound to a package
environment. Promoting a package version into a stage creates a promotion
request. Required checks run when it is requested and again when it is
executed; approvers (Technology Team, or tokens with the ``Release Approver``
role) approve or reject it, and the requester cannot approve their own
request unless the stage allows it. Executing an approved promotion starts a
staged rollout over the stage's running deployments; the promotion follows
that rollout to PROMOTED or FAILED. Promotion records are never edited or
deleted through the API, and every transition is also written to the
hash-chained audit ledger.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import alert_rules, maintenance, notifications, rollouts
from . import prod_common as pc

PIPELINE_FILE = "promotion-pipeline.json"
PROMOTIONS_FILE = "promotions.json"
RETAIN = 2000
APPROVER_ROLE = "Release Approver"
DEFAULT_PIPELINE = {"stages": [
    {"name": "dev", "environment": "dev", "requiredApprovals": 0, "allowSelfApproval": True,
     "requireSourceHealthy": False, "requireNoFiringAlerts": False, "rollout": {"strategy": "all-at-once", "bakeSeconds": 30}},
    {"name": "test", "environment": "test", "requiredApprovals": 1, "allowSelfApproval": False,
     "requireSourceHealthy": True, "requireNoFiringAlerts": True, "rollout": {"strategy": "canary", "bakeSeconds": 120}},
    {"name": "production", "environment": "production", "requiredApprovals": 2, "allowSelfApproval": False,
     "requireSourceHealthy": True, "requireNoFiringAlerts": True,
     "rollout": {"strategy": "canary", "bakeSeconds": 300, "approvalBetweenWaves": True}},
]}
OPEN = {"PENDING_APPROVAL", "APPROVED", "EXECUTING"}


class StageRollout(BaseModel):
    strategy: str = Field(default="canary", pattern="^(canary|staged|all-at-once)$")
    canaryCount: int = Field(default=1, ge=1, le=100)
    batchSize: int | None = Field(default=None, ge=1, le=100)
    bakeSeconds: int = Field(default=120, ge=0, le=86_400)
    healthTimeoutSeconds: int = Field(default=300, ge=0, le=86_400)
    autoRollback: bool = True
    approvalBetweenWaves: bool = False
    gates: rollouts.GateConfig = Field(default_factory=rollouts.GateConfig)


class Stage(BaseModel):
    name: str = Field(min_length=1, max_length=60, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    environment: str = Field(min_length=1, max_length=120)
    requiredApprovals: int = Field(default=1, ge=0, le=10)
    allowSelfApproval: bool = False
    requireSourceHealthy: bool = True
    requireNoFiringAlerts: bool = True
    rollout: StageRollout = Field(default_factory=StageRollout)


class PipelineRequest(BaseModel):
    stages: list[Stage] = Field(min_length=1, max_length=10)


class PromotionRequest(BaseModel):
    packageId: str = Field(min_length=1, max_length=300)
    toStage: str = Field(min_length=1, max_length=60)
    teamId: str | None = None
    comment: str = Field(default="", max_length=2000)


class DecisionRequest(BaseModel):
    comment: str = Field(default="", max_length=2000)


def pipeline() -> dict[str, Any]:
    stored = pc.load(PIPELINE_FILE, {})
    return stored if stored.get("stages") else DEFAULT_PIPELINE


def stage_index(name: str) -> int:
    stages = pipeline()["stages"]
    index = next((position for position, stage in enumerate(stages) if stage["name"] == name), None)
    if index is None:
        raise HTTPException(404, f"Pipeline stage {name} not found")
    return index


def promotions() -> list[dict[str, Any]]:
    return pc.load(PROMOTIONS_FILE, [])


def save_promotions(values: list[dict[str, Any]]) -> None:
    open_ids = {value["id"] for value in values if value.get("status") in OPEN}
    closed = [value for value in values if value["id"] not in open_ids]
    keep = open_ids | {value["id"] for value in closed[-RETAIN:]}
    pc.save(PROMOTIONS_FILE, [value for value in values if value["id"] in keep])


def history(promotion: dict[str, Any], actor: str, event: str, detail: str = "") -> None:
    promotion.setdefault("history", []).append({"time": pc.stamp(), "actor": actor, "event": event, "detail": detail[:2000]})


def run_checks(promotion: dict[str, Any]) -> list[dict[str, Any]]:
    core = pc.core()
    stages = pipeline()["stages"]
    target_index = stage_index(promotion["toStage"])
    stage = stages[target_index]
    team = promotion["teamId"]
    package = next((value for value in core.package_inventory() if value.get("packageId") == promotion["packageId"]
                    and value.get("teamId", core.TECHNOLOGY_TEAM_ID) == team), None)
    checks = []
    checks.append({"check": "package", "passed": package is not None,
                   "detail": "Package is in the repository" if package else "Package no longer exists"})
    if package is None:
        return checks
    environments = core.package_environments(package)
    checks.append({"check": "environment-profile", "passed": stage["environment"] in environments,
                   "detail": f"Package profiles: {', '.join(environments)}"})
    deployments = [item for item in pc.deployments() if item.get("teamId", core.TECHNOLOGY_TEAM_ID) == team
                   and core.same_application(package, item) and item.get("target") == package.get("target")]
    if target_index > 0:
        source = stages[target_index - 1]
        sources = [item for item in deployments if item.get("environment") == source["environment"]
                   and item.get("packageId") == package["packageId"] and item.get("state") == "RUNNING"]
        if stage.get("requireSourceHealthy", True):
            healthy = [item for item in sources if core.deployment_health(item)["status"] == "HEALTHY"]
            checks.append({"check": "source-healthy", "passed": bool(healthy),
                           "detail": f"{len(healthy)}/{len(sources)} {source['name']} deployment(s) run this version and are HEALTHY"})
        if stage.get("requireNoFiringAlerts", True):
            firing = alert_rules.firing_for_deployments([item["id"] for item in sources])
            checks.append({"check": "no-firing-alerts", "passed": not firing,
                           "detail": f"{len(firing)} firing alert(s) on {source['name']} deployments" if firing else "No firing alerts"})
    targets = [item for item in deployments if item.get("environment") == stage["environment"]]
    running = [item for item in targets if item.get("state") == "RUNNING" and item.get("packageId") != package["packageId"]]
    checks.append({"check": "target-deployments", "passed": bool(running),
                   "detail": f"{len(running)} running {stage['name']} deployment(s) to upgrade" if running else
                   f"Deploy the application to {stage['environment']} once (and start it) before promoting"})
    if len(running) > rollouts.MAX_DEPLOYMENTS:
        checks.append({"check": "rollout-size", "passed": False,
                       "detail": f"{len(running)} deployments to upgrade; one rollout can change at most {rollouts.MAX_DEPLOYMENTS}. "
                                 "Upgrade some of them with a rollout first"})
    missing = []
    for item in running:
        _, absent = core.missing_deployment_secrets(item, stage["environment"], package)
        missing += [f"{item.get('application')}: {', '.join(absent)}"] if absent else []
    checks.append({"check": "secrets", "passed": not missing, "detail": "; ".join(missing) or "All required secrets are configured"})
    frozen = [item.get("application") for item in running
              if maintenance.freezing(deployment_id=item["id"], plane_id=pc.plane_of(item))]
    checks.append({"check": "change-freeze", "passed": not frozen,
                   "detail": f"Change freeze covers: {', '.join(frozen)}" if frozen else "No active change freeze"})
    promotion["targetDeploymentIds"] = [item["id"] for item in running]
    return checks


def can_approve(identity: dict[str, Any], promotion: dict[str, Any]) -> bool:
    if pc.is_technology(identity):
        return True
    return APPROVER_ROLE in (identity.get("roles") or []) and identity.get("teamId") == promotion.get("teamId")


def same_person(identity: dict[str, Any], who: dict[str, Any]) -> bool:
    first, second = str(identity.get("principalId") or ""), str(who.get("principalId") or "")
    if first.startswith("ldap:") and first.casefold() == second.casefold():
        return True  # records made before sign-in took the directory's spelling of a user name
    return (identity.get("principalId") or "") == (who.get("principalId") or "") and (identity.get("name") or "") == (who.get("name") or "")


def notify(promotion: dict[str, Any], title: str, severity: str = "info") -> None:
    notifications.enqueue(None, {"kind": "promotion", "severity": severity, "title": title,
                                 "text": f"{promotion['packageId']} → {promotion['toStage']}: {promotion['status']}",
                                 "fields": {"Promotion": promotion["id"], "Requested by": promotion["requestedBy"]["name"],
                                            "Approvals": f"{len([a for a in promotion['approvals'] if a['decision'] == 'approve'])}/{promotion['requiredApprovals']}"}})


def sync() -> None:
    """Follow executing promotions' rollouts to a final status."""
    with pc.core().STATE_LOCK:
        values = promotions()
        changed = []
        for promotion in values:
            if promotion.get("status") != "EXECUTING" or not promotion.get("rolloutId"):
                continue
            rollout = rollouts.find(promotion["rolloutId"])
            status = (rollout or {}).get("status")
            if status == "SUCCEEDED":
                promotion.update(status="PROMOTED", completedAt=pc.stamp())
                history(promotion, "rollout", "promoted", f"Rollout {promotion['rolloutId']} succeeded")
                changed.append(promotion)
            elif rollout is None or status in rollouts.TERMINAL:
                promotion.update(status="FAILED", completedAt=pc.stamp())
                history(promotion, "rollout", "failed", f"Rollout {promotion.get('rolloutId')} ended {status or 'missing'}")
                changed.append(promotion)
        if changed:
            save_promotions(values)
    for promotion in changed:
        pc.audit(f"promotion.{promotion['status'].lower()}", promotion["id"], f"{promotion['packageId']} -> {promotion['toStage']}",
                 identity={"name": "rollout-runner"}, team_id=promotion["teamId"],
                 outcome="success" if promotion["status"] == "PROMOTED" else "failure")
        notify(promotion, f"Promotion {promotion['status'].lower()}: {promotion['packageId']} → {promotion['toStage']}",
               "info" if promotion["status"] == "PROMOTED" else "critical")


def visible(identity: dict[str, Any], promotion: dict[str, Any]) -> bool:
    return pc.reads_team(identity, promotion.get("teamId"))


def load_one(promotion_id: str, identity: dict[str, Any], values: list[dict[str, Any]]) -> dict[str, Any]:
    promotion = next((value for value in values if value.get("id") == promotion_id), None)
    if promotion is None or not visible(identity, promotion):
        raise HTTPException(404, "Promotion not found")
    return promotion


def stage_for_environment(environment: str) -> dict[str, Any] | None:
    """The pipeline stage that deploys to ``environment`` (case-insensitive), if any."""
    wanted = str(environment or "").strip().casefold()
    return next((stage for stage in pipeline()["stages"] if str(stage.get("environment") or "").casefold() == wanted), None)


def request_promotion(identity: dict[str, Any], team: str, package_id: str, to_stage: str, comment: str = "") -> dict[str, Any]:
    """Create a promotion request (used by POST /promotions and the release API)."""
    stages = pipeline()["stages"]
    index = stage_index(to_stage)
    stage = stages[index]

    def refuse_second(values: list[dict[str, Any]]) -> None:
        if any(value.get("status") in OPEN and value.get("packageId") == package_id and value.get("toStage") == stage["name"]
               and value.get("teamId") == team for value in values):
            raise HTTPException(409, "An open promotion for this version and stage already exists")

    refuse_second(promotions())
    promotion = {"id": pc.new_id(), "packageId": package_id, "teamId": team,
                 "fromStage": stages[index - 1]["name"] if index else None, "toStage": stage["name"],
                 "targetEnvironment": stage["environment"], "comment": comment,
                 "requestedBy": pc.actor(identity), "requestedAt": pc.stamp(),
                 "requiredApprovals": int(stage.get("requiredApprovals", 1)), "approvals": [], "history": []}
    promotion["checks"] = run_checks(promotion)
    if not next((check["passed"] for check in promotion["checks"] if check["check"] == "package"), False):
        raise HTTPException(404, "Package not found for this team")
    promotion["status"] = "APPROVED" if promotion["requiredApprovals"] == 0 else "PENDING_APPROVAL"
    history(promotion, identity.get("name"), "requested", comment)
    with pc.core().STATE_LOCK:
        values = promotions()
        refuse_second(values)  # another operator, or a double click, was first while the checks ran
        values.append(promotion)
        save_promotions(values)
    pc.audit("promotion.request", promotion["id"], f"{package_id} -> {stage['name']}", identity=identity, team_id=team)
    notify(promotion, f"Promotion requested: {package_id} → {stage['name']}",
           "warning" if promotion["status"] == "PENDING_APPROVAL" else "info")
    if promotion["status"] == "PENDING_APPROVAL":
        notifications.notify(
            "approval", f"Approval needed: promote {package_id} to {stage['name']}", severity="warning",
            text=f"{promotion['requiredApprovals']} approval(s) required. Change control → My approvals.",
            fields={"Promotion": promotion["id"], "Team": team, "Requested by": identity.get("name"), "Comment": comment},
            approval={"type": "promotion", "id": promotion["id"], "teamId": team})
    return promotion


def cancel_promotion(promotion_id: str, identity: dict[str, Any], comment: str = "") -> dict[str, Any]:
    with pc.core().STATE_LOCK:
        values = promotions()
        promotion = load_one(promotion_id, identity, values)
        if promotion.get("status") not in {"PENDING_APPROVAL", "APPROVED"}:
            raise HTTPException(409, f"A {promotion.get('status')} promotion cannot be cancelled")
        promotion.update(status="CANCELLED", completedAt=pc.stamp())
        history(promotion, identity.get("name"), "cancelled", comment)
        save_promotions(values)
    pc.audit("promotion.cancel", promotion_id, comment, identity=identity, team_id=promotion["teamId"])
    return promotion


def execute_promotion(promotion_id: str, identity: dict[str, Any]) -> dict[str, Any]:
    """Start the rollout of an APPROVED promotion (used by POST /promotions/{id}/execute and the release API)."""
    with pc.core().STATE_LOCK:
        values = promotions()
        promotion = load_one(promotion_id, identity, values)
        if promotion.get("status") != "APPROVED":
            raise HTTPException(409, f"Only APPROVED promotions can be executed (this one is {promotion.get('status')})")
        promotion["checks"] = run_checks(promotion)
        failed = [check for check in promotion["checks"] if not check["passed"]]
        if failed:
            history(promotion, identity.get("name"), "checks-failed", "; ".join(f"{c['check']}: {c['detail']}" for c in failed))
            save_promotions(values)
            raise HTTPException(409, "Required checks failed: " + "; ".join(f"{c['check']}: {c['detail']}" for c in failed))
        stage = pipeline()["stages"][stage_index(promotion["toStage"])]
        settings = stage.get("rollout") or {}
        rollout = rollouts.create(rollouts.RolloutRequest(
            name=f"Promote {promotion['packageId']} to {stage['name']}", targetPackageId=promotion["packageId"],
            teamId=promotion["teamId"], deploymentIds=promotion["targetDeploymentIds"],
            **{key: value for key, value in settings.items() if key in rollouts.RolloutRequest.model_fields}),
            identity, promotion_id=promotion_id)
        promotion.update(status="EXECUTING", rolloutId=rollout["id"], executedAt=pc.stamp(), executedBy=pc.actor(identity))
        history(promotion, identity.get("name"), "executing", f"Rollout {rollout['id']}")
        save_promotions(values)
    pc.audit("promotion.execute", promotion_id, f"rollout {rollout['id']}", identity=identity, team_id=promotion["teamId"])
    return promotion


def register(router: APIRouter) -> None:
    @router.get("/promotion-pipeline")
    def get_pipeline(request: Request):
        pc.caller(request)
        return pipeline()

    @router.put("/promotion-pipeline")
    def put_pipeline(payload: PipelineRequest, request: Request):
        identity = pc.require_technology(request)
        names = [stage.name for stage in payload.stages]
        if len(set(names)) != len(names):
            raise HTTPException(422, "Stage names must be unique")
        if any(value.get("status") in OPEN for value in promotions()):
            raise HTTPException(409, "Finish or cancel open promotions before changing the pipeline")
        value = payload.model_dump()
        pc.save(PIPELINE_FILE, value)
        pc.audit("promotion.pipeline.update", "promotion-pipeline", " -> ".join(names), identity=identity)
        return value

    @router.get("/promotions")
    def list_promotions(request: Request, status: str | None = None):
        identity = pc.caller(request)
        values = [value for value in promotions() if visible(identity, value) and (not status or value.get("status") == status.upper())]
        return list(reversed(values))

    @router.get("/promotions/{promotion_id}")
    def get_promotion(promotion_id: str, request: Request):
        identity = pc.caller(request)
        return load_one(promotion_id, identity, promotions())

    @router.post("/promotions")
    def create_promotion(payload: PromotionRequest, request: Request):
        identity = pc.require_manager(request)
        team = pc.core().requested_asset_team(request, payload.teamId)
        return request_promotion(identity, team, payload.packageId, payload.toStage, payload.comment)

    def decide(promotion_id: str, decision: str, payload: DecisionRequest, request: Request) -> dict[str, Any]:
        identity = pc.caller(request)
        with pc.core().STATE_LOCK:
            values = promotions()
            promotion = load_one(promotion_id, identity, values)
            if promotion.get("status") != "PENDING_APPROVAL":
                raise HTTPException(409, f"Promotion is {promotion.get('status')}, not awaiting approval")
            if not can_approve(identity, promotion):
                raise HTTPException(403, f"Approvals require the Technology Team or the {APPROVER_ROLE} role")
            stage = pipeline()["stages"][stage_index(promotion["toStage"])]
            if same_person(identity, promotion["requestedBy"]) and not stage.get("allowSelfApproval"):
                raise HTTPException(403, "The requester cannot approve or reject their own promotion for this stage")
            if any(same_person(identity, approval["by"]) for approval in promotion["approvals"]):
                raise HTTPException(409, "You already recorded a decision for this promotion")
            promotion["approvals"].append({"by": pc.actor(identity), "decision": decision, "at": pc.stamp(), "comment": payload.comment})
            history(promotion, identity.get("name"), decision + "d" if decision == "approve" else "rejected", payload.comment)
            if decision == "reject":
                promotion.update(status="REJECTED", completedAt=pc.stamp())
            elif len([value for value in promotion["approvals"] if value["decision"] == "approve"]) >= promotion["requiredApprovals"]:
                promotion["status"] = "APPROVED"
            save_promotions(values)
        pc.audit(f"promotion.{decision}", promotion_id, payload.comment, identity=identity, team_id=promotion["teamId"])
        if promotion["status"] in {"APPROVED", "REJECTED"}:
            notify(promotion, f"Promotion {promotion['status'].lower()}: {promotion['packageId']} → {promotion['toStage']}")
        return promotion

    @router.post("/promotions/{promotion_id}/approve")
    def approve(promotion_id: str, request: Request, payload: DecisionRequest | None = None):
        return decide(promotion_id, "approve", payload or DecisionRequest(), request)

    @router.post("/promotions/{promotion_id}/reject")
    def reject(promotion_id: str, request: Request, payload: DecisionRequest | None = None):
        return decide(promotion_id, "reject", payload or DecisionRequest(), request)

    @router.post("/promotions/{promotion_id}/cancel")
    def cancel(promotion_id: str, request: Request, payload: DecisionRequest | None = None):
        identity = pc.require_manager(request)
        return cancel_promotion(promotion_id, identity, (payload or DecisionRequest()).comment)

    @router.post("/promotions/{promotion_id}/execute")
    def execute(promotion_id: str, request: Request):
        return execute_promotion(promotion_id, pc.require_manager(request))
