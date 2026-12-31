"""Staged (canary) rollouts with health gates and automatic rollback.

A rollout moves a set of RUNNING deployments of one application to a target
package version in waves. Each wave is upgraded with the Control Plane's own
version-change path (rolling on healthy local workers, new runtime generation
for remote agents), then *baked*: the wave must stay healthy for
``bakeSeconds`` and pass every gate:

* health: each deployment reports HEALTHY (DEGRADED optional) with a report
  newer than its upgrade,
* failed start: no deployment in the wave is FAILED,
* heartbeat: every remote machine in the wave is ONLINE,
* error rate / latency p95: activity-timing data since the wave started.

A failed gate rolls the upgraded deployments back to their previous package
(``autoRollback``) or stops the rollout for an operator decision. Operators
can promote a rollout waiting for approval, abort it, or roll it back.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import threading
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import maintenance, notifications
from . import prod_common as pc

ROLLOUTS_FILE = "rollouts.json"
ACTIVE = {"PENDING", "RUNNING", "WAITING_APPROVAL", "ROLLING_BACK"}
TERMINAL = {"SUCCEEDED", "ROLLED_BACK", "FAILED", "ABORTED", "ROLLBACK_FAILED"}
RETAIN = 300
EVENT_LIMIT = 200
RUN_LOCK = threading.Lock()
LOG = logging.getLogger(__name__)
LOOP = {"intervalSeconds": 2.0}
MAX_DEPLOYMENTS = 100


class GateConfig(BaseModel):
    requireHealthy: bool = True
    allowDegraded: bool = False
    requireHeartbeat: bool = True
    maxErrorRatePercent: float | None = Field(default=None, ge=0, le=100)
    maxLatencyP95Ms: float | None = Field(default=None, gt=0, le=86_400_000)
    minEvents: int = Field(default=20, ge=1, le=1_000_000)


class RolloutRequest(BaseModel):
    name: str = Field(default="", max_length=160)
    targetPackageId: str = Field(min_length=1, max_length=300)
    teamId: str | None = None
    deploymentIds: list[str] = Field(min_length=1, max_length=MAX_DEPLOYMENTS)
    strategy: Literal["canary", "staged", "all-at-once"] = "canary"
    canaryCount: int = Field(default=1, ge=1, le=100)
    batchSize: int | None = Field(default=None, ge=1, le=100)
    waves: list[list[str]] | None = None
    bakeSeconds: int = Field(default=120, ge=0, le=86_400)
    healthTimeoutSeconds: int = Field(default=300, ge=0, le=86_400)
    autoRollback: bool = True
    approvalBetweenWaves: bool = False
    gates: GateConfig = Field(default_factory=GateConfig)


class ActionRequest(BaseModel):
    comment: str = Field(default="", max_length=1000)
    rollback: bool = False


# ------------------------------------------------------------------- storage

def rollouts() -> list[dict[str, Any]]:
    return pc.load(ROLLOUTS_FILE, [])


def find(rollout_id: str) -> dict[str, Any] | None:
    return next((value for value in rollouts() if value.get("id") == rollout_id), None)


def store(updated: dict[str, Any]) -> None:
    """Persist a rollout; operator requests written meanwhile are preserved."""
    with pc.core().STATE_LOCK:
        values = rollouts()
        index = next((position for position, value in enumerate(values) if value.get("id") == updated["id"]), None)
        if index is None:
            values.append(updated)
        else:
            updated["request"] = values[index].get("request")
            values[index] = updated
        active = [value for value in values if value.get("status") in ACTIVE]
        finished = [value for value in values if value.get("status") not in ACTIVE]
        keep = {value["id"] for value in active} | {value["id"] for value in finished[-RETAIN:]}
        pc.save(ROLLOUTS_FILE, [value for value in values if value["id"] in keep])


def event(rollout: dict[str, Any], message: str, *, level: str = "info") -> None:
    rollout.setdefault("events", []).append({"time": pc.stamp(), "level": level, "message": message[:1000]})
    rollout["events"] = pc.bounded(rollout["events"], EVENT_LIMIT)
    rollout["updatedAt"] = pc.stamp()


def notify(rollout: dict[str, Any], title: str, severity: str = "info") -> None:
    try:
        notifications.enqueue(None, {"kind": "rollout", "severity": severity, "title": title,
                                     "text": f"Rollout {rollout.get('name')} to {rollout.get('targetPackageId')}: {rollout.get('status')}",
                                     "fields": {"Rollout": rollout["id"], "Application": rollout.get("applicationName"),
                                                "Deployments": len(rollout.get("deployments", {}))}})
    except Exception:
        LOG.exception("Rollout notification failed")


def audit(rollout: dict[str, Any], action: str, detail: str, outcome: str = "success") -> None:
    pc.audit(action, rollout["id"], detail, identity=rollout.get("createdBy"), team_id=rollout.get("teamId"), outcome=outcome)


# ---------------------------------------------------------------- validation

def build_waves(payload: RolloutRequest) -> list[list[str]]:
    ids = list(dict.fromkeys(payload.deploymentIds))
    if payload.waves:
        waves = [list(dict.fromkeys(wave)) for wave in payload.waves if wave]
        flat = [value for wave in waves for value in wave]
        if sorted(flat) != sorted(ids) or len(flat) != len(set(flat)):
            raise HTTPException(422, "Explicit waves must list every selected deployment exactly once")
        return waves
    if payload.strategy == "all-at-once":
        return [ids]
    first = ids[:payload.canaryCount] if payload.strategy == "canary" else []
    rest = ids[len(first):]
    size = payload.batchSize or (len(rest) or 1)
    return ([first] if first else []) + [rest[index:index + size] for index in range(0, len(rest), size)]


def active_rollout_for(deployment_id: str) -> dict[str, Any] | None:
    return next((value for value in rollouts() if value.get("status") in ACTIVE and deployment_id in value.get("deployments", {})), None)


def create(payload: RolloutRequest, identity: dict[str, Any], *, promotion_id: str | None = None) -> dict[str, Any]:
    core = pc.core()
    if not pc.is_technology(identity) and "Application Manager" not in (identity.get("roles") or []):
        raise HTTPException(403, "Application Viewer access is read-only")
    with core.STATE_LOCK:
        all_deployments = {item["id"]: item for item in core.read_json(core.DEPLOYMENTS_FILE, [])}
        selected = []
        for deployment_id in dict.fromkeys(payload.deploymentIds):
            item = all_deployments.get(deployment_id)
            if item is None or (not pc.is_technology(identity) and item.get("teamId", core.TECHNOLOGY_TEAM_ID) != identity.get("teamId")):
                raise HTTPException(404, f"Deployment {deployment_id} not found")
            selected.append(item)
        teams = {item.get("teamId", core.TECHNOLOGY_TEAM_ID) for item in selected}
        if len(teams) != 1:
            raise HTTPException(422, "All deployments in a rollout must belong to one team")
        team = teams.pop()
        if payload.teamId and payload.teamId != team:
            raise HTTPException(422, "teamId does not match the selected deployments")
        package = next((value for value in core.package_inventory() if value.get("packageId") == payload.targetPackageId
                        and value.get("teamId", core.TECHNOLOGY_TEAM_ID) == team), None)
        if package is None:
            raise HTTPException(404, "Target package not found for this team")
        environments = core.package_environments(package)
        problems = []
        for item in selected:
            label = item.get("application") or item["id"]
            if item.get("state") != "RUNNING":
                problems.append(f"{label} is {item.get('state')}; rollouts upgrade RUNNING deployments")
            if item.get("packageId") == package["packageId"]:
                problems.append(f"{label} already runs {package['packageId']}")
            if not core.same_application(package, item) or package.get("target") != item.get("target"):
                problems.append(f"{label} is a different application or deployment target")
            if item.get("environment") not in environments:
                problems.append(f"{label}: environment {item.get('environment')} is not in {package['packageId']}")
            else:
                _, missing = core.missing_deployment_secrets(item, item["environment"], package)
                if missing:
                    problems.append(f"{label}: configure secrets {', '.join(missing)} first")
            other = active_rollout_for(item["id"])
            if other:
                problems.append(f"{label} is already in rollout {other.get('name') or other['id']}")
        if problems:
            raise HTTPException(409, "; ".join(problems[:10]))
        waves = build_waves(payload)
        rollout = {
            "id": pc.new_id(), "name": payload.name.strip() or f"{package.get('applicationName')} → {package.get('version') or package['packageId']}",
            "applicationId": package.get("applicationId"), "applicationName": package.get("applicationName"), "teamId": team,
            "targetPackageId": package["packageId"], "strategy": payload.strategy,
            "bakeSeconds": payload.bakeSeconds, "healthTimeoutSeconds": payload.healthTimeoutSeconds,
            "autoRollback": payload.autoRollback, "approvalBetweenWaves": payload.approvalBetweenWaves,
            "gates": payload.gates.model_dump(), "status": "PENDING", "currentWave": 0,
            "waves": [{"index": index, "deploymentIds": wave, "status": "PENDING"} for index, wave in enumerate(waves)],
            "deployments": {item["id"]: {"application": item.get("application"), "dataPlaneId": pc.plane_of(item),
                                         "previousPackageId": item.get("packageId"), "status": "PENDING"} for item in selected},
            "createdBy": pc.actor(identity), "createdAt": pc.stamp(), "updatedAt": pc.stamp(), "events": [],
            "promotionId": promotion_id, "request": None, "handledRequest": None,
        }
        if pc.FREEZE_OVERRIDDEN.get():
            rollout["freezeOverriddenAt"] = pc.utcnow().isoformat()
        rollout["createdBy"].update(controlPlaneAccess=bool(identity.get("controlPlaneAccess")), teamKind=identity.get("teamKind"))
        event(rollout, f"Created with {len(waves)} wave(s) by {identity.get('name')}")
        store(rollout)
    audit(rollout, "rollout.create", f"{rollout['targetPackageId']} to {len(selected)} deployment(s) in {len(waves)} wave(s)")
    notify(rollout, f"Rollout started: {rollout['name']}")
    return rollout


# ----------------------------------------------------------------- execution

def change_version(deployment_id: str, package_id: str, identity: dict[str, Any]) -> None:
    """Move one deployment to ``package_id`` with the Control Plane's revert/upgrade path."""
    core = pc.core()
    request = pc.service_request(identity)
    with core.STATE_LOCK:
        item = pc.deployment(deployment_id)
        if item is None:
            raise HTTPException(404, "Deployment not found")
        if item.get("packageId") == package_id:
            return
        rolling = core.rolling_revert_applicable(item, None)
        running = item.get("state") == "RUNNING"
    payload = core.DeploymentConfigurationRequest(packageId=package_id, redeploy=running, rolling=rolling)
    if rolling:
        core.rolling_deployment_configuration(deployment_id, payload, request)
        return
    with core.STATE_LOCK:
        result = core.apply_deployment_configuration(deployment_id, payload, request, allow_version_change=True)
    core.run_process_plan(result)


