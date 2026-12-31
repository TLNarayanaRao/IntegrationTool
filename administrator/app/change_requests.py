"""Change requests: approved, ticketed and optionally scheduled deployment changes.

A change request (CR) bundles one or more actions on existing deployments of
one team - ``start``, ``stop``, ``restart``, ``redeploy`` (apply the saved
configuration), ``upgrade`` (to another package version), ``revert`` (roll back
to an earlier revision: package version *and* configuration) and
``undeploy`` - with a title, change ticket, release notes, risk and rollback
plan.

* **Dry run.** ``POST /plan`` (no state change) and every CR carry a plan:
  per action whether it is eligible and why not (state, secrets, rollout in
  progress, change freeze at the planned time, package/environment checks) and
  warnings such as listener-port conflicts on the machine.
* **Four-eyes approval.** Changes touching a protected environment need the
  policy's number of approvals from distinct approvers (Technology Team or the
  team's ``Release Approver`` role); the requester cannot approve their own
  change unless the policy allows it. Every decision is recorded with who and
  when, audited and written to the hash-chained ledger.
* **Scheduling.** ``scheduledFor`` defers execution: the scheduler runs an
  approved CR at that time with the requester's permissions. A change freeze
  defers it (retried until ``notAfter``); after ``notAfter`` it expires.
* **Execution** runs the actions in order through the Control Plane's own
  lifecycle, configuration, version-change and revert paths, re-checking each
  action first. ``stopOnFailure`` skips the rest after a failure. Only a
  Technology Team operator can execute through a freeze (``emergency`` with a
  reason; audited).
"""
from __future__ import annotations

import threading
from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import change_control as cc
from . import notifications, promotions, release_insight, rollouts
from . import prod_common as pc

REQUESTS_FILE = "change-requests.json"
RETAIN = 2000
OPEN = {"PENDING_APPROVAL", "APPROVED", "EXECUTING"}
FINAL = {"COMPLETED", "FAILED", "PARTIALLY_FAILED", "REJECTED", "CANCELLED", "EXPIRED"}
LIFECYCLE = {"start", "stop", "restart", "undeploy"}
VERSIONED = {"upgrade", "revert"}
STARTS = {"start", "restart", "redeploy", "upgrade", "revert"}
HISTORY_LIMIT = 200
_TICK = threading.Lock()
_RUNNING: set[str] = set()  # changes this process executes; changed under STATE_LOCK


class ActionSpec(BaseModel):
    deploymentId: str = Field(min_length=1, max_length=160)
    action: Literal["start", "stop", "restart", "redeploy", "upgrade", "revert", "undeploy"]
    packageId: str | None = Field(default=None, max_length=300)
    revision: int | None = Field(default=None, ge=1)


class PlanRequest(BaseModel):
    actions: list[ActionSpec] = Field(min_length=1, max_length=200)
    scheduledFor: str | None = None


class ChangeRequestCreate(PlanRequest):
    title: pc.Name = Field(min_length=1, max_length=160)
    ticket: str = Field(default="", max_length=120)
    releaseNotes: str = Field(default="", max_length=8000)
    rollbackPlan: str = Field(default="", max_length=4000)
    risk: Literal["low", "medium", "high"] = "medium"
    notAfter: str | None = None
    autoExecute: bool = True
    stopOnFailure: bool = True
    teamId: str | None = None


class DecisionRequest(BaseModel):
    comment: str = Field(default="", max_length=2000)


class ExecuteRequest(BaseModel):
    comment: str = Field(default="", max_length=2000)
    emergency: bool = False
    emergencyReason: str = Field(default="", max_length=500)


# ------------------------------------------------------------------- storage

def requests() -> list[dict[str, Any]]:
    return pc.load(REQUESTS_FILE, [])


def save(values: list[dict[str, Any]]) -> None:
    open_ids = {value["id"] for value in values if value.get("status") in OPEN}
    closed = [value for value in values if value["id"] not in open_ids]
    keep = open_ids | {value["id"] for value in closed[-RETAIN:]}
    pc.save(REQUESTS_FILE, [value for value in values if value["id"] in keep])


def update(change_id: str, mutate) -> dict[str, Any]:
    """Apply ``mutate(record)`` under STATE_LOCK and persist; returns the stored record."""
    with pc.core().STATE_LOCK:
        values = requests()
        record = next((value for value in values if value.get("id") == change_id), None)
        if record is None:
            raise HTTPException(404, "Change request not found")
        mutate(record)
        save(values)
        return record


