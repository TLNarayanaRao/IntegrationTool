"""On-call schedules and escalation policies.

* **Schedules** rotate a list of members through fixed shifts (``shiftHours``
  from ``startsAt``), with time-bounded overrides (holiday cover, swaps). Each
  member is paged through a notification channel (Production runtime →
  Notification channels: e-mail, Slack, Teams or a webhook such as a paging
  service).
* **Escalation policies** route firing alert incidents by severity,
  environment, team and alert rule to ordered levels. Level N pages its targets
  (the person on call in a schedule, or a channel) ``afterMinutes`` after the
  incident started firing, until someone acknowledges it (Production runtime →
  Alerts → Acknowledge) or it resolves. The last level can repeat.

Escalation runs on the production runner's tick (``production.TICK_HOOKS``),
at most every ``MINA_ADMIN_ONCALL_INTERVAL_SECONDS`` (default 15); there is no
thread of its own. Active maintenance windows that suppress alerts suppress
pages too. Every page is recorded (``GET /api/reliability/oncall/pages``) and
audited when sent by hand.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import alert_rules, maintenance, notifications
from . import prod_common as pc

LOG = logging.getLogger(__name__)
SCHEDULES_FILE = "reliability/oncall-schedules.json"
POLICIES_FILE = "reliability/oncall-policies.json"
PAGES_FILE = "reliability/oncall-pages.json"
STATE_FILE = "reliability/oncall-state.json"
PAGE_LIMIT = 2000
MAX_REPEATS = 20
SETTINGS = {"intervalSeconds": 15.0}
_STATE = {"ran": 0.0}
_LOCK = threading.Lock()
SEVERITY = Literal["info", "warning", "critical"]


class Member(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    channelId: str | None = Field(default=None, max_length=160)
    contact: str = Field(default="", max_length=200)


class Override(Member):
    startsAt: str
    endsAt: str


class ScheduleRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=1000)
    teamId: str | None = Field(default=None, max_length=160)
    startsAt: str
    shiftHours: int = Field(default=168, ge=1, le=24 * 31)
    members: list[Member] = Field(min_length=1, max_length=50)
    overrides: list[Override] = Field(default_factory=list, max_length=100)


class Target(BaseModel):
    type: Literal["schedule", "channel"]
    id: str = Field(min_length=1, max_length=160)


class Level(BaseModel):
    afterMinutes: int = Field(default=0, ge=0, le=7 * 24 * 60)
    targets: list[Target] = Field(min_length=1, max_length=10)


class PolicyRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=1000)
    enabled: bool = True
    priority: int = Field(default=100, ge=0, le=1000)
    severities: list[SEVERITY] = Field(default_factory=list, max_length=3)
    environments: list[str] = Field(default_factory=list, max_length=50)
    teamIds: list[str] = Field(default_factory=list, max_length=50)
    ruleIds: list[str] = Field(default_factory=list, max_length=100)
    levels: list[Level] = Field(min_length=1, max_length=10)
    repeatLastLevelMinutes: int = Field(default=0, ge=0, le=24 * 60)


class RouteRequest(BaseModel):
    severity: SEVERITY = "critical"
    environment: str | None = Field(default=None, max_length=120)
    teamId: str | None = Field(default=None, max_length=160)
    ruleId: str | None = Field(default=None, max_length=160)


class PageRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    severity: SEVERITY = "warning"


# ------------------------------------------------------------------- storage

def schedules() -> list[dict[str, Any]]:
    return pc.load(SCHEDULES_FILE, [])


def policies() -> list[dict[str, Any]]:
    return pc.load(POLICIES_FILE, [])


def pages() -> list[dict[str, Any]]:
    return pc.load(PAGES_FILE, [])


def _append_pages(values: list[dict[str, Any]]) -> None:
    if not values:
        return
    with pc.core().STATE_LOCK:
        pc.save(PAGES_FILE, pc.bounded(pages() + values, PAGE_LIMIT))


# ------------------------------------------------------------------ schedules

def _time(value: str, field: str) -> datetime:
    return pc.require_time(value, field)


def on_call(schedule: dict[str, Any], moment: datetime | None = None) -> dict[str, Any] | None:
    """Who is on call at ``moment`` (default now), with the shift bounds."""
    moment = moment or pc.utcnow()
    for override in reversed(schedule.get("overrides") or []):
        start, end = pc.parse_time(override.get("startsAt")), pc.parse_time(override.get("endsAt"))
        if start and end and start <= moment < end:
            return {"name": override.get("name"), "channelId": override.get("channelId"), "contact": override.get("contact") or "",
                    "since": start.isoformat(), "until": end.isoformat(), "override": True}
    members = schedule.get("members") or []
    start = pc.parse_time(schedule.get("startsAt"))
    if not members or start is None:
        return None
    shift = timedelta(hours=int(schedule.get("shiftHours") or 168))
    index = int((moment - start) // shift)
    member = members[index % len(members)]
    since = start + shift * index
    return {"name": member.get("name"), "channelId": member.get("channelId"), "contact": member.get("contact") or "",
            "since": since.isoformat(), "until": (since + shift).isoformat(), "override": False}


def timeline(schedule: dict[str, Any], days: int) -> list[dict[str, Any]]:
    """Shifts (and overrides) from now for ``days`` days."""
    output: list[dict[str, Any]] = []
    moment, end = pc.utcnow(), pc.utcnow() + timedelta(days=days)
    while moment < end and len(output) < 500:
        current = on_call(schedule, moment)
        if current is None:
            break
        until = pc.parse_time(current["until"]) or end
        # An override may start inside a regular shift: stop the shift there.
        starts = [pc.parse_time(value.get("startsAt")) for value in schedule.get("overrides") or []]
        cut = min([value for value in starts if value and moment < value < until] or [until])
        output.append({**current, "since": moment.isoformat(), "until": cut.isoformat()})
        moment = cut
    return output


def public_schedule(schedule: dict[str, Any]) -> dict[str, Any]:
    return {**schedule, "onCallNow": on_call(schedule)}


def _validate_schedule(payload: ScheduleRequest, identity: dict[str, Any]) -> dict[str, Any]:
    _time(payload.startsAt, "startsAt")
    known = {channel["id"] for channel in notifications.channels()}
    for member in [*payload.members, *payload.overrides]:
        if member.channelId and member.channelId not in known:
            raise HTTPException(422, f"Notification channel {member.channelId} does not exist")
    overrides = []
    for value in payload.overrides:
        start, end = _time(value.startsAt, "override startsAt"), _time(value.endsAt, "override endsAt")
        if end <= start:
            raise HTTPException(422, "An override must end after it starts")
        overrides.append({**value.model_dump(), "name": pc.text(value.name, 120)})
    if payload.teamId:
        pc.core().team_record(payload.teamId)
    return {"name": pc.text(payload.name, 160), "description": pc.text(payload.description, 1000),
            "teamId": payload.teamId or pc.core().TECHNOLOGY_TEAM_ID, "startsAt": payload.startsAt, "shiftHours": payload.shiftHours,
            "members": [value.model_dump() for value in payload.members], "overrides": overrides,
            "updatedAt": pc.stamp(), "updatedBy": pc.actor(identity)["name"]}


def _visible_schedule(identity: dict[str, Any], schedule: dict[str, Any]) -> bool:
    return pc.is_technology(identity) or schedule.get("teamId") in {identity.get("teamId"), pc.core().TECHNOLOGY_TEAM_ID}


# ------------------------------------------------------------------- policies

def _validate_policy(payload: PolicyRequest) -> dict[str, Any]:
    known_schedules = {value["id"] for value in schedules()}
    known_channels = {value["id"] for value in notifications.channels()}
    for level in payload.levels:
        for target in level.targets:
            if target.type == "schedule" and target.id not in known_schedules:
                raise HTTPException(422, f"Schedule {target.id} does not exist")
            if target.type == "channel" and target.id not in known_channels:
                raise HTTPException(422, f"Notification channel {target.id} does not exist")
    minutes = [level.afterMinutes for level in payload.levels]
    if minutes != sorted(minutes):
        raise HTTPException(422, "Levels must be ordered by afterMinutes")
    return {**payload.model_dump(), "name": pc.text(payload.name, 160), "description": pc.text(payload.description, 1000),
            "environments": [pc.text(value, 120) for value in payload.environments if str(value).strip()],
            "teamIds": [pc.text(value, 160) for value in payload.teamIds if str(value).strip()],
            "updatedAt": pc.stamp()}


def _environment_of(incident: dict[str, Any]) -> str | None:
    if incident.get("environment"):
        return str(incident["environment"])
    deployment_id = (incident.get("scope") or {}).get("deploymentId")
    item = pc.deployment(deployment_id) if deployment_id else None
    return (item or {}).get("environment")


def _team_of(incident: dict[str, Any]) -> str:
    deployment_id = (incident.get("scope") or {}).get("deploymentId")
    item = pc.deployment(deployment_id) if deployment_id else None
    return str((item or {}).get("teamId") or incident.get("teamId") or pc.core().TECHNOLOGY_TEAM_ID)


def match_policy(incident: dict[str, Any]) -> dict[str, Any] | None:
    environment, team = _environment_of(incident), _team_of(incident)
    for policy in sorted(policies(), key=lambda value: (int(value.get("priority", 100)), str(value.get("name")))):
        if not policy.get("enabled", True):
            continue
        if policy.get("severities") and incident.get("severity") not in policy["severities"]:
            continue
        if policy.get("environments") and environment not in policy["environments"]:
            continue
        if policy.get("teamIds") and team not in policy["teamIds"]:
            continue
        if policy.get("ruleIds") and incident.get("ruleId") not in policy["ruleIds"]:
            continue
        return policy
    return None


def resolve_level(policy: dict[str, Any], index: int, moment: datetime | None = None) -> dict[str, Any]:
    """The people/channels a level pages now."""
    level = (policy.get("levels") or [])[index]
    by_schedule = {value["id"]: value for value in schedules()}
    by_channel = {value["id"]: value for value in notifications.channels()}
    targets = []
    for target in level.get("targets") or []:
        if target.get("type") == "schedule":
            schedule = by_schedule.get(target.get("id"))
            person = on_call(schedule, moment) if schedule else None
            channel = (person or {}).get("channelId")
            targets.append({"type": "schedule", "id": target.get("id"), "name": (schedule or {}).get("name") or "deleted schedule",
                            "onCall": (person or {}).get("name"), "contact": (person or {}).get("contact"), "channelId": channel,
                            "channelName": (by_channel.get(channel) or {}).get("name") if channel else None})
        else:
            channel = by_channel.get(target.get("id"))
            targets.append({"type": "channel", "id": target.get("id"), "name": (channel or {}).get("name") or "deleted channel",
                            "channelId": target.get("id") if channel else None, "channelName": (channel or {}).get("name")})
    return {"level": index + 1, "afterMinutes": int(level.get("afterMinutes") or 0), "targets": targets}


# ------------------------------------------------------------------ escalation

def _page_event(incident: dict[str, Any], policy: dict[str, Any], resolved: dict[str, Any], repeat: int) -> dict[str, Any]:
    people = ", ".join(str(value.get("onCall") or value.get("name")) for value in resolved["targets"])
    label = f"PAGE L{resolved['level']}" + (f" (repeat {repeat})" if repeat else "")
    return {"kind": "alert", "severity": incident.get("severity") or "warning",
            "title": f"{label}: {incident.get('ruleName')} — {incident.get('targetName')}",
            "text": f"Firing since {incident.get('startedAt')} and not acknowledged. On call: {people}.",
            "fields": {"Policy": policy.get("name"), "Level": resolved["level"], "Incident": incident.get("id"), "On call": people},
            "alert": {"ruleId": incident.get("ruleId"), "metric": incident.get("metric"), "phase": "page", "targetId": incident.get("targetId"),
                      "value": incident.get("lastValue"), "threshold": incident.get("threshold")}}


def _send(channel_ids: list[str], event: dict[str, Any]) -> list[str]:
    enabled = {value["id"] for value in notifications.channels() if value.get("enabled", True)}
    selected = [value for value in dict.fromkeys(channel_ids) if value in enabled]
    # A page is addressed to a person: it bypasses the channel's event-kind and
    # minimum-severity filters, but never a disabled channel.
    return notifications.enqueue(selected, event, force=True) if selected else []


def escalate() -> dict[str, Any]:
    """Page every unacknowledged firing incident whose next level is due."""
    with _LOCK:
        current = pc.utcnow()
        incidents = [value for value in pc.load(alert_rules.INCIDENTS_FILE, []) if value.get("status") == "FIRING"]
        with pc.core().STATE_LOCK:
            state = pc.load(STATE_FILE, {})
        live = {value["id"] for value in incidents}
        state = {key: value for key, value in state.items() if key in live}
        sent: list[dict[str, Any]] = []
        for incident in incidents:
            entry = state.get(incident["id"]) or {"levels": [], "repeats": 0}
            if incident.get("acknowledgedAt"):
                entry["stopped"] = "acknowledged"
                state[incident["id"]] = entry
                continue
            policy = next((value for value in policies() if value.get("id") == entry.get("policyId")), None) or match_policy(incident)
            if policy is None:
                continue
            entry["policyId"] = policy["id"]
            started = pc.parse_time(incident.get("firingSince")) or current
            elapsed = (current - started).total_seconds()
            levels = policy.get("levels") or []
            due = [index for index, level in enumerate(levels)
                   if index not in entry["levels"] and elapsed >= int(level.get("afterMinutes") or 0) * 60]
            repeat = 0
            if not due and levels and len(entry["levels"]) >= len(levels) and int(policy.get("repeatLastLevelMinutes") or 0):
                last = pc.parse_time(entry.get("lastPagedAt")) or current
                if (current - last).total_seconds() >= int(policy["repeatLastLevelMinutes"]) * 60 and entry["repeats"] < MAX_REPEATS:
                    due, repeat = [len(levels) - 1], entry["repeats"] + 1
            scope = incident.get("scope") or {}
            for index in due:
                resolved = resolve_level(policy, index, current)
                record = {"id": pc.new_id(), "at": pc.stamp(), "incidentId": incident["id"], "ruleName": incident.get("ruleName"),
                          "targetName": incident.get("targetName"), "severity": incident.get("severity"), "policyId": policy["id"],
                          "policyName": policy.get("name"), "level": resolved["level"], "repeat": repeat, "source": "escalation",
                          "targets": resolved["targets"], "deliveryIds": [], "teamId": _team_of(incident)}
                window = maintenance.suppressing(deployment_id=scope.get("deploymentId"), plane_id=scope.get("dataPlaneId"))
                if window is not None:
                    record.update(suppressed=True, note=f"Suppressed by maintenance window {window.get('name')}")
                else:
                    channels = [value["channelId"] for value in resolved["targets"] if value.get("channelId")]
                    record["deliveryIds"] = _send(channels, _page_event(incident, policy, resolved, repeat))
                    if not record["deliveryIds"]:
                        record["note"] = "No enabled notification channel for the people on call"
                if index not in entry["levels"]:
                    entry["levels"].append(index)
                if repeat:
                    entry["repeats"] = repeat
                entry["lastPagedAt"] = current.isoformat()
                sent.append(record)
            state[incident["id"]] = entry
        with pc.core().STATE_LOCK:
            pc.save(STATE_FILE, state)
        _append_pages(sent)
        _STATE["ran"] = time.monotonic()
        return {"pages": len(sent), "incidents": len(incidents), "time": pc.stamp()}


def maybe_escalate() -> None:
    """production.TICK_HOOKS entry: escalate at most once per interval."""
    if _STATE["ran"] and time.monotonic() - _STATE["ran"] < float(SETTINGS["intervalSeconds"]):
        return
    escalate()


# ------------------------------------------------------------------------ API

def _find(values: list[dict[str, Any]], identifier: str, label: str) -> dict[str, Any]:
    found = next((value for value in values if value.get("id") == identifier), None)
    if found is None:
        raise HTTPException(404, f"{label} not found")
    return found


def register(router: APIRouter) -> None:
    @router.get("/oncall")
    def overview(request: Request):
        identity = pc.caller(request)
        visible = [public_schedule(value) for value in schedules() if _visible_schedule(identity, value)]
        output: dict[str, Any] = {"time": pc.stamp(), "schedules": visible, "intervalSeconds": SETTINGS["intervalSeconds"]}
        if pc.is_technology(identity):
            output["policies"] = [{**value, "levelsNow": [resolve_level(value, index) for index in range(len(value.get("levels") or []))]}
                                  for value in policies()]
        return output

    @router.get("/oncall/schedules/{schedule_id}/timeline")
    def schedule_timeline(schedule_id: str, request: Request, days: int = 14):
        identity = pc.caller(request)
        schedule = _find(schedules(), schedule_id, "Schedule")
        if not _visible_schedule(identity, schedule):
            raise HTTPException(404, "Schedule not found")
        return {"scheduleId": schedule_id, "shifts": timeline(schedule, max(1, min(90, days)))}

    @router.post("/oncall/schedules")
    def create_schedule(payload: ScheduleRequest, request: Request):
        identity = pc.require_technology(request)
        value = {"id": pc.new_id(), **_validate_schedule(payload, identity), "createdAt": pc.stamp()}
        with pc.core().STATE_LOCK:
            pc.save(SCHEDULES_FILE, schedules() + [value])
        pc.audit("oncall.schedule.create", value["id"], value["name"], identity=identity)
        return public_schedule(value)

    @router.put("/oncall/schedules/{schedule_id}")
    def update_schedule(schedule_id: str, payload: ScheduleRequest, request: Request):
        identity = pc.require_technology(request)
        with pc.core().STATE_LOCK:
            values = schedules()
            value = _find(values, schedule_id, "Schedule")
            value.update(_validate_schedule(payload, identity))
            pc.save(SCHEDULES_FILE, values)
        pc.audit("oncall.schedule.update", schedule_id, value["name"], identity=identity)
        return public_schedule(value)

    @router.delete("/oncall/schedules/{schedule_id}")
    def delete_schedule(schedule_id: str, request: Request):
        identity = pc.require_technology(request)
        used = [value["name"] for value in policies() if any(target.get("type") == "schedule" and target.get("id") == schedule_id
                                                             for level in value.get("levels") or [] for target in level.get("targets") or [])]
        if used:
            raise HTTPException(409, f"Used by escalation policies: {', '.join(used)}")
        with pc.core().STATE_LOCK:
            values = schedules()
            value = _find(values, schedule_id, "Schedule")
            pc.save(SCHEDULES_FILE, [item for item in values if item["id"] != schedule_id])
        pc.audit("oncall.schedule.delete", schedule_id, value.get("name", ""), identity=identity)
        return {"deleted": schedule_id}

    @router.post("/oncall/schedules/{schedule_id}/page")
    def page_now(schedule_id: str, payload: PageRequest, request: Request):
        """Page whoever is on call now (Technology Team, or an Application Manager of the schedule's team)."""
        identity = pc.require_manager(request)
        schedule = _find(schedules(), schedule_id, "Schedule")
        if not pc.is_technology(identity) and schedule.get("teamId") != identity.get("teamId"):
            raise HTTPException(404, "Schedule not found")
        person = on_call(schedule)
        if person is None:
            raise HTTPException(409, "Nobody is on call in this schedule")
        event = {"kind": "alert", "severity": payload.severity, "title": f"PAGE from {pc.actor(identity)['name']}: {schedule['name']}",
                 "text": pc.text(payload.message, 1000), "fields": {"Schedule": schedule["name"], "On call": person["name"]},
                 "alert": {"phase": "page", "manual": True}}
        delivery = _send([person["channelId"]] if person.get("channelId") else [], event)
        record = {"id": pc.new_id(), "at": pc.stamp(), "source": "manual", "severity": payload.severity, "message": pc.text(payload.message, 1000),
                  "scheduleId": schedule_id, "targets": [{"type": "schedule", "id": schedule_id, "name": schedule["name"], "onCall": person["name"],
                                                          "channelId": person.get("channelId")}],
                  "deliveryIds": delivery, "by": pc.actor(identity)["name"], "teamId": schedule.get("teamId"),
                  **({} if delivery else {"note": "The person on call has no enabled notification channel"})}
        _append_pages([record])
        pc.audit("oncall.page", schedule_id, f"Paged {person['name']}: {payload.message}", identity=identity, team_id=schedule.get("teamId"),
                 outcome="success" if delivery else "failure")
        return record

    @router.post("/oncall/policies")
    def create_policy(payload: PolicyRequest, request: Request):
        identity = pc.require_technology(request)
        value = {"id": pc.new_id(), **_validate_policy(payload), "createdAt": pc.stamp()}
        with pc.core().STATE_LOCK:
            pc.save(POLICIES_FILE, policies() + [value])
        pc.audit("oncall.policy.create", value["id"], value["name"], identity=identity)
        return value

    @router.put("/oncall/policies/{policy_id}")
    def update_policy(policy_id: str, payload: PolicyRequest, request: Request):
        identity = pc.require_technology(request)
        with pc.core().STATE_LOCK:
            values = policies()
            value = _find(values, policy_id, "Policy")
            value.update(_validate_policy(payload))
            pc.save(POLICIES_FILE, values)
        pc.audit("oncall.policy.update", policy_id, value["name"], identity=identity)
        return value

    @router.delete("/oncall/policies/{policy_id}")
    def delete_policy(policy_id: str, request: Request):
        identity = pc.require_technology(request)
        with pc.core().STATE_LOCK:
            values = policies()
            value = _find(values, policy_id, "Policy")
            pc.save(POLICIES_FILE, [item for item in values if item["id"] != policy_id])
        pc.audit("oncall.policy.delete", policy_id, value.get("name", ""), identity=identity)
        return {"deleted": policy_id}

    @router.post("/oncall/route")
    def route(payload: RouteRequest, request: Request):
        """Dry run: which policy and people an incident like this would page now. Nothing is sent."""
        pc.require_technology(request)
        incident = {"severity": payload.severity, "environment": payload.environment, "teamId": payload.teamId, "ruleId": payload.ruleId}
        policy = match_policy(incident)
        if policy is None:
            return {"policy": None, "levels": []}
        return {"policy": {"id": policy["id"], "name": policy["name"]},
                "levels": [resolve_level(policy, index) for index in range(len(policy.get("levels") or []))]}

    @router.get("/oncall/pages")
    def list_pages(request: Request, incidentId: str | None = None, limit: int = 200):
        identity = pc.caller(request)
        values = [value for value in pages() if pc.is_technology(identity) or value.get("teamId") == identity.get("teamId")]
        if incidentId:
            values = [value for value in values if value.get("incidentId") == incidentId]
        return list(reversed(values))[:max(1, min(1000, limit))]

    @router.post("/oncall/escalate")
    def escalate_now(request: Request):
        pc.require_technology(request)
        return escalate()
