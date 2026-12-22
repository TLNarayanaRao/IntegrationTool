"""Operator logbook with shift handover, and who owns each application.

Logbook entries are append-only: a follow-up can be marked done, nothing is
edited or deleted. The handover summary collects what the next shift needs from
data the Control Plane already has (open follow-ups, firing incidents,
applications that need attention, recoveries, and changes in the period).

Ownership is kept per application and delivery team, not per deployment, so it
survives redeployments and covers every environment.
"""
from __future__ import annotations

from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import alert_rules, auto_recovery, oncall
from . import ops_common as oc
from . import prod_common as pc

LOGBOOK_FILE = "operator-logbook.json"
OWNERS_FILE = "application-owners.json"
MAX_ENTRIES = 5000
CHANGE_PREFIXES = ("deployment.", "application.", "rollout.", "promotion.", "change", "release.", "package.")


class EntryRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    category: Literal["note", "handover", "incident", "change"] = "note"
    deploymentId: str | None = Field(default=None, max_length=160)
    followUp: bool = False


class OwnerRequest(BaseModel):
    application: str = Field(min_length=1, max_length=200)
    teamId: str = Field(min_length=1, max_length=160)
    owner: str = Field(default="", max_length=160)
    contact: str = Field(default="", max_length=300)
    tier: Literal["", "1", "2", "3", "4"] = ""
    supportHours: str = Field(default="", max_length=160)
    description: str = Field(default="", max_length=2000)
    documentationUrl: str = Field(default="", max_length=1000)


def entries() -> list[dict[str, Any]]:
    return pc.load(LOGBOOK_FILE, [])


def owners() -> list[dict[str, Any]]:
    return pc.load(OWNERS_FILE, [])


def _team(item: dict[str, Any]) -> str:
    return item.get("teamId", pc.core().TECHNOLOGY_TEAM_ID)


def visible_entries(request: Request) -> list[dict[str, Any]]:
    teams = pc.caller_teams(request)
    return [value for value in entries() if teams is None or value.get("teamId") in teams]