def restart_if_needed(deployment_id: str, identity: dict[str, Any]) -> None:
    item = pc.deployment(deployment_id)
    if item and item.get("state") in {"FAILED", "STOPPED", "DEPLOYED"}:
        pc.core().lifecycle(deployment_id, "start", pc.service_request(identity))


def busy(deployment_id: str) -> bool:
    item = pc.deployment(deployment_id)
    return bool(item and pc.core().rollout_active(item))


def gate_check(rollout: dict[str, Any], wave: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """Return ("pass" | "fail" | "wait", gate results) for a baking wave."""
    core, gates = pc.core(), rollout.get("gates") or {}
    started = pc.parse_time(wave.get("bakeStartedAt")) or pc.utcnow()
    elapsed = (pc.utcnow() - started).total_seconds()
    deadline = max(int(rollout.get("bakeSeconds") or 0), int(rollout.get("healthTimeoutSeconds") or 0))
    results: list[dict[str, Any]] = []
    planes = {plane["id"]: plane for plane in core.data_plane_inventory()}
    items = {deployment_id: pc.deployment(deployment_id) for deployment_id in wave["deploymentIds"]}
    for deployment_id, item in items.items():
        if item is None or item.get("state") == "UNDEPLOYED":
            results.append({"gate": "failed-start", "deploymentId": deployment_id, "passed": False, "detail": "Deployment was removed"})
        elif item.get("state") == "FAILED":
            results.append({"gate": "failed-start", "deploymentId": deployment_id, "passed": False,
                            "detail": f"Deployment FAILED: {pc.text(item.get('lastError'), 300)}"})
        elif item.get("packageId") != rollout["targetPackageId"]:
            results.append({"gate": "version", "deploymentId": deployment_id, "passed": False,
                            "detail": f"Deployment now runs {item.get('packageId')}; it was changed outside the rollout"})
    if any(not result["passed"] for result in results):
        return "fail", results
    if elapsed < int(rollout.get("bakeSeconds") or 0):
        return "wait", [{"gate": "bake", "passed": None, "detail": f"Baking {int(elapsed)}/{rollout.get('bakeSeconds')} s"}]
    pending = False
    for deployment_id, item in items.items():
        upgraded = pc.parse_time(rollout["deployments"][deployment_id].get("upgradedAt"))
        local = pc.plane_of(item) == "localhost"
        if gates.get("requireHealthy", True):
            health = core.deployment_health(item)
            checked = pc.parse_time(health.get("checkedAt"))
            fresh = local or (checked is not None and upgraded is not None and checked >= upgraded)
            accepted = {"HEALTHY", "DEGRADED"} if gates.get("allowDegraded") else {"HEALTHY"}
            passed = health.get("status") in accepted and fresh
            if not passed and elapsed < deadline and health.get("status") not in {"UNHEALTHY"}:
                pending = True
                results.append({"gate": "health", "deploymentId": deployment_id, "passed": None,
                                "detail": f"Waiting for a fresh healthy report (now {health.get('status')})"})
            else:
                results.append({"gate": "health", "deploymentId": deployment_id, "passed": passed,
                                "detail": f"{health.get('status')}{'' if fresh else ' (no report since upgrade)'}: "
                                          f"{pc.text(health.get('message'), 200)}"})
        if gates.get("requireHeartbeat", True) and not local:
            plane = planes.get(pc.plane_of(item)) or {}
            online = plane.get("status") == "ONLINE"
            if not online and elapsed < deadline:
                pending = True
                results.append({"gate": "heartbeat", "deploymentId": deployment_id, "passed": None, "detail": "Waiting for the machine heartbeat"})
            else:
                results.append({"gate": "heartbeat", "deploymentId": deployment_id, "passed": online,
                                "detail": f"Machine {plane.get('id', pc.plane_of(item))} is {plane.get('status', 'UNKNOWN')}"})
    stats = pc.activity_window(wave["deploymentIds"], started)
    minimum = int(gates.get("minEvents") or 1)
    for name, key, limit in (("error-rate", "errorRatePercent", gates.get("maxErrorRatePercent")),
                             ("latency-p95", "p95Ms", gates.get("maxLatencyP95Ms"))):
        if limit is None:
            continue
        value = stats.get(key)
        if stats["count"] < minimum or value is None:
            results.append({"gate": name, "passed": True, "detail": f"Not enough activity data ({stats['count']} events, need {minimum})"})
        else:
            results.append({"gate": name, "passed": value <= float(limit), "detail": f"{value} (limit {limit}) over {stats['count']} events"})
    if any(result["passed"] is False for result in results):
        return "fail", results
    return ("wait" if pending else "pass"), results


def handle_request(rollout: dict[str, Any]) -> None:
    request = rollout.get("request")
    if not request or request.get("id") == (rollout.get("handledRequest") or {}).get("id"):
        return
    rollout["handledRequest"] = {"id": request["id"], "action": request.get("action")}
    action, who = request.get("action"), request.get("by")
    if action == "abort" and rollout["status"] in ACTIVE - {"ROLLING_BACK"}:
        if request.get("rollback"):
            rollout["status"] = "ROLLING_BACK"
            event(rollout, f"Aborted with rollback by {who}: {request.get('comment', '')}", level="warning")
        else:
            rollout["status"] = "ABORTED"
            event(rollout, f"Aborted by {who}: {request.get('comment', '')}", level="warning")
            notify(rollout, f"Rollout aborted: {rollout['name']}", "warning")
    elif action == "rollback" and rollout["status"] != "ROLLING_BACK":
        rollout["status"] = "ROLLING_BACK"
        event(rollout, f"Rollback requested by {who}: {request.get('comment', '')}", level="warning")
    elif action == "promote" and rollout["status"] == "WAITING_APPROVAL":
        rollout["status"] = "RUNNING"
        rollout["currentWave"] += 1
        rollout["waves"][rollout["currentWave"]]["status"] = "DEPLOYING"
        rollout["waves"][rollout["currentWave"] - 1]["approvedBy"] = who
        event(rollout, f"Wave {rollout['currentWave'] + 1} approved by {who}: {request.get('comment', '')}")


def fail(rollout: dict[str, Any], wave: dict[str, Any], reason: str) -> None:
    wave.update(status="FAILED", finishedAt=pc.stamp())
    event(rollout, f"Wave {wave['index'] + 1} failed: {reason}", level="error")
    if rollout.get("autoRollback", True):
        rollout["status"] = "ROLLING_BACK"
    else:
        rollout["status"] = "FAILED"
        audit(rollout, "rollout.fail", reason, outcome="failure")
        notify(rollout, f"Rollout failed: {rollout['name']}", "critical")


def freeze_for(rollout: dict[str, Any], deployment_id: str) -> dict[str, Any] | None:
    """The maintenance or calendar freeze that keeps this wave waiting, or None."""
    from . import change_control  # imported here: change_control imports this module
    item = pc.deployment(deployment_id)
    plane = pc.plane_of(item) if item else None
    window = maintenance.freezing(deployment_id=deployment_id, plane_id=plane)
    if window or not item:
        return window
    rule = change_control.freeze_rule(environment=item.get("environment"), plane_id=plane)
    overridden = pc.parse_time(rollout.get("freezeOverriddenAt"))
    if rule and overridden and overridden >= (pc.parse_time(rule.get("activeFrom")) or overridden):
        return None  # an operator overrode this freeze when the rollout was started or promoted
    return rule


def step(rollout: dict[str, Any]) -> bool:
    """Advance one rollout by one step; return True when something changed."""
    before = copy.deepcopy({key: rollout.get(key) for key in ("status", "currentWave", "waves", "deployments", "handledRequest")})
    handle_request(rollout)
    identity = rollout.get("createdBy") or {}
    status = rollout["status"]
    if status == "PENDING":
        rollout["status"] = "RUNNING"
        rollout["startedAt"] = pc.stamp()
        rollout["waves"][0]["status"] = "DEPLOYING"
        event(rollout, "Started")
    elif status == "RUNNING":
        wave = rollout["waves"][rollout["currentWave"]]
        if wave["status"] == "PENDING":
            wave["status"] = "DEPLOYING"
        if wave["status"] == "DEPLOYING":
            frozen = None
            for deployment_id in wave["deploymentIds"]:
                frozen = freeze_for(rollout, deployment_id)
                if frozen:
                    break
            if frozen:
                if wave.get("waitingFor") != frozen.get("id"):
                    wave["waitingFor"] = frozen.get("id")
                    event(rollout, f"Waiting for change freeze '{frozen.get('name')}' to end", level="warning")
            else:
                wave.pop("waitingFor", None)
                wave.setdefault("startedAt", pc.stamp())
                for deployment_id in wave["deploymentIds"]:
                    entry = rollout["deployments"][deployment_id]
                    if entry["status"] != "PENDING":
                        continue
                    if busy(deployment_id):
                        break  # a lifecycle action owns the workers; retry on the next tick
                    try:
                        change_version(deployment_id, rollout["targetPackageId"], identity)
                        entry.update(status="UPGRADED", upgradedAt=pc.utcnow().isoformat())
                        event(rollout, f"Upgraded {entry.get('application')} to {rollout['targetPackageId']}")
                    except Exception as error:
                        detail = pc.text(getattr(error, "detail", None) or error, 500)
                        entry.update(status="FAILED", error=detail, upgradedAt=pc.utcnow().isoformat())
                        fail(rollout, wave, f"{entry.get('application')}: {detail}")
                        break
                if rollout["status"] == "RUNNING" and all(rollout["deployments"][value]["status"] == "UPGRADED" for value in wave["deploymentIds"]):
                    wave.update(status="BAKING", bakeStartedAt=pc.utcnow().isoformat())
                    event(rollout, f"Wave {wave['index'] + 1} deployed; baking for {rollout.get('bakeSeconds')} s")
        elif wave["status"] == "BAKING":
            verdict, results = gate_check(rollout, wave)
            wave["gateResults"] = results
            if verdict == "fail":
                fail(rollout, wave, "; ".join(f"{result['gate']}: {result['detail']}" for result in results if result["passed"] is False)[:900])
            elif verdict == "pass":
                wave.update(status="PASSED", finishedAt=pc.stamp())
                event(rollout, f"Wave {wave['index'] + 1} passed its gates")
                if rollout["currentWave"] + 1 >= len(rollout["waves"]):
                    rollout.update(status="SUCCEEDED", finishedAt=pc.stamp())
                    event(rollout, "Rollout succeeded")
                    audit(rollout, "rollout.succeed", rollout["targetPackageId"])
                    notify(rollout, f"Rollout succeeded: {rollout['name']}")
                elif rollout.get("approvalBetweenWaves"):
                    rollout["status"] = "WAITING_APPROVAL"
                    event(rollout, f"Waiting for approval to start wave {rollout['currentWave'] + 2}")
                    notify(rollout, f"Rollout waiting for approval: {rollout['name']}", "warning")
                    notifications.notify(
                        "approval", f"Approval needed: next wave of {rollout['name']}", severity="warning",
                        text=f"Wave {rollout['currentWave'] + 1} passed its gates; promote to start wave "
                             f"{rollout['currentWave'] + 2}. Change control → My approvals.",
                        fields={"Rollout": rollout["id"], "Version": rollout.get("targetPackageId"), "Team": rollout.get("teamId")},
                        approval={"type": "rollout", "id": rollout["id"], "teamId": rollout.get("teamId")})
                else:
                    rollout["currentWave"] += 1
                    rollout["waves"][rollout["currentWave"]]["status"] = "DEPLOYING"
    elif status == "ROLLING_BACK":
        errors = []
        for deployment_id, entry in rollout["deployments"].items():
            if entry["status"] not in {"UPGRADED", "FAILED"} or not entry.get("previousPackageId"):
                continue
            if busy(deployment_id):
                return False  # a lifecycle action owns the workers; retry on the next tick
            item = pc.deployment(deployment_id) or {}
            current, stopped = item.get("packageId"), item.get("state") == "STOPPED"
            if current not in {rollout.get("targetPackageId"), entry["previousPackageId"]}:
                # Rolling back an old rollout must not overwrite a version
                # deployed since (a later rollout, upgrade or revert).
                entry.update(status="ROLLBACK_SKIPPED", skippedAt=pc.stamp())
                event(rollout, f"Skipped {entry.get('application')}: it now runs {current or 'no package'}, "
                               f"not {rollout.get('targetPackageId')}", level="warning")
                continue
            try:
                change_version(deployment_id, entry["previousPackageId"], identity)
                if not stopped:  # someone stopped it after the rollout: restore the version only
                    restart_if_needed(deployment_id, identity)
                entry.update(status="ROLLED_BACK", rolledBackAt=pc.stamp())
                event(rollout, f"Rolled back {entry.get('application')} to {entry['previousPackageId']}")
            except Exception as error:
                detail = pc.text(getattr(error, "detail", None) or error, 500)
                entry.update(status="ROLLBACK_FAILED", error=detail)
                errors.append(f"{entry.get('application')}: {detail}")
        for wave in rollout["waves"]:
            if wave["status"] in {"PENDING", "DEPLOYING", "BAKING"}:
                wave["status"] = "SKIPPED"
        rollout.update(status="ROLLBACK_FAILED" if errors else "ROLLED_BACK", finishedAt=pc.stamp())
        event(rollout, "Rollback failed: " + "; ".join(errors) if errors else "Rollback completed",
              level="error" if errors else "warning")
        audit(rollout, "rollout.rollback", "; ".join(errors) or "completed", outcome="failure" if errors else "success")
        notify(rollout, f"Rollout {'rollback failed' if errors else 'rolled back'}: {rollout['name']}", "critical")
    after = {key: rollout.get(key) for key in ("status", "currentWave", "waves", "deployments", "handledRequest")}
    return before != after


def tick() -> int:
    """Advance every active rollout as far as it can go now. Returns steps taken."""
    steps = 0
    with RUN_LOCK:
        for rollout_id in [value["id"] for value in rollouts() if value.get("status") in ACTIVE
                           or (value.get("request") and value["request"].get("id") != (value.get("handledRequest") or {}).get("id"))]:
            for _ in range(50):
                rollout = find(rollout_id)
                if rollout is None:
                    break
                if rollout.get("status") not in ACTIVE and not rollout.get("request"):
                    break
                try:
                    changed = step(rollout)
                except Exception as error:  # never leave a rollout silently stuck
                    LOG.exception("Rollout step failed")
                    event(rollout, f"Internal error: {type(error).__name__}: {pc.text(error, 300)}", level="error")
                    rollout["status"] = "FAILED"
                    changed = True
                store(rollout)
                if not changed:
                    break
                steps += 1
                if rollout["status"] not in ACTIVE:
                    break
    return steps


async def loop() -> None:
    while True:
        await asyncio.sleep(LOOP["intervalSeconds"])
        try:
            await asyncio.to_thread(tick)
        except Exception:
            LOG.exception("Rollout runner failed")


def request_action(rollout_id: str, action: str, payload: ActionRequest, http_request: Request) -> dict[str, Any]:
    identity = pc.caller(http_request)
    with pc.core().STATE_LOCK:
        values = rollouts()
        rollout = next((value for value in values if value.get("id") == rollout_id), None)
        if rollout is None or (not pc.is_technology(identity) and rollout.get("teamId") != identity.get("teamId")):
            raise HTTPException(404, "Rollout not found")
        if not pc.is_technology(identity) and "Application Manager" not in (identity.get("roles") or []):
            raise HTTPException(403, "Application Viewer access is read-only")
        allowed = {"promote": {"WAITING_APPROVAL"}, "abort": ACTIVE - {"ROLLING_BACK"},
                   "rollback": (ACTIVE | {"SUCCEEDED", "FAILED", "ABORTED"}) - {"ROLLING_BACK"}}[action]
        if rollout.get("status") not in allowed:
            raise HTTPException(409, f"Cannot {action} a rollout in {rollout.get('status')} state")
        pending = rollout.get("request")
        if pending and pending.get("id") != (rollout.get("handledRequest") or {}).get("id"):
            raise HTTPException(409, "Another operator request is still being processed")
        if action == "rollback" and rollout.get("status") in TERMINAL:
            # Two runners must never drive the same deployment.
            other = next((value for value in values if value.get("id") != rollout_id and value.get("status") in ACTIVE
                          and set(value.get("deployments") or {}) & set(rollout.get("deployments") or {})), None)
            if other:
                raise HTTPException(409, f"Rollout {other.get('name') or other['id']} is changing these deployments; "
                                         "wait for it to finish before rolling back")
        rollout["request"] = {"id": pc.new_id(), "action": action, "by": identity.get("name"), "at": pc.stamp(),
                              "comment": payload.comment, "rollback": payload.rollback}
        if action == "promote" and pc.FREEZE_OVERRIDDEN.get():
            rollout["freezeOverriddenAt"] = pc.utcnow().isoformat()
        pc.save(ROLLOUTS_FILE, values)
    pc.audit(f"rollout.{action}", rollout_id, payload.comment, identity=identity, team_id=rollout.get("teamId"))
    if action == "rollback" and rollout.get("status") in TERMINAL:
        # Terminal rollouts are not ticked as active; mark for the runner.
        with pc.core().STATE_LOCK:
            values = rollouts()
            stored = next(value for value in values if value.get("id") == rollout_id)
            stored["status"] = "ROLLING_BACK"
            stored["handledRequest"] = {"id": stored["request"]["id"], "action": "rollback"}
            event(stored, f"Rollback requested by {identity.get('name')}: {payload.comment}", level="warning")
            pc.save(ROLLOUTS_FILE, values)
    return find(rollout_id) or rollout


def public(rollout: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in rollout.items() if key not in {"handledRequest"}}


def register(router: APIRouter) -> None:
    @router.get("/rollouts")
    def list_rollouts(request: Request, status: str | None = None):
        identity = pc.caller(request)
        values = [value for value in rollouts() if pc.reads_team(identity, value.get("teamId"))]
        if status:
            values = [value for value in values if value.get("status") == status.upper()]
        return [public(value) for value in reversed(values)]

    @router.post("/rollouts")
    def create_rollout(payload: RolloutRequest, request: Request):
        return public(create(payload, pc.caller(request)))

    @router.get("/rollouts/{rollout_id}")
    def get_rollout(rollout_id: str, request: Request):
        identity = pc.caller(request)
        rollout = find(rollout_id)
        if rollout is None or not pc.reads_team(identity, rollout.get("teamId")):
            raise HTTPException(404, "Rollout not found")
        return public(rollout)

    @router.post("/rollouts/{rollout_id}/promote")
    def promote_rollout(rollout_id: str, request: Request, payload: ActionRequest | None = None):
        return public(request_action(rollout_id, "promote", payload or ActionRequest(), request))

    @router.post("/rollouts/{rollout_id}/abort")
    def abort_rollout(rollout_id: str, request: Request, payload: ActionRequest | None = None):
        return public(request_action(rollout_id, "abort", payload or ActionRequest(), request))

    @router.post("/rollouts/{rollout_id}/rollback")
    def rollback_rollout(rollout_id: str, request: Request, payload: ActionRequest | None = None):
        return public(request_action(rollout_id, "rollback", payload or ActionRequest(), request))