def history(record: dict[str, Any], actor: str, event: str, detail: str = "") -> None:
    record.setdefault("history", []).append({"time": pc.stamp(), "actor": pc.text(actor, 200), "event": event, "detail": pc.text(detail)})
    record["history"] = pc.bounded(record["history"], HISTORY_LIMIT)
    record["updatedAt"] = pc.stamp()


def needed_packages() -> dict[tuple[str, str], dict[str, Any]]:
    """The open change that needs a package, by (team id, package id)."""
    output: dict[tuple[str, str], dict[str, Any]] = {}
    for record in requests():
        if record.get("status") in OPEN:
            for row in record.get("plan") or []:
                # An upgrade names its version; a revert may bring back the version of its revision.
                for package_id in (row.get("packageId"), (row.get("target") or {}).get("packageId")):
                    if package_id:
                        output.setdefault((record.get("teamId") or pc.core().TECHNOLOGY_TEAM_ID, package_id), record)
    return output


def visible(identity: dict[str, Any], record: dict[str, Any]) -> bool:
    return pc.reads_team(identity, record.get("teamId"))


def summary(record: dict[str, Any]) -> dict[str, Any]:
    approvals = [value for value in record.get("approvals") or [] if value.get("decision") == "approve"]
    return {"id": record["id"], "title": record.get("title"), "ticket": record.get("ticket"), "status": record.get("status"),
            "risk": record.get("risk"), "teamId": record.get("teamId"), "scheduledFor": record.get("scheduledFor"),
            "notAfter": record.get("notAfter"), "requestedBy": (record.get("requestedBy") or {}).get("name"),
            "requestedAt": record.get("requestedAt"), "approvals": len(approvals), "requiredApprovals": record.get("requiredApprovals", 0),
            "protected": record.get("protected", False), "actions": len(record.get("actions") or []),
            "applications": sorted({str(row.get("application") or "") for row in record.get("plan") or [] if row.get("application")})[:10],
            "environments": sorted({str(row.get("environment") or "") for row in record.get("plan") or [] if row.get("environment")})}


def notify(record: dict[str, Any], title: str, severity: str = "info") -> None:
    try:
        notifications.enqueue(None, {"kind": "change", "severity": severity, "title": title,
                                     "text": f"{record.get('title')} ({record.get('ticket') or 'no ticket'}): {record.get('status')}",
                                     "fields": {"Change": record["id"], "Requested by": (record.get("requestedBy") or {}).get("name"),
                                                "Actions": len(record.get("actions") or [])}})
    except Exception:  # notifications are best effort
        cc.LOG.exception("Change notification failed")


def executor_identity(identity: dict[str, Any]) -> dict[str, Any]:
    stored = pc.actor(identity)
    stored.update(controlPlaneAccess=bool(identity.get("controlPlaneAccess")), teamKind=identity.get("teamKind"))
    return stored


# ---------------------------------------------------------------------- plan

def configured_secret_names(item: dict[str, Any]) -> set[str]:
    try:
        values = pc.core().deployment_secret_values(item["id"])
    except Exception:  # an unreadable secret store reports no names
        return set()
    return {name for name, value in values.items() if value}