def owner_of(application: str, team_id: str, values: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    return next((value for value in (owners() if values is None else values)
                 if value["application"] == application and value["teamId"] == team_id), None)


def ownership(request: Request) -> list[dict[str, Any]]:
    values, output = owners(), {}
    for item in pc.visible_deployments(request):
        application = str(item.get("application") or item["id"])
        key = (application, _team(item))
        row = output.setdefault(key, {"application": application, "teamId": key[1], "environments": set(), "deployments": 0,
                                      **{field: "" for field in ("owner", "contact", "tier", "supportHours", "description", "documentationUrl")},
                                      **(owner_of(application, key[1], values) or {})})
        row["environments"].add(str(item.get("environment") or ""))
        row["deployments"] += 1
    rows = [{**row, "environments": sorted(row["environments"]),
             "missing": [name for name in ("owner", "contact", "tier") if not row[name]]} for row in output.values()]
    return sorted(rows, key=lambda row: (not row["missing"], row["tier"] or "9", row["application"].lower()))


def handover(request: Request, hours: int) -> dict[str, Any]:
    since, identity = pc.window_since(hours * 3600), pc.caller(request)
    teams = pc.caller_teams(request)

    def recent(value: Any) -> bool:
        moment = pc.parse_time(value)
        return moment is not None and moment >= since
    deployments = pc.visible_deployments(request)
    names = {item["id"]: f"{item.get('application')} ({item.get('environment')})" for item in deployments}
    known = owners()
    attention = []
    for item in deployments:
        health = pc.core().deployment_health(item)
        if health["status"] in pc.core().HEALTH_ATTENTION_STATUSES:
            owner = owner_of(str(item.get("application")), _team(item), known) or {}
            attention.append({"deploymentId": item["id"], "name": names[item["id"]], "status": health["status"],
                              "message": health.get("message"), "owner": owner.get("owner", ""), "contact": owner.get("contact", "")})
    technology = pc.is_technology(identity)
    incidents = [value for value in pc.load(alert_rules.INCIDENTS_FILE, [])
                 if technology or (value.get("scope") or {}).get("deploymentId") in names]
    changes = [{key: value.get(key) for key in ("time", "actor", "action", "target", "outcome", "detail")}
               | {"targetName": names.get(value.get("target"), value.get("target"))}
               for value in pc.core().read_json(pc.core().AUDIT_FILE, [])
               if recent(value.get("time")) and str(value.get("action") or "").startswith(CHANGE_PREFIXES)
               and (teams is None or value.get("teamId") in teams)]
    visible = visible_entries(request)
    return {"generatedAt": pc.stamp(), "hours": hours, "attention": attention,
            "firing": [{key: value.get(key) for key in ("id", "ruleName", "severity", "targetName", "startedAt", "acknowledgedBy", "assignee")}
                       for value in incidents if value.get("status") == "FIRING"],
            "resolved": sum(1 for value in incidents if value.get("status") == "RESOLVED" and recent(value.get("resolvedAt"))),
            "followUps": [value for value in visible if value.get("followUp") and not value.get("doneAt")],
            "notes": [value for value in reversed(visible) if recent(value.get("at"))][:100],
            "recoveries": [value for value in reversed(auto_recovery.events()) if recent(value.get("at")) and auto_recovery.visible(request, value)][:50],
            "changes": list(reversed(changes))[:100], "changeCount": len(changes),
            "onCall": [{"schedule": value["name"], "name": (oncall.on_call(value) or {}).get("name")} for value in oncall.schedules()
                       if technology or value.get("teamId") in {identity.get("teamId"), pc.core().TECHNOLOGY_TEAM_ID}][:20]}


def register(router: APIRouter) -> None:
    @router.get("/logbook")
    def list_entries(request: Request, q: str = "", open: bool = False, limit: int = 200):
        words = q.strip().lower()[:200]
        values = [value for value in reversed(visible_entries(request)) if (not open or value.get("followUp") and not value.get("doneAt"))
                  and (not words or words in f"{value['text']} {value.get('by')} {value.get('target') or ''}".lower())]
        return values[:max(1, min(limit, 1000))]

    @router.post("/logbook")
    def add(payload: EntryRequest, request: Request):
        identity = pc.caller(request)
        if not oc.can_manage(identity):
            raise HTTPException(403, "Application Viewer access is read-only")
        text = pc.text(payload.text, 4000)
        if not text:
            raise HTTPException(422, "Write a note")
        value = {"id": pc.new_id(), "at": pc.stamp(), "by": pc.actor(identity)["name"], "teamId": identity.get("teamId"), "text": text,
                 "category": payload.category, "followUp": payload.followUp}
        if payload.deploymentId:
            item = oc.visible_deployment(request, payload.deploymentId)
            value.update(deploymentId=item["id"], target=f"{item.get('application')} ({item.get('environment')})", teamId=_team(item))
        with oc.lock():
            values = [*entries(), value]
            if len(values) > MAX_ENTRIES:  # the oldest closed entries go first; an open follow-up is never dropped
                extra = len(values) - MAX_ENTRIES
                closed = [row["id"] for row in values if not row.get("followUp") or row.get("doneAt")][:extra]
                values = [row for row in values if row["id"] not in set(closed)]
            pc.save(LOGBOOK_FILE, values)
        pc.audit("logbook.add", value["id"], f"{payload.category}: {text[:200]}", identity=identity, team_id=value["teamId"])
        return value

    @router.post("/logbook/{entry_id}/done")
    def done(entry_id: str, request: Request):
        identity = pc.caller(request)
        if not oc.can_manage(identity):
            raise HTTPException(403, "Application Viewer access is read-only")
        allowed = {value["id"] for value in visible_entries(request)}
        with oc.lock():
            values = entries()
            value = next((row for row in values if row["id"] == entry_id and entry_id in allowed), None)
            if value is None or not value.get("followUp"):
                raise HTTPException(404, "Follow-up not found")
            if value.get("doneAt"):
                raise HTTPException(409, f"Already done by {value.get('doneBy')}")
            value.update(doneAt=pc.stamp(), doneBy=pc.actor(identity)["name"])
            pc.save(LOGBOOK_FILE, values)
        pc.audit("logbook.done", entry_id, value["text"][:200], identity=identity, team_id=value.get("teamId"))
        return value

    @router.get("/handover")
    def handover_summary(request: Request, hours: int = 12):
        return handover(request, max(1, min(hours, 168)))

    @router.get("/owners")
    def list_owners(request: Request):
        return ownership(request)

    @router.put("/owners")
    def save_owner(payload: OwnerRequest, request: Request):
        identity = pc.caller(request)
        item = next((value for value in pc.visible_deployments(request)
                     if str(value.get("application") or value["id"]) == payload.application and _team(value) == payload.teamId), None)
        if item is None:
            raise HTTPException(404, "Application not found")
        pc.core().require_application_write(request, item)
        link = payload.documentationUrl.strip()
        if link and (urlsplit(link).scheme not in {"http", "https"} or not urlsplit(link).hostname):
            raise HTTPException(422, "The documentation link must be an http(s) URL")
        value = {key: pc.text(text, 2000) for key, text in payload.model_dump().items()} | {
            "updatedAt": pc.stamp(), "updatedBy": pc.actor(identity)["name"]}
        with oc.lock():
            pc.save(OWNERS_FILE, [row for row in owners() if (row["application"], row["teamId"]) != (value["application"], value["teamId"])] + [value])
        pc.audit("application.owner", payload.application, f"owner={value['owner'] or '-'} tier={value['tier'] or '-'}", identity=identity,
                 team_id=payload.teamId)
        return value
