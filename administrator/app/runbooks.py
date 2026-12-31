"""Operator runbooks with safe automated actions.

A runbook holds the operator procedure (steps as text) and an optional list
of **safe actions** the Control Plane can execute:

* ``pause-intake`` / ``resume-intake`` - pause or resume listeners, consumers
  and HTTP starters (optionally only some kinds) through Intake controls,
* ``restart`` - restart the deployment's workers (refused during a change
  freeze, like any restart),
* ``replay-failed`` - replay open failed jobs received in the last N minutes
  (at most 50 per run).

Runbooks are scoped to one deployment or follow the deployment of the alert
incident that triggered them. They can be attached to alert rules: the alert
view then links them, and an **automatic** runbook runs once per incident when
the incident fires, limited by a cooldown and a maximum number of runs per
hour. Every run (manual, automatic, or dry run) is recorded with the outcome
of each action and audited. Actions run with the permissions of the operator
who starts the run, or of the runbook owner for automatic runs; they are
re-checked at run time.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import alert_rules, failed_jobs, intake_controls
from . import ops_common as oc
from . import prod_common as pc

RUNBOOKS_FILE = "runbooks.json"
RUNS_FILE = "runbook-runs.json"
MAX_RUNBOOKS = 500
MAX_RUNS = 2000
ACTIONS = {"pause-intake", "resume-intake", "restart", "replay-failed"}
KINDS = {"message", "http", "timer", "direct"}


class ActionSpec(BaseModel):
    type: str
    kinds: list[str] = Field(default_factory=lambda: ["message", "http"], max_length=4)
    maxJobs: int = Field(default=20, ge=1, le=50)
    withinMinutes: int = Field(default=60, ge=1, le=7 * 24 * 60)


class RunbookRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=4000)
    steps: list[str] = Field(default_factory=list, max_length=50)
    deploymentId: str | None = None
    ruleIds: list[str] = Field(default_factory=list, max_length=50)
    actions: list[ActionSpec] = Field(default_factory=list, max_length=10)
    automatic: bool = False
    cooldownSeconds: int = Field(default=900, ge=60, le=7 * 24 * 3600)
    maxRunsPerHour: int = Field(default=3, ge=1, le=60)
    enabled: bool = True


class RunRequest(BaseModel):
    deploymentId: str | None = None
    incidentId: str | None = None
    reason: str = Field(min_length=3, max_length=500)
    dryRun: bool = False


def runbooks() -> list[dict[str, Any]]:
    return oc.load(RUNBOOKS_FILE, [])


def runs() -> list[dict[str, Any]]:
    return oc.load(RUNS_FILE, [])


def visible(request: Request, runbook: dict[str, Any]) -> bool:
    identity = pc.caller(request)
    return pc.reads_team(identity, runbook.get("teamId"))


def owner(identity: dict[str, Any]) -> dict[str, Any]:
    return {**pc.actor(identity), "controlPlaneAccess": bool(identity.get("controlPlaneAccess")), "teamKind": identity.get("teamKind")}


def validated(payload: RunbookRequest, request: Request) -> dict[str, Any]:
    identity = pc.caller(request)
    if not oc.can_manage(identity):
        raise HTTPException(403, "Application Viewer access is read-only")
    team_id = identity.get("teamId")
    if payload.deploymentId:
        item = oc.visible_deployment(request, payload.deploymentId)
        pc.core().require_application_write(request, item)
        team_id = item.get("teamId") or team_id
    if (payload.ruleIds or payload.automatic or not payload.deploymentId) and not pc.is_technology(identity):
        raise HTTPException(403, "Runbooks linked to alert rules, automatic runbooks and runbooks without a deployment "
                                 "are managed by the Technology Team")
    if not pc.text(payload.name, 120):
        raise HTTPException(422, "A name is required")
    known_rules = {rule["id"] for rule in alert_rules.rules()}
    unknown = [value for value in payload.ruleIds if value not in known_rules]
    if unknown:
        raise HTTPException(404, f"Unknown alert rules: {', '.join(unknown[:5])}")
    if payload.automatic and not payload.ruleIds:
        raise HTTPException(422, "An automatic runbook must be attached to at least one alert rule")
    if payload.automatic and not payload.actions:
        raise HTTPException(422, "An automatic runbook needs at least one action")
    for action in payload.actions:
        if action.type not in ACTIONS:
            raise HTTPException(422, f"Unknown action {action.type}; use {', '.join(sorted(ACTIONS))}")
        if not set(action.kinds) <= KINDS:
            raise HTTPException(422, f"Action kinds must be among {', '.join(sorted(KINDS))}")
    return {"name": pc.text(payload.name, 120), "description": pc.text(payload.description, 4000),
            "steps": [pc.text(step, 500) for step in payload.steps if pc.text(step, 500)],
            "deploymentId": payload.deploymentId, "ruleIds": list(dict.fromkeys(payload.ruleIds)),
            "actions": [action.model_dump() for action in payload.actions], "automatic": payload.automatic,
            "cooldownSeconds": payload.cooldownSeconds, "maxRunsPerHour": payload.maxRunsPerHour, "enabled": payload.enabled,
            "teamId": team_id}


def _target(runbook: dict[str, Any], deployment_id: str | None, incident: dict[str, Any] | None) -> str | None:
    return runbook.get("deploymentId") or deployment_id or ((incident or {}).get("scope") or {}).get("deploymentId")


def execute(runbook: dict[str, Any], *, actor_identity: dict[str, Any], deployment_id: str | None, incident: dict[str, Any] | None,
            reason: str, trigger: str, dry_run: bool = False) -> dict[str, Any]:
    request = pc.service_request(actor_identity)
    target = _target(runbook, deployment_id, incident)
    run = {"id": pc.new_id(), "runbookId": runbook["id"], "runbookName": runbook["name"], "trigger": trigger,
           "incidentId": (incident or {}).get("id"), "deploymentId": target, "teamId": runbook.get("teamId"),
           "startedAt": pc.utcnow().isoformat(), "by": pc.actor(actor_identity)["name"], "reason": reason, "dryRun": dry_run,
           "actions": []}
    item = None
    if runbook.get("actions"):
        if not target:
            run["actions"].append({"type": "target", "status": "FAILED", "detail": "No deployment: choose one or trigger from a deployment alert"})
        else:
            try:
                item, _ = oc.writable_deployment(request, target)
            except HTTPException as error:
                run["actions"].append({"type": "target", "status": "FAILED", "detail": str(error.detail)})
    for action in runbook.get("actions") or []:
        if item is None:
            break
        outcome = {"type": action["type"], "status": "OK", "detail": ""}
        try:
            if dry_run:
                outcome.update(status="SKIPPED", detail="Dry run: no change made")
            elif action["type"] in {"pause-intake", "resume-intake"}:
                paused = action["type"] == "pause-intake"
                targets = [value["taskId"] for value in oc.starters(item) if value["kind"] in set(action.get("kinds") or [])]
                if not targets:
                    outcome.update(status="SKIPPED", detail="No Starter Tasks of the selected kinds")
                else:
                    def mutate(starters, targets=targets, paused=paused):
                        for task_id in targets:
                            starters.setdefault(task_id, {})["paused"] = paused
                    result = intake_controls.change(item, actor_identity, f"runbook {runbook['name']}: {reason}", mutate)
                    outcome["detail"] = f"{len(targets)} starter(s), intake revision {result['revision']}"
            elif action["type"] == "restart":
                from . import change_control  # it imports this module's neighbours
                window = change_control.any_freeze(item)
                if window is not None:
                    outcome.update(status="SKIPPED", detail=f"Change freeze '{window.get('name')}' is active")
                elif change_control.policy().get("enforceDirectChanges") and change_control.protected(item.get("environment")):
                    outcome.update(status="SKIPPED", detail=f"{item.get('environment')} is a protected environment: restart it with an approved change request")
                elif item.get("state") not in {"RUNNING", "STOPPED", "FAILED"}:
                    outcome.update(status="SKIPPED", detail=f"Deployment is {item.get('state')}")
                else:
                    pc.core().lifecycle(item["id"], "restart", request)
                    outcome["detail"] = "Restart requested"
            elif action["type"] == "replay-failed":
                cutoff = pc.utcnow() - timedelta(minutes=int(action.get("withinMinutes") or 60))
                candidates = [job["id"] for job in reversed(failed_jobs.jobs(item["id"])) if job.get("status") == "NEW"
                              and not job.get("inputTruncated") and (pc.parse_time(job.get("receivedAt")) or cutoff) >= cutoff]
                candidates = candidates[:int(action.get("maxJobs") or 20)]
                if not candidates:
                    outcome.update(status="SKIPPED", detail="No open failed jobs in the window")
                else:
                    result = failed_jobs.replay(failed_jobs.ReplayRequest(deploymentId=item["id"], jobIds=candidates,
                                                                          reason=f"runbook {runbook['name']}: {reason}"), request)
                    outcome["detail"] = f"{len(result['queued'])} replay(s) queued, {len(result['skipped'])} skipped"
        except HTTPException as error:
            outcome.update(status="FAILED", detail=str(error.detail))
        except Exception as error:  # an action must not abort the run record
            outcome.update(status="FAILED", detail=f"{type(error).__name__}: {error}")
        run["actions"].append(outcome)
    run["finishedAt"] = pc.utcnow().isoformat()
    run["status"] = ("FAILED" if any(value["status"] == "FAILED" for value in run["actions"]) else
                     "DRY_RUN" if dry_run else "SUCCEEDED")
    with oc.lock():
        values = runs()
        values.append(run)
        oc.save(RUNS_FILE, values[-MAX_RUNS:])
    outcomes = "; ".join(f"{value['type']} {value['status']}" for value in run["actions"])
    pc.audit("runbook.run", target or runbook["id"], f"{runbook['name']} ({trigger}{', dry run' if dry_run else ''}): "
             f"{run['status']} — {outcomes} — {reason}",
             identity=actor_identity, team_id=runbook.get("teamId"), outcome="success" if run["status"] != "FAILED" else "failure")
    return run


def automate() -> list[dict[str, Any]]:
    """Run automatic runbooks for firing incidents of their alert rules (once per incident, rate limited)."""
    automatic = [value for value in runbooks() if value.get("automatic") and value.get("enabled") and value.get("ruleIds")]
    if not automatic:
        return []
    incidents = [value for value in pc.load(alert_rules.INCIDENTS_FILE, []) if value.get("status") == "FIRING"]
    history = runs()
    now = pc.utcnow()
    done = {(value.get("runbookId"), value.get("incidentId")) for value in history if value.get("trigger") == "alert"}
    executed = []
    for runbook in automatic:
        mine = [value for value in history if value.get("runbookId") == runbook["id"] and value.get("trigger") == "alert"]
        for incident in incidents:
            if incident.get("ruleId") not in runbook["ruleIds"] or (runbook["id"], incident.get("id")) in done:
                continue
            recent = [pc.parse_time(value.get("startedAt")) for value in mine]
            recent = [value for value in recent if value]
            if recent and (now - max(recent)).total_seconds() < runbook.get("cooldownSeconds", 900):
                continue
            if sum(1 for value in recent if (now - value).total_seconds() < 3600) >= runbook.get("maxRunsPerHour", 3):
                continue
            run = execute(runbook, actor_identity=runbook.get("owner") or {}, deployment_id=None, incident=incident,
                          reason=f"alert '{incident.get('ruleName')}' fired for {incident.get('targetName')}", trigger="alert")
            executed.append(run)
            mine.append(run)
            done.add((runbook["id"], incident.get("id")))
    return executed


def register(router: APIRouter) -> None:
    @router.get("/runbooks")
    def list_runbooks(request: Request, ruleId: str | None = None):
        return [value for value in runbooks() if visible(request, value) and (not ruleId or ruleId in value.get("ruleIds", []))]

    @router.post("/runbooks")
    def create_runbook(payload: RunbookRequest, request: Request):
        identity = pc.caller(request)
        runbook = {"id": pc.new_id(), **validated(payload, request), "owner": owner(identity),
                   "createdAt": pc.utcnow().isoformat(), "createdBy": pc.actor(identity)["name"]}
        with oc.lock():
            values = runbooks()
            if len(values) >= MAX_RUNBOOKS:
                raise HTTPException(409, f"At most {MAX_RUNBOOKS} runbooks")
            values.append(runbook)
            oc.save(RUNBOOKS_FILE, values)
        pc.audit("runbook.create", runbook["id"], f"{runbook['name']} actions={[a['type'] for a in runbook['actions']]} "
                 f"automatic={runbook['automatic']}", identity=identity, team_id=runbook["teamId"])
        return runbook

    @router.put("/runbooks/{runbook_id}")
    def update_runbook(runbook_id: str, payload: RunbookRequest, request: Request):
        identity = pc.caller(request)
        with oc.lock():
            values = runbooks()
            runbook = next((value for value in values if value["id"] == runbook_id and visible(request, value)), None)
            if runbook is None:
                raise HTTPException(404, "Runbook not found")
            if runbook.get("automatic") and not pc.is_technology(identity):
                raise HTTPException(403, "Automatic runbooks are managed by the Technology Team")
            if runbook.get("ruleIds") and not pc.is_technology(identity):  # same rule as delete
                raise HTTPException(403, "Runbooks linked to alert rules are managed by the Technology Team")
            runbook.update(validated(payload, request), owner=owner(identity), updatedAt=pc.utcnow().isoformat(),
                           updatedBy=pc.actor(identity)["name"])
            oc.save(RUNBOOKS_FILE, values)
        pc.audit("runbook.update", runbook_id, runbook["name"], identity=identity, team_id=runbook["teamId"])
        return runbook

    @router.delete("/runbooks/{runbook_id}")
    def delete_runbook(runbook_id: str, request: Request):
        identity = pc.caller(request)
        if not oc.can_manage(identity):
            raise HTTPException(403, "Application Viewer access is read-only")
        with oc.lock():
            values = runbooks()
            runbook = next((value for value in values if value["id"] == runbook_id and visible(request, value)), None)
            if runbook is None:
                raise HTTPException(404, "Runbook not found")
            if (runbook.get("automatic") or runbook.get("ruleIds")) and not pc.is_technology(identity):
                raise HTTPException(403, "Runbooks linked to alert rules are managed by the Technology Team")
            oc.save(RUNBOOKS_FILE, [value for value in values if value["id"] != runbook_id])
        pc.audit("runbook.delete", runbook_id, runbook["name"], identity=identity, team_id=runbook["teamId"])
        return {"deleted": runbook_id}

    @router.post("/runbooks/{runbook_id}/run")
    def run_runbook(runbook_id: str, payload: RunRequest, request: Request):
        identity = pc.caller(request)
        if not oc.can_manage(identity):
            raise HTTPException(403, "Application Viewer access is read-only")
        runbook = next((value for value in runbooks() if value["id"] == runbook_id and visible(request, value)), None)
        if runbook is None:
            raise HTTPException(404, "Runbook not found")
        incident = None
        if payload.incidentId:
            incident = next((value for value in pc.load(alert_rules.INCIDENTS_FILE, []) if value.get("id") == payload.incidentId), None)
            if incident is None or not pc.is_technology(identity):
                raise HTTPException(404, "Incident not found")
        return execute(runbook, actor_identity=identity, deployment_id=payload.deploymentId, incident=incident,
                       reason=oc.require_reason(payload.reason), trigger="manual", dry_run=payload.dryRun)

    @router.get("/runbook-runs")
    def list_runs(request: Request, runbookId: str | None = None, limit: int = 100):
        identity = pc.caller(request)
        values = [value for value in reversed(runs()) if pc.reads_team(identity, value.get("teamId"))
                  and (not runbookId or value.get("runbookId") == runbookId)]
        return values[:max(1, min(limit, 500))]