def plan_action(spec: dict[str, Any], identity: dict[str, Any], *, moment=None, ignore_freeze: bool = False,
                deployments: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    core = pc.core()
    deployment_id, action = spec["deploymentId"], spec["action"]
    row: dict[str, Any] = {"deploymentId": deployment_id, "action": action, "packageId": spec.get("packageId"),
                           "revision": spec.get("revision"), "problems": [], "warnings": []}
    item = (deployments or {}).get(deployment_id) if deployments is not None else pc.deployment(deployment_id)
    if item is None or item.get("state") == "UNDEPLOYED" or not pc.reads_team(identity, item.get("teamId")):
        row["problems"].append("Deployment not found")
        row["eligible"] = False
        return row
    team = item.get("teamId", core.TECHNOLOGY_TEAM_ID)
    row.update(application=item.get("application"), environment=item.get("environment"), dataPlaneId=pc.plane_of(item),
               state=item.get("state"), currentPackageId=item.get("packageId"), teamId=team, protected=cc.protected(item.get("environment")))
    if not pc.can_write(identity, item):
        row["problems"].append("Application Viewer access is read-only")
    problems, warnings = row["problems"], row["warnings"]
    target_package, target_environment = core.deployment_package(item), item.get("environment")
    if action in LIFECYCLE:
        allowed = core.ALLOWED_ACTIONS.get(action, set())
        if item.get("state") not in allowed:
            problems.append(f"Cannot {action} a deployment in {item.get('state')} state")
        row["summary"] = f"{action} {item.get('application')} ({item.get('state')})"
    elif action == "redeploy":
        if item.get("state") != "RUNNING":
            problems.append(f"Redeploy applies the saved configuration to RUNNING deployments; this one is {item.get('state')}")
        elif not item.get("configurationPending"):
            warnings.append("No saved configuration is pending; workers are restarted with the same configuration")
        row["summary"] = f"redeploy {item.get('application')} with its saved configuration"
    elif action == "upgrade":
        target_package = release_insight.team_package(spec.get("packageId") or "", team)
        if not spec.get("packageId"):
            problems.append("Choose the package version to deploy")
        elif target_package is None:
            problems.append(f"Package {spec.get('packageId')} is not in the team's repository")
        else:
            if item.get("packageId") == target_package["packageId"]:
                problems.append(f"Already runs {target_package['packageId']}")
            if not core.same_application(target_package, item) or target_package.get("target") != item.get("target"):
                problems.append("The package is a different application or deployment target")
            if target_environment not in core.package_environments(target_package):
                problems.append(f"Environment {target_environment} is not in {target_package['packageId']}")
        row["summary"] = f"{item.get('packageId')} → {spec.get('packageId')}"
    elif action == "revert":
        state = release_insight.folded_state(deployment_id, spec.get("revision") or 0) if spec.get("revision") else None
        if state is None:
            problems.append(f"Revision {spec.get('revision')} is not in the retained history")
        else:
            target_environment = state.get("environment") or target_environment
            package_id = state.get("packageId") or item.get("packageId")
            target_package = release_insight.team_package(package_id, team)
            if target_package is None:
                problems.append(f"Package {package_id} of revision {spec.get('revision')} is no longer in the repository")
            elif target_environment not in core.package_environments(target_package):
                problems.append(f"Environment {target_environment} is not in {package_id}")
            row["target"] = state
            row["summary"] = f"roll back to revision {spec.get('revision')}: {item.get('packageId')} → {package_id}"
            if package_id == item.get("packageId") and all(state.get(key) == value for key, value in (
                    ("environment", item.get("environment")), ("instances", item.get("desiredInstances")))):
                warnings.append("The revision runs the same version and environment as now; only its settings are restored")
    moving = bool(target_environment) and target_environment != item.get("environment")
    if moving:  # a revert into another environment is a change to that environment too
        row["targetEnvironment"] = target_environment
        row["protected"] = row["protected"] or cc.protected(target_environment)
        warnings.append(f"Moves the deployment from {item.get('environment')} to {target_environment}")
    needs_secrets = action in {"start", "restart", "upgrade", "revert"} or (action == "redeploy" and item.get("state") == "RUNNING")
    if needs_secrets and target_package is not None and target_environment:
        _, missing = core.missing_deployment_secrets(item, target_environment, target_package)
        if missing:
            problems.append(f"Configure secrets first: {', '.join(missing)}")
    other = rollouts.active_rollout_for(deployment_id)
    if other:
        problems.append(f"Staged rollout {other.get('name') or other['id']} manages this deployment")
    elif core.rollout_active(item):
        warnings.append("A worker operation is in progress; the action waits until it completes")
    if action != "stop":  # stopping is always allowed as a mitigation
        freeze = cc.any_freeze(item, moment) or (cc.any_freeze({**item, "environment": target_environment}, moment) if moving else None)
        if freeze:
            row["freeze"] = freeze
            text = f"Change freeze '{freeze.get('name')}' until {freeze.get('until')}"
            (warnings if ignore_freeze else problems).append(text + (" (emergency override)" if ignore_freeze else ""))
    if action in STARTS and target_package is not None:
        clashes = release_insight.port_conflicts_for(item, package=target_package, environment=target_environment)
        if clashes:
            row["portConflicts"] = clashes
            warnings.extend(f"Port {clash['port']} ({clash['key']}) is used by running {clash.get('application')} · {clash.get('environment')}"
                            for clash in clashes[:5])
    row["eligible"] = not problems
    return row


def make_plan(actions: list[dict[str, Any]], identity: dict[str, Any], *, moment=None, ignore_freeze: bool = False) -> list[dict[str, Any]]:
    deployments = {item["id"]: item for item in pc.core().read_json(pc.core().DEPLOYMENTS_FILE, [])}
    rows = []
    for index, spec in enumerate(actions):
        row = plan_action(spec, identity, moment=moment, ignore_freeze=ignore_freeze, deployments=deployments)
        row["index"] = index
        rows.append(row)
    seen: dict[str, int] = {}
    for row in rows:
        if row["deploymentId"] in seen:
            row["warnings"].append(f"Also changed by action {seen[row['deploymentId']] + 1}; actions run in order")
        seen.setdefault(row["deploymentId"], row["index"])
    return rows


def approvals_needed(rows: list[dict[str, Any]]) -> tuple[bool, int]:
    current = cc.policy()
    is_protected = any(row.get("protected") for row in rows)
    return is_protected, int(current["requiredApprovals"] if is_protected else current.get("unprotectedApprovals", 0))


def scheduled_moment(value: str | None, field: str = "scheduledFor"):
    if not value:
        return None
    moment = pc.require_date(value, field)
    limit = int(cc.policy().get("maxScheduleDays") or 90)
    if moment > pc.utcnow() + timedelta(days=limit):
        raise HTTPException(422, f"{field} can be at most {limit} days ahead")
    return moment


def plan_document(payload: PlanRequest, identity: dict[str, Any]) -> dict[str, Any]:
    moment = scheduled_moment(payload.scheduledFor)
    if moment and moment <= pc.utcnow():
        moment = None  # a time that has passed means now: the freezes of now decide, not those of back then
    rows = make_plan([spec.model_dump() for spec in payload.actions], identity, moment=moment)
    is_protected, required = approvals_needed(rows)
    teams = sorted({row.get("teamId") for row in rows if row.get("teamId")})
    return {"plannedAt": pc.stamp(), "evaluatedFor": (moment or pc.utcnow()).isoformat(), "actions": rows,
            "eligible": sum(row["eligible"] for row in rows), "blocked": sum(not row["eligible"] for row in rows),
            "warnings": sum(len(row["warnings"]) for row in rows), "protected": is_protected, "requiredApprovals": required,
            "teams": teams, "ticketRequired": bool(is_protected and cc.policy().get("requireTicket"))}


# ----------------------------------------------------------------- execution

def run_revert(deployment_id: str, revision: int, identity: dict[str, Any]) -> str:
    core = pc.core()
    state = release_insight.folded_state(deployment_id, revision)
    if state is None:
        raise HTTPException(404, f"Revision {revision} is not in the retained history")
    item = pc.deployment(deployment_id) or {}
    steps = []
    if state.get("packageId") and state["packageId"] != item.get("packageId"):
        rollouts.change_version(deployment_id, state["packageId"], identity)
        steps.append(f"version {item.get('packageId')} → {state['packageId']}")
        item = pc.deployment(deployment_id) or {}
    current = {"environment": item.get("environment"), "instances": item.get("desiredInstances"),
               "healthCheckEnabled": item.get("healthCheckEnabled", True), "starterStates": item.get("starterStates", {})}
    if any(key in state and state[key] != value for key, value in current.items()):
        core.revert_deployment_action(deployment_id, {"revision": revision}, pc.service_request(identity, approved=True))
        steps.append(f"configuration of revision {revision}")
    return "Restored " + (" and ".join(steps) if steps else "nothing (already at that revision)")


def run_action(spec: dict[str, Any], identity: dict[str, Any]) -> str:
    core = pc.core()
    deployment_id, action = spec["deploymentId"], spec["action"]
    request = pc.service_request(identity)
    if action in LIFECYCLE:
        result = core.lifecycle(deployment_id, action, request)
        return pc.text((result or {}).get("message") if isinstance(result, dict) else "", 500) or f"{action} requested"
    if action == "redeploy":
        item = pc.deployment(deployment_id) or {}
        rolling = core.rolling_revert_applicable(item, None)
        core.update_deployment_configuration(deployment_id, core.DeploymentConfigurationRequest(redeploy=True, rolling=rolling), request)
        return "Saved configuration redeployed" + (" (rolling)" if rolling else "")
    if action == "upgrade":
        before = (pc.deployment(deployment_id) or {}).get("packageId")
        rollouts.change_version(deployment_id, spec["packageId"], identity)
        return f"Version changed {before} → {spec['packageId']}"
    if action == "revert":
        return run_revert(deployment_id, int(spec["revision"]), identity)
    raise HTTPException(400, f"Unsupported action {action}")


def approval_problem(record: dict[str, Any], row: dict[str, Any]) -> str | None:
    """Why the approvals of ``record`` no longer cover this action, or None.

    The deployment can have moved into a protected environment after the change
    was approved for an unprotected one."""
    if record.get("protected") or not row.get("protected"):
        return None
    needed = int(cc.policy().get("requiredApprovals") or 0)
    given = sum(value.get("decision") == "approve" for value in record.get("approvals") or [])
    if given >= needed:
        return None
    return (f"The deployment is now in protected environment {row.get('targetEnvironment') or row.get('environment')}: this change "
            f"has {given} of {needed} approvals. Create a new change request.")


def execute(change_id: str, identity: dict[str, Any], *, trigger: str, emergency: str = "", comment: str = "") -> dict[str, Any]:
    """Claim an APPROVED change, run its actions and record the outcome.

    Whatever goes wrong after the claim, the change ends in a final state; one whose
    outcome cannot be stored is closed by the next ``tick``."""
    claimed: dict[str, Any] = {}

    def claim(record: dict[str, Any]) -> None:
        if record.get("status") != "APPROVED":
            raise HTTPException(409, f"Only APPROVED changes can be executed (this one is {record.get('status')})")
        not_after = pc.parse_time(record.get("notAfter"))
        if not_after and pc.utcnow() > not_after:
            raise HTTPException(409, "The change's execution window has ended")
        record.update(status="EXECUTING", executionStartedAt=pc.stamp(), executedBy=pc.actor(identity), trigger=trigger,
                      emergencyOverride=emergency or None, results=[])
        history(record, identity.get("name") or trigger, "executing", (f"emergency: {emergency}; " if emergency else "") + comment)
        claimed.update(record)
        _RUNNING.add(change_id)

    try:
        update(change_id, claim)
        return run_claimed(claimed, identity, trigger=trigger, emergency=emergency)
    finally:
        if claimed:  # not when the claim was refused: another execution may be running
            with pc.core().STATE_LOCK:
                _RUNNING.discard(change_id)


def run_actions(claimed: dict[str, Any], identity: dict[str, Any], results: list[dict[str, Any]], emergency: str) -> None:
    """Run the actions in order, appending one result each to ``results``."""
    change_id = claimed["id"]
    if emergency:
        pc.audit("change-request.freeze-override", change_id, emergency, identity=identity, team_id=claimed.get("teamId"))
    failed = False
    for spec in claimed.get("actions") or []:
        result = {"deploymentId": spec["deploymentId"], "action": spec["action"], "startedAt": pc.stamp()}
        if failed and claimed.get("stopOnFailure", True):
            result.update(status="SKIPPED", detail="Skipped after an earlier failure")
        else:
            try:
                check = plan_action(spec, identity, ignore_freeze=bool(emergency))
                unapproved = approval_problem(claimed, check)
                if not check["eligible"] or unapproved:
                    result.update(status="FAILED", detail="; ".join([*check["problems"], *([unapproved] if unapproved else [])])[:1000])
                else:
                    result.update(status="SUCCEEDED", detail=run_action(spec, identity))
            except HTTPException as error:
                result.update(status="FAILED", detail=pc.text(error.detail, 1000))
            except Exception as error:  # a runtime adapter failure is recorded, not raised
                cc.LOG.exception("Change %s action failed", change_id)
                result.update(status="FAILED", detail=pc.text(error, 1000))
            failed = failed or result["status"] == "FAILED"
        result["finishedAt"] = pc.stamp()
        results.append(result)
        update(change_id, lambda record, rows=list(results): record.update(results=rows, updatedAt=pc.stamp()))


def run_claimed(claimed: dict[str, Any], identity: dict[str, Any], *, trigger: str, emergency: str) -> dict[str, Any]:
    change_id, actions = claimed["id"], claimed.get("actions") or []
    results: list[dict[str, Any]] = []
    problem = ""
    try:
        run_actions(claimed, identity, results, emergency)
    except Exception as error:  # e.g. the progress or the audit entry cannot be stored: run nothing more
        cc.LOG.exception("Change %s stopped", change_id)
        problem = f"Execution stopped: {pc.text(error, 500)}"
        results += [{"deploymentId": spec.get("deploymentId"), "action": spec.get("action"), "status": "SKIPPED", "detail": problem,
                     "finishedAt": pc.stamp()} for spec in actions[len(results):]]
    succeeded = sum(value["status"] == "SUCCEEDED" for value in results)
    status = "COMPLETED" if succeeded == len(results) else ("PARTIALLY_FAILED" if succeeded else "FAILED")

    def finish(record: dict[str, Any]) -> None:
        record.update(status=status, results=results, completedAt=pc.stamp())
        history(record, identity.get("name") or trigger, status.lower(), f"{succeeded}/{len(results)} action(s) succeeded" + (f". {problem}" if problem else ""))

    record = update(change_id, finish)
    pc.audit(f"change-request.{status.lower()}", change_id, f"{record.get('title')}: {succeeded}/{len(results)} succeeded",
             identity=identity, team_id=record.get("teamId"), outcome="success" if status == "COMPLETED" else "failure")
    notify(record, f"Change {status.lower().replace('_', ' ')}: {record.get('title')}", "info" if status == "COMPLETED" else "critical")
    return record


def tick() -> int:
    """Expire, defer or run scheduled changes. Returns the number executed."""
    if not _TICK.acquire(blocking=False):
        return 0
    try:
        now = pc.utcnow()
        due, expired, executing = [], [], []
        for record in requests():
            status = record.get("status")
            not_after = pc.parse_time(record.get("notAfter"))
            if status in {"PENDING_APPROVAL", "APPROVED"} and not_after and now > not_after:
                expired.append(record["id"])
            elif status == "APPROVED" and record.get("autoExecute", True) and record.get("scheduledFor"):
                moment = pc.parse_time(record.get("scheduledFor"))
                if moment and moment <= now:
                    due.append(record)
            elif status == "EXECUTING":
                executing.append(record["id"])
        # After a downtime several changes are due at once: run them in the planned order, not in the order they were created.
        due.sort(key=lambda record: pc.parse_time(record["scheduledFor"]))
        for change_id in expired:
            def expire(record: dict[str, Any]) -> None:
                if record.get("status") in {"PENDING_APPROVAL", "APPROVED"}:
                    record.update(status="EXPIRED", completedAt=pc.stamp())
                    history(record, "scheduler", "expired", "The execution window ended before the change ran")
            record = update(change_id, expire)
            pc.audit("change-request.expire", change_id, record.get("title", ""), identity={"name": "change-scheduler"},
                     team_id=record.get("teamId"), outcome="failure")
            notify(record, f"Change expired: {record.get('title')}", "warning")
        for change_id in executing:
            closed = []

            def interrupt(record: dict[str, Any]) -> None:
                # A change this process does not run was cut off, e.g. by a restart. One it runs may take any time.
                if record.get("status") == "EXECUTING" and change_id not in _RUNNING:
                    succeeded = any(value.get("status") == "SUCCEEDED" for value in record.get("results") or [])
                    record.update(status="PARTIALLY_FAILED" if succeeded else "FAILED", completedAt=pc.stamp())
                    history(record, "scheduler", record["status"].lower(), "Execution was interrupted (Control Plane restart?). "
                            "Check the deployments: the action that was running may have taken effect")
                    closed.append(record)
            if change_id in _RUNNING:
                continue
            record = update(change_id, interrupt)
            if closed:
                pc.audit("change-request.interrupted", change_id, record.get("title", ""), identity={"name": "change-scheduler"},
                         team_id=record.get("teamId"), outcome="failure")
                notify(record, f"Change interrupted: {record.get('title')}", "critical")
        executed = 0
        for record in due:
            identity = record.get("requestedBy") or {}
            try:
                blocked = [row for row in make_plan(record.get("actions") or [], identity) if row.get("freeze")]
                if blocked:
                    note = f"Deferred: change freeze '{blocked[0]['freeze'].get('name')}' until {blocked[0]['freeze'].get('until')}"
                    if (record.get("history") or [{}])[-1].get("detail") != note:
                        update(record["id"], lambda value, text=note: history(value, "scheduler", "deferred", text))
                    continue
                execute(record["id"], identity, trigger="schedule")
                executed += 1
            except HTTPException as error:
                cc.LOG.warning("Scheduled change %s did not run: %s", record["id"], error.detail)
            except Exception:  # the other changes still run on time
                cc.LOG.exception("Scheduled change %s did not run", record["id"])
        return executed
    finally:
        _TICK.release()


# -------------------------------------------------------------------- routes

def can_approve(identity: dict[str, Any], record: dict[str, Any]) -> bool:
    if pc.is_technology(identity):
        return True
    return promotions.APPROVER_ROLE in (identity.get("roles") or []) and identity.get("teamId") == record.get("teamId")


def register(router: APIRouter) -> None:
    def load_one(change_id: str, identity: dict[str, Any]) -> dict[str, Any]:
        record = next((value for value in requests() if value.get("id") == change_id), None)
        if record is None or not visible(identity, record):
            raise HTTPException(404, "Change request not found")
        return record

    @router.post("/plan")
    def dry_run(payload: PlanRequest, request: Request):
        """Dry run: what each action would do now (or at scheduledFor). Changes nothing."""
        return plan_document(payload, pc.caller(request))

    @router.get("/requests")
    def list_requests(request: Request, status: str | None = None, deploymentId: str | None = None, limit: int = 200):
        identity = pc.caller(request)
        wanted = {value.strip().upper() for value in (status or "").split(",") if value.strip()}
        values = [value for value in requests() if visible(identity, value) and (not wanted or value.get("status") in wanted)
                  and (not deploymentId or any(action.get("deploymentId") == deploymentId for action in value.get("actions") or []))]
        return [summary(value) for value in reversed(values)][:max(1, min(limit, 1000))]

    @router.get("/requests/{change_id}")
    def get_request(change_id: str, request: Request):
        identity = pc.caller(request)
        record = load_one(change_id, identity)
        output = {**record, "canApprove": record.get("status") == "PENDING_APPROVAL" and can_approve(identity, record)
                  and (record.get("allowSelfApproval") or not promotions.same_person(identity, record.get("requestedBy") or {}))
                  and not any(promotions.same_person(identity, value.get("by") or {}) for value in record.get("approvals") or [])}
        output.pop("requestedBy", None)
        output["requestedBy"] = {key: (record.get("requestedBy") or {}).get(key) for key in ("name", "teamId")}
        return output

    @router.get("/requests/{change_id}/plan")
    def replan(change_id: str, request: Request):
        identity = pc.caller(request)
        record = load_one(change_id, identity)
        moment = pc.parse_time(record.get("scheduledFor"))
        moment = moment if moment and moment > pc.utcnow() else None
        return {"plannedAt": pc.stamp(), "actions": make_plan(record.get("actions") or [], identity, moment=moment)}

    @router.post("/requests")
    def create_request(payload: ChangeRequestCreate, request: Request):
        identity = pc.require_manager(request)
        document = plan_document(payload, identity)
        rows = document["actions"]
        missing = [row for row in rows if "Deployment not found" in row["problems"]]
        if missing:
            raise HTTPException(404, f"Deployment {missing[0]['deploymentId']} not found")
        read_only = [row for row in rows if "Application Viewer access is read-only" in row["problems"]]
        if read_only:
            raise HTTPException(403, "Application Viewer access is read-only")
        teams = document["teams"]
        if len(teams) != 1:
            raise HTTPException(422, "All deployments in a change request must belong to one team")
        team = teams[0]
        if payload.teamId and payload.teamId != team:
            raise HTTPException(422, "teamId does not match the selected deployments")
        for row, spec in zip(rows, payload.actions):
            if spec.action == "upgrade" and not spec.packageId:
                raise HTTPException(422, "An upgrade action needs packageId")
            if spec.action == "revert" and not spec.revision:
                raise HTTPException(422, "A revert action needs revision")
        problem = cc.ticket_problem(payload.ticket, required=document["protected"])
        if problem:
            raise HTTPException(422, problem)
        scheduled = scheduled_moment(payload.scheduledFor)
        not_after = pc.require_date(payload.notAfter, "notAfter") if payload.notAfter else None
        if not_after and not_after <= (scheduled or pc.utcnow()):
            raise HTTPException(422, "notAfter must be after the scheduled time")
        policy = cc.policy()
        record = {"id": pc.new_id(), "title": pc.text(payload.title, 160), "ticket": pc.text(payload.ticket, 120),
                  "releaseNotes": payload.releaseNotes, "rollbackPlan": payload.rollbackPlan, "risk": payload.risk, "teamId": team,
                  "actions": [spec.model_dump() for spec in payload.actions], "plan": rows, "plannedAt": document["plannedAt"],
                  "scheduledFor": scheduled.isoformat() if scheduled else None, "notAfter": not_after.isoformat() if not_after else None,
                  "autoExecute": payload.autoExecute, "stopOnFailure": payload.stopOnFailure,
                  "protected": document["protected"], "requiredApprovals": document["requiredApprovals"],
                  "allowSelfApproval": bool(policy.get("allowSelfApproval")), "approvals": [],
                  "requestedBy": executor_identity(identity), "requestedAt": pc.stamp(), "history": []}
        record["status"] = "PENDING_APPROVAL" if record["requiredApprovals"] > 0 else "APPROVED"
        history(record, identity.get("name"), "requested",
                f"{len(rows)} action(s), {document['blocked']} blocked now; {record['requiredApprovals']} approval(s) required")
        with pc.core().STATE_LOCK:
            values = requests()
            if sum(value.get("status") in OPEN for value in values) >= 500:
                raise HTTPException(409, "Too many open change requests; finish or cancel some first")
            values.append(record)
            save(values)
        pc.audit("change-request.create", record["id"],
                 f"{record['title']} [{record['ticket'] or 'no ticket'}] {len(rows)} action(s), approvals {record['requiredApprovals']}"
                 + (f", scheduled {record['scheduledFor']}" if record["scheduledFor"] else ""), identity=identity, team_id=team)
        notify(record, f"Change requested: {record['title']}", "warning" if record["status"] == "PENDING_APPROVAL" else "info")
        if record["status"] == "PENDING_APPROVAL":
            notifications.notify(
                "approval", f"Approval needed: change {record['title']}", severity="warning",
                text=f"{len(rows)} action(s) on {', '.join(summary(record)['applications']) or 'deployments'}; "
                     f"{record['requiredApprovals']} approval(s) required. Change control → My approvals.",
                fields={"Change": record["id"], "Ticket": record["ticket"], "Risk": record["risk"], "Team": team,
                        "Requested by": identity.get("name"), "Environments": ", ".join(summary(record)["environments"])},
                approval={"type": "change", "id": record["id"], "teamId": team})
        return get_request(record["id"], request)

    def decide(change_id: str, decision: str, payload: DecisionRequest, request: Request) -> dict[str, Any]:
        identity = pc.caller(request)
        load_one(change_id, identity)

        def apply(record: dict[str, Any]) -> None:
            if record.get("status") != "PENDING_APPROVAL":
                raise HTTPException(409, f"Change is {record.get('status')}, not awaiting approval")
            if not can_approve(identity, record):
                raise HTTPException(403, f"Approvals require the Technology Team or the {promotions.APPROVER_ROLE} role")
            if promotions.same_person(identity, record.get("requestedBy") or {}) and not record.get("allowSelfApproval"):
                raise HTTPException(403, "Four-eyes rule: the requester cannot approve or reject their own change")
            if any(promotions.same_person(identity, value.get("by") or {}) for value in record.get("approvals") or []):
                raise HTTPException(409, "You already recorded a decision for this change")
            if decision == "reject" and not payload.comment.strip():
                raise HTTPException(422, "Give a reason for rejecting the change")
            record.setdefault("approvals", []).append({"by": pc.actor(identity), "decision": decision, "at": pc.stamp(), "comment": payload.comment})
            history(record, identity.get("name"), "approved" if decision == "approve" else "rejected", payload.comment)
            if decision == "reject":
                record.update(status="REJECTED", completedAt=pc.stamp())
            elif sum(value["decision"] == "approve" for value in record["approvals"]) >= int(record.get("requiredApprovals") or 0):
                record.update(status="APPROVED", approvedAt=pc.stamp())

        record = update(change_id, apply)
        pc.audit(f"change-request.{decision}", change_id, payload.comment, identity=identity, team_id=record.get("teamId"))
        if record["status"] in {"APPROVED", "REJECTED"}:
            notify(record, f"Change {record['status'].lower()}: {record.get('title')}")
        return get_request(change_id, request)

    @router.post("/requests/{change_id}/approve")
    def approve(change_id: str, request: Request, payload: DecisionRequest | None = None):
        return decide(change_id, "approve", payload or DecisionRequest(), request)

    @router.post("/requests/{change_id}/reject")
    def reject(change_id: str, request: Request, payload: DecisionRequest | None = None):
        return decide(change_id, "reject", payload or DecisionRequest(), request)

    @router.post("/requests/{change_id}/cancel")
    def cancel(change_id: str, request: Request, payload: DecisionRequest | None = None):
        identity = pc.require_manager(request)
        load_one(change_id, identity)
        payload = payload or DecisionRequest()

        def apply(record: dict[str, Any]) -> None:
            if record.get("status") not in {"PENDING_APPROVAL", "APPROVED"}:
                raise HTTPException(409, f"A {record.get('status')} change cannot be cancelled")
            record.update(status="CANCELLED", completedAt=pc.stamp())
            history(record, identity.get("name"), "cancelled", payload.comment)

        record = update(change_id, apply)
        pc.audit("change-request.cancel", change_id, payload.comment, identity=identity, team_id=record.get("teamId"))
        return get_request(change_id, request)

    @router.post("/requests/{change_id}/execute")
    def execute_now(change_id: str, request: Request, payload: ExecuteRequest | None = None):
        identity = pc.require_manager(request)
        record = load_one(change_id, identity)
        payload = payload or ExecuteRequest()
        emergency = ""
        if payload.emergency:
            if not pc.is_technology(identity):
                raise HTTPException(403, "Only Technology Team operators can execute through a change freeze")
            emergency = payload.emergencyReason.strip()
            if len(emergency) < 3:
                raise HTTPException(422, "Give the reason for the emergency override")
        if record.get("status") == "APPROVED" and not emergency:
            frozen = [row for row in make_plan(record.get("actions") or [], identity) if row.get("freeze")]
            if frozen:
                freeze = frozen[0]["freeze"]
                raise HTTPException(423, f"Change freeze '{freeze.get('name')}' is active until {freeze.get('until')}. "
                                         "Technology Team operators can execute with an emergency override.")
        execute(change_id, identity, trigger="manual", emergency=emergency, comment=payload.comment)
        return get_request(change_id, request)
