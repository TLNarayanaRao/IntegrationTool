"""On-call schedules and escalation policies.

* **Schedules** rotate a list of members through fixed shifts (``shiftHours``
  from ``startsAt``), with time-bounded overrides (holiday cover, swaps). Each
  member is paged through a notification channel (Rollouts & alerting →
  Notification channels: e-mail, Slack, Teams or a webhook such as a paging
  service).
* **Escalation policies** route firing alert incidents by severity,
  environment, team and alert rule to ordered levels. Level N pages its targets
  (the person on call in a schedule, or a channel) ``afterMinutes`` after the
  incident started firing, until someone acknowledges it (Rollouts & alerting →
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
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response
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
    timeZone: str = Field(default="", max_length=64)  # handover keeps this zone's wall-clock time; blank: a fixed number of hours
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
    # Shifts are counted from these moments: one that overflows would break the page and every escalation.
    return pc.require_date(value, field)


def _shift(schedule: dict[str, Any], start: datetime, moment: datetime) -> tuple[int, datetime, datetime]:
    """(number, start, end) of the regular shift at ``moment``."""
    length = timedelta(hours=int(schedule.get("shiftHours") or 168))
    index = int((moment - start) // length)
    name = str(schedule.get("timeZone") or "")
    if name:
        from .operating_hours import zone_of
        try:
            zone = zone_of(name)
        except ValueError:  # saved on a server that knew the zone
            LOG.warning("On-call schedule %s: time zone %s is not known on this server; handovers use fixed hours", schedule.get("id"), name)
        else:
            try:
                first = start.astimezone(zone).replace(tzinfo=None)

                def begins(number: int) -> datetime:
                    return (first + length * number).replace(tzinfo=zone).astimezone(timezone.utc)
                number = index
                while begins(number) > moment:
                    number -= 1
                while begins(number + 1) <= moment:
                    number += 1
                return number, begins(number), begins(number + 1)
            except OverflowError:  # saved before such start dates were refused; someone must stay on call
                LOG.warning("On-call schedule %s starts at %s; handovers use fixed hours", schedule.get("id"), schedule.get("startsAt"))
    return index, start + length * index, start + length * (index + 1)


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
    index, since, until = _shift(schedule, start, moment)
    member = members[index % len(members)]
    return {"name": member.get("name"), "channelId": member.get("channelId"), "contact": member.get("contact") or "",
            "since": since.isoformat(), "until": until.isoformat(), "override": False}


def _handover(schedule: dict[str, Any], current: dict[str, Any], moment: datetime) -> datetime:
    """When ``current`` ends: an override may start inside a shift."""
    until = pc.parse_time(current["until"]) or moment
    starts = [pc.parse_time(value.get("startsAt")) for value in schedule.get("overrides") or []]
    return min([value for value in starts if value and moment < value < until] or [until])


def _ics_text(value: Any) -> str:
    text = str(value or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return " ".join(text.replace("\r", "\n").split("\n"))


def _ics_line(text: str) -> str:
    """One iCalendar content line, folded at 75 bytes (RFC 5545 section 3.1)."""
    output, size = [], 0
    for letter in text:
        width = len(letter.encode("utf-8"))
        if size + width > 74:
            output.append("\r\n ")
            size = 1
        output.append(letter)
        size += width
    return "".join(output) + "\r\n"


def calendar(schedule: dict[str, Any], days: int) -> str:
    """The shifts of the next ``days`` days as an iCalendar file for Outlook, Google Calendar and others."""
    def moment(value: str) -> str:
        return (pc.parse_time(value) or pc.utcnow()).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//MINA//Control Plane on-call//EN", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
             f"X-WR-CALNAME:{_ics_text('On call: ' + str(schedule.get('name') or ''))}"]
    for shift in timeline(schedule, days):
        lines += ["BEGIN:VEVENT", f"UID:{schedule.get('id')}-{moment(shift['until'])}@mina-control-plane", f"DTSTAMP:{moment(pc.stamp())}",
                  f"DTSTART:{moment(shift['since'])}", f"DTEND:{moment(shift['until'])}",
                  f"SUMMARY:{_ics_text('On call: ' + str(shift['name'] or ''))}",
                  f"DESCRIPTION:{_ics_text(schedule.get('name'))}" + (_ics_text(f", contact {shift['contact']}") if shift.get("contact") else "")
                  + (_ics_text(", override") if shift["override"] else ""), "TRANSP:TRANSPARENT", "END:VEVENT"]
    return "".join(_ics_line(line) for line in [*lines, "END:VCALENDAR"])


def timeline(schedule: dict[str, Any], days: int) -> list[dict[str, Any]]:
    """Shifts (and overrides) from now for ``days`` days."""
    output: list[dict[str, Any]] = []
    moment, end = pc.utcnow(), pc.utcnow() + timedelta(days=days)
    while moment < end and len(output) < 500:
        current = on_call(schedule, moment)
        if current is None:
            break
        cut = _handover(schedule, current, moment)
        output.append({**current, "since": moment.isoformat(), "until": cut.isoformat()})
        moment = cut
    return output


def public_schedule(schedule: dict[str, Any]) -> dict[str, Any]:
    now = pc.utcnow()
    current = on_call(schedule, now)
    return {**schedule, "onCallNow": {**current, "until": _handover(schedule, current, now).isoformat()} if current else None}


def _validate_schedule(payload: ScheduleRequest, identity: dict[str, Any]) -> dict[str, Any]:
    if not pc.text(payload.name, 160):
        raise HTTPException(422, "A name is required")
    _time(payload.startsAt, "startsAt")
    if payload.timeZone.strip():
        from .operating_hours import zone_of
        try:
            zone_of(payload.timeZone.strip())
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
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
            "timeZone": payload.timeZone.strip(),
            "members": [value.model_dump() for value in payload.members], "overrides": overrides,
            "updatedAt": pc.stamp(), "updatedBy": pc.actor(identity)["name"]}


def _visible_schedule(identity: dict[str, Any], schedule: dict[str, Any]) -> bool:
    return schedule.get("teamId") == pc.core().TECHNOLOGY_TEAM_ID or pc.reads_team(identity, schedule.get("teamId"))


# ------------------------------------------------------------------- policies

def _validate_policy(payload: PolicyRequest) -> dict[str, Any]:
    if not pc.text(payload.name, 160):
        raise HTTPException(422, "A name is required")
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


def _deployment_of(incident: dict[str, Any], known: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """The deployment an incident is about; ``known`` (by id) spares reading the inventory per incident."""
    deployment_id = (incident.get("scope") or {}).get("deploymentId")
    if not deployment_id:
        return {}
    return (known.get(deployment_id) if known is not None else pc.deployment(deployment_id)) or {}


def _environment_of(incident: dict[str, Any], known: dict[str, dict[str, Any]] | None = None) -> str | None:
    if incident.get("environment"):
        return str(incident["environment"])
    return _deployment_of(incident, known).get("environment")


def _team_of(incident: dict[str, Any], known: dict[str, dict[str, Any]] | None = None) -> str:
    return str(_deployment_of(incident, known).get("teamId") or incident.get("teamId") or pc.core().TECHNOLOGY_TEAM_ID)


def match_policy(incident: dict[str, Any], known: dict[str, dict[str, Any]] | None = None) -> dict[str, Any] | None:
    environment, team = _environment_of(incident, known), _team_of(incident, known)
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
        known = pc.deployment_index() if incidents else {}
        for incident in incidents:
            entry = state.get(incident["id"]) or {"levels": [], "repeats": 0}
            if incident.get("acknowledgedAt"):
                entry["stopped"] = "acknowledged"
                state[incident["id"]] = entry
                continue
            policy = next((value for value in policies() if value.get("id") == entry.get("policyId") and value.get("enabled", True)),
                          None) or match_policy(incident, known)
            if policy is None:
                continue
            entry["policyId"] = policy["id"]
            started = pc.parse_time(incident.get("firingSince")) or current
            scope = incident.get("scope") or {}
            window = maintenance.suppressing(deployment_id=scope.get("deploymentId"), plane_id=scope.get("dataPlaneId"))
            if window is not None:
                entry["suppressedAt"] = current.isoformat()
            else:  # escalation starts when the window ends: nobody was told before
                entry.pop("suppressedLevels", None)
                started = max(started, pc.parse_time(entry.get("suppressedAt")) or started)
            elapsed = (current - started).total_seconds()
            levels = policy.get("levels") or []
            due = [index for index, level in enumerate(levels)
                   if index not in entry["levels"] and elapsed >= int(level.get("afterMinutes") or 0) * 60]
            repeat = 0
            if not due and levels and len(entry["levels"]) >= len(levels) and int(policy.get("repeatLastLevelMinutes") or 0):
                last = pc.parse_time(entry.get("lastPagedAt")) or current
                if (current - last).total_seconds() >= int(policy["repeatLastLevelMinutes"]) * 60 and entry["repeats"] < MAX_REPEATS:
                    due, repeat = [len(levels) - 1], entry["repeats"] + 1
            for index in due:
                if window is not None and index in entry.get("suppressedLevels", []):
                    continue
                resolved = resolve_level(policy, index, current)
                record = {"id": pc.new_id(), "at": pc.stamp(), "incidentId": incident["id"], "ruleName": incident.get("ruleName"),
                          "targetName": incident.get("targetName"), "severity": incident.get("severity"), "policyId": policy["id"],
                          "policyName": policy.get("name"), "level": resolved["level"], "repeat": repeat, "source": "escalation",
                          "targets": resolved["targets"], "deliveryIds": [], "teamId": _team_of(incident, known)}
                if window is not None:
                    record.update(suppressed=True, note=f"Suppressed by maintenance window {window.get('name')}; paged when it ends")
                    entry.setdefault("suppressedLevels", []).append(index)
                    sent.append(record)
                    continue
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

    @router.get("/oncall/schedules/{schedule_id}/calendar")
    def schedule_calendar(schedule_id: str, request: Request, days: int = 90):
        """The rota as an .ics file to import into a calendar."""
        schedule = _find(schedules(), schedule_id, "Schedule")
        if not _visible_schedule(pc.caller(request), schedule):
            raise HTTPException(404, "Schedule not found")
        return Response(calendar(schedule, max(1, min(366, days))), media_type="text/calendar; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="on-call-{pc.file_part(schedule.get("name"))}.ics"'})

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
        values = [value for value in pages() if pc.reads_team(identity, value.get("teamId"))]
        if incidentId:
            values = [value for value in values if value.get("incidentId") == incidentId]
        return list(reversed(values))[:max(1, min(1000, limit))]

    @router.post("/oncall/escalate")
    def escalate_now(request: Request):
        pc.require_technology(request)
        return escalate()
