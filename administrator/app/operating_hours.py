"""Operating hours: stop applications outside working hours and start them again.

For development, test and other environments that nobody uses at night or at the
weekend. A timetable covers one deployment, or (Technology Team) every deployment of
an environment: days of the week, an opening and a closing time, and a time zone.

* At closing time a RUNNING application is stopped.
* At opening time only what the timetable stopped is started. An application that a
  person stopped stays stopped, and one that a person started after closing time stays
  running until the next closing time.
* A new timetable takes effect at the next opening or closing time, never at once.
* Closing waits while a change freeze or a maintenance window covers the application.
  Opening does not wait for them: it only brings back what was running before.
* "Keep running" postpones closing once, for someone who works late.

Protected environments (Change control policy) cannot have operating hours. Actions run
with the role of the person who saved the timetable, and each one is audited.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, time as clock_time, timedelta, timezone, tzinfo
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from . import auto_recovery, change_control, notifications
from . import ops_common as oc
from . import prod_common as pc

TIMETABLES_FILE = "operating-hours.json"
STATE_FILE = "operating-hours-state.json"
EVENTS_FILE = "operating-hours-events.json"
MAX_TIMETABLES = 500
MAX_EVENTS = 1000
MAX_ACTIONS_PER_TICK = 5  # stopping waits for workers; do not hold up the other checks
MAX_START_ATTEMPTS = 3
MAX_KEEP_HOURS = 72
SETTINGS = {"intervalSeconds": 30.0}
_RAN = {"at": 0.0}
_LOCK = threading.Lock()
LOG = logging.getLogger(__name__)
CLOCK = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
OFFSET = re.compile(r"^([+-])(0[0-9]|1[0-4]):([0-5][0-9])$")


def zone_of(name: str) -> tzinfo:
    """UTC, a fixed offset such as +05:30, or an IANA name such as Asia/Kolkata."""
    if name.upper() == "UTC":
        return timezone.utc
    match = OFFSET.match(name)
    if match:
        offset = timedelta(hours=int(match[2]), minutes=int(match[3]))
        return timezone(-offset if match[1] == "-" else offset)
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:  # unknown name, or a server without time zone data (Windows)
        raise ValueError(f"Time zone {name!r} is not known on this server. Use an offset such as +05:30, or UTC.") from None


class TimetableRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    deploymentId: str | None = Field(default=None, max_length=160)
    environment: str | None = Field(default=None, max_length=120)
    days: list[int] = Field(min_length=1, max_length=7)  # 0 = Monday
    opens: str = Field(pattern=CLOCK)
    closes: str = Field(pattern=CLOCK)
    timeZone: str = Field(default="UTC", min_length=1, max_length=64)
    enabled: bool = True

    @field_validator("days")
    @classmethod
    def known_days(cls, value: list[int]) -> list[int]:
        if any(day not in range(7) for day in value):
            raise ValueError("Days are numbers from 0 (Monday) to 6 (Sunday)")
        return sorted(set(value))

    @field_validator("name")
    @classmethod
    def visible_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Enter a name")
        return value.strip()

    @field_validator("timeZone")
    @classmethod
    def known_zone(cls, value: str) -> str:
        zone_of(value.strip())
        return value.strip()


class KeepRequest(BaseModel):
    hours: int = Field(ge=0, le=MAX_KEEP_HOURS)  # 0 = close as planned again


def timetables() -> list[dict[str, Any]]:
    return pc.load(TIMETABLES_FILE, [])


def events() -> list[dict[str, Any]]:
    return pc.load(EVENTS_FILE, [])


def spans(value: dict[str, Any], moment: datetime, days: int = 9) -> list[tuple[datetime, datetime]]:
    """Open spans around ``moment`` in UTC, in order, touching spans joined.

    Equal opening and closing times mean the whole day; a closing time before the
    opening time is on the next day."""
    zone = zone_of(value["timeZone"])
    first = moment.astimezone(zone).date() - timedelta(days=2)
    opens, closes = clock_time.fromisoformat(value["opens"]), clock_time.fromisoformat(value["closes"])
    output: list[tuple[datetime, datetime]] = []
    for index in range(days + 2):
        day = first + timedelta(days=index)
        if day.weekday() not in value["days"]:
            continue
        # Wall-clock time on both ends, so a day with a clock change still opens and closes on time.
        start = datetime.combine(day, opens, zone).astimezone(timezone.utc)
        end = datetime.combine(day + timedelta(days=closes <= opens), closes, zone).astimezone(timezone.utc)
        if end <= start:
            continue  # the hour the clock skips
        if output and start <= output[-1][1]:
            output[-1] = (output[-1][0], max(end, output[-1][1]))
        else:
            output.append((start, end))
    return output


def is_open(value: dict[str, Any], moment: datetime) -> bool:
    keep = pc.parse_time(value.get("keepUntil"))
    return bool(keep and moment < keep) or any(start <= moment < end for start, end in spans(value, moment))


def next_change(value: dict[str, Any], moment: datetime) -> datetime | None:
    """When the timetable opens or closes next; None when it is always open."""
    now_open = is_open(value, moment)
    keep = pc.parse_time(value.get("keepUntil"))
    edges = {edge for span in spans(value, moment) for edge in span} | ({keep} if keep else set())
    horizon = moment + timedelta(days=8)
    return next((edge for edge in sorted(edges) if moment < edge <= horizon and is_open(value, edge) != now_open), None)


def open_hours_per_week(value: dict[str, Any]) -> float:
    opens, closes = clock_time.fromisoformat(value["opens"]), clock_time.fromisoformat(value["closes"])
    minutes = (closes.hour * 60 + closes.minute - opens.hour * 60 - opens.minute) % 1440 or 1440
    return round(min(168, len(value["days"]) * minutes / 60), 1)


def _record(item: dict[str, Any], value: dict[str, Any], result: str, detail: str) -> dict[str, Any]:
    event = {"id": pc.new_id(), "at": pc.stamp(), "deploymentId": item["id"], "application": item.get("application"),
             "environment": item.get("environment"), "teamId": item.get("teamId", pc.core().TECHNOLOGY_TEAM_ID),
             "timetableId": value["id"], "timetableName": value["name"], "result": result, "detail": pc.text(detail, 500)}
    with oc.lock():
        pc.save(EVENTS_FILE, pc.bounded([*events(), event], MAX_EVENTS))
    failed = result.endswith("FAILED")
    pc.audit("operating-hours." + result.lower().replace("_", "-"), item["id"], f"{value['name']}: {event['detail']}",
             identity=value.get("owner"), team_id=event["teamId"], outcome="failure" if failed else "success")
    if failed:
        notifications.notify("alert", f"Operating hours could not {'start' if result == 'START_FAILED' else 'stop'}: "
                                      f"{item.get('application') or item['id']}", severity="warning", text=event["detail"],
                             fields={"Application": item.get("application"), "Environment": item.get("environment"),
                                     "Deployment": item["id"], "Timetable": value["name"]})
    return event


def _busy(item: dict[str, Any]) -> str | None:
    try:
        pc.core().require_no_rollout(item)
    except HTTPException:
        return "another worker operation is in progress"
    return None


def _act(item: dict[str, Any], value: dict[str, Any], action: str) -> str | None:
    """None when done, else why it failed."""
    try:
        pc.core().lifecycle(item["id"], action, pc.service_request(value.get("owner") or {}))
        return None
    except HTTPException as error:
        return str(error.detail)
    except Exception as error:
        LOG.exception("Operating hours could not %s an application", action)
        return type(error).__name__


def evaluate() -> list[dict[str, Any]]:
    """Stop what closed and start what opened since the last check."""
    with _LOCK:
        values = timetables()
        state = pc.load(STATE_FILE, {})
        previous, now, output, actions, covered = {key: dict(entry) for key, entry in state.items()}, pc.utcnow(), [], 0, set()
        applications = {item["id"]: item for item in pc.deployments()} if values or state else {}
        for item in applications.values() if values else []:
            value = auto_recovery.policy_for(item, values)
            if value is None or item.get("state") == "UNDEPLOYED" or change_control.protected(item.get("environment")):
                continue
            covered.add(item["id"])
            phase = "open" if is_open(value, now) else "closed"
            entry = dict(state.get(item["id"]) or {})
            if entry.pop("stopping", None) and item.get("state") != "RUNNING":
                # The Control Plane ended while it closed this one. It is ours to start again.
                entry.update(phase="closed", stopped=True)
            version = value.get("updatedAt") or value.get("createdAt")
            if (entry.get("timetableId"), entry.get("version")) != (value["id"], version):
                # New or edited: remember where we are and wait for the next change.
                # What was stopped before is still ours to start.
                entry = {"timetableId": value["id"], "version": version, "phase": phase if not entry.get("stopped") else "closed",
                         **({"stopped": True} if entry.get("stopped") else {})}
            if item.get("state") == "RUNNING" and entry.get("stopped"):
                entry.pop("stopped")  # someone started it: it is theirs until the next closing time
            if entry["phase"] == phase:
                entry.pop("waiting", None)  # what it waited for has passed
            if entry["phase"] != phase and actions < MAX_ACTIONS_PER_TICK:
                def remember(entry=entry, key=item["id"]) -> None:
                    pc.save(STATE_FILE, {**state, key: dict(entry)})
                done = _change(item, value, entry, phase, remember)
                if done:
                    output.append(done)
                    actions += 1
            state[item["id"]] = entry
        # An application stopped by a timetable that is now off is still ours to start when it is on again,
        # unless someone started it in the meantime.
        state = {key: entry for key, entry in state.items() if key in covered
                 or entry.get("stopped") and key in applications and applications[key].get("state") != "RUNNING"}
        if state != previous:
            pc.save(STATE_FILE, state)
        return output


def _change(item: dict[str, Any], value: dict[str, Any], entry: dict[str, Any], phase: str,
            remember: Callable[[], None]) -> dict[str, Any] | None:
    current = pc.deployment(item["id"]) or item
    if phase == "closed":
        if current.get("state") != "RUNNING":
            entry.update(phase=phase)  # nothing to stop, and nothing to start later
            entry.pop("waiting", None)
            return None
        reason = auto_recovery._blocked(current)
        if reason:
            entry["waiting"] = reason
            return None
        entry.pop("waiting", None)
        entry["stopping"] = True
        remember()  # a stop waits for work in progress; the end of the Control Plane meanwhile must not lose whose stop it was
        problem = _act(current, value, "stop")
        entry.pop("stopping")
        entry["phase"] = phase
        if problem:
            return _record(item, value, "STOP_FAILED", f"{problem}. It keeps running until the next closing time.")
        entry["stopped"] = True
        return _record(item, value, "STOPPED", f"Closed at {value['closes']} ({value['timeZone']})")
    if not entry.get("stopped") or current.get("state") not in {"STOPPED", "FAILED"}:
        entry.update(phase=phase)
        for key in ("stopped", "attempts", "waiting"):
            entry.pop(key, None)
        return None
    reason = _busy(current)
    if reason:
        entry["waiting"] = reason
        return None
    entry.pop("waiting", None)
    entry["attempts"] = int(entry.get("attempts") or 0) + 1
    problem = _act(current, value, "start")
    if problem and entry["attempts"] < MAX_START_ATTEMPTS:
        return _record(item, value, "START_FAILED", f"{problem}. Attempt {entry['attempts']} of {MAX_START_ATTEMPTS}; it is tried again.")
    attempts = entry.pop("attempts")
    entry.pop("stopped", None)
    entry["phase"] = phase
    if problem:
        return _record(item, value, "START_FAILED", f"{problem}. Gave up after {attempts} attempts: someone must start it.")
    return _record(item, value, "STARTED", f"Opened at {value['opens']} ({value['timeZone']})")


def maybe_evaluate() -> None:
    if time.monotonic() - _RAN["at"] < SETTINGS["intervalSeconds"] and _RAN["at"]:
        return
    _RAN["at"] = time.monotonic()
    evaluate()


def register(router: APIRouter) -> None:
    visible = auto_recovery.visible

    def validated(payload: TimetableRequest, request: Request, timetable_id: str | None = None) -> dict[str, Any]:
        identity = pc.caller(request)
        if bool(payload.deploymentId) == bool(payload.environment):
            raise HTTPException(422, "Choose either one deployment or one environment")
        if payload.deploymentId:
            item, identity = oc.writable_deployment(request, payload.deploymentId)
            environment, team_id = item.get("environment"), item.get("teamId", pc.core().TECHNOLOGY_TEAM_ID)
        else:
            pc.require_technology(request)
            environment, team_id = payload.environment, pc.core().TECHNOLOGY_TEAM_ID
        if change_control.protected(environment):
            raise HTTPException(409, f"{environment} is a protected environment, so its applications cannot have operating hours")
        if any(value["id"] != timetable_id and value.get("deploymentId") == payload.deploymentId
               and value.get("environment") == payload.environment for value in timetables()):
            raise HTTPException(409, "Operating hours for this scope already exist; edit them instead")
        return {**payload.model_dump(), "teamId": team_id,
                "owner": {**pc.actor(identity), "controlPlaneAccess": bool(identity.get("controlPlaneAccess")), "teamKind": identity.get("teamKind")}}

    def writable(timetable_id: str, request: Request) -> dict[str, Any]:
        value = next((row for row in timetables() if row["id"] == timetable_id and visible(request, row)), None)
        if value is None:
            raise HTTPException(404, "Operating hours not found")
        deployment = pc.deployment(value["deploymentId"]) if value.get("deploymentId") else None
        if deployment:
            pc.core().require_application_write(request, deployment)
        elif not value.get("deploymentId"):
            pc.require_technology(request)
        elif not oc.can_manage(pc.caller(request)):
            raise HTTPException(403, "Application Viewer access is read-only")
        return value

    def store(value: dict[str, Any]) -> None:
        pc.save(TIMETABLES_FILE, [value if row["id"] == value["id"] else row for row in timetables()])

    @router.get("/hours")
    def hours(request: Request):
        now, values, state = pc.utcnow(), timetables(), pc.load(STATE_FILE, {})
        rows, applications = [], []
        for value in values:
            if visible(request, value):
                change = next_change(value, now)
                keep = pc.parse_time(value.get("keepUntil"))
                rows.append({**{key: val for key, val in value.items() if key != "owner"}, "owner": (value.get("owner") or {}).get("name"),
                             "openNow": is_open(value, now), "nextChange": pc.stamp(change) if change else None,
                             "keepUntil": value["keepUntil"] if keep and keep > now else None,
                             "openHoursPerWeek": open_hours_per_week(value)})
        for item in pc.visible_deployments(request) if values else []:
            value, entry = auto_recovery.policy_for(item, values), state.get(item["id"]) or {}
            if value is None or item.get("state") == "UNDEPLOYED" or change_control.protected(item.get("environment")):
                continue
            applications.append({"deploymentId": item["id"], "application": item.get("application"), "environment": item.get("environment"),
                                 "state": item.get("state"), "timetable": value["name"], "openNow": is_open(value, now),
                                 "startsAgain": bool(entry.get("stopped")), "waiting": entry.get("waiting")})
        return {"timetables": rows, "applications": applications,
                "events": [value for value in reversed(events()) if visible(request, value)][:200]}

    @router.post("/hours")
    def create(payload: TimetableRequest, request: Request):
        with oc.lock():
            values = timetables()
            if len(values) >= MAX_TIMETABLES:
                raise HTTPException(409, f"At most {MAX_TIMETABLES} timetables")
            value = {"id": pc.new_id(), **validated(payload, request), "createdAt": pc.stamp()}
            pc.save(TIMETABLES_FILE, [*values, value])
        pc.audit("operating-hours.create", value["id"], value["name"], identity=pc.caller(request), team_id=value["teamId"])
        return {"id": value["id"], "name": value["name"]}

    @router.put("/hours/{timetable_id}")
    def update(timetable_id: str, payload: TimetableRequest, request: Request):
        with oc.lock():
            value = {**writable(timetable_id, request), **validated(payload, request, timetable_id), "updatedAt": pc.stamp()}
            store(value)
        pc.audit("operating-hours.update", timetable_id, value["name"], identity=pc.caller(request), team_id=value["teamId"])
        return {"id": timetable_id, "name": value["name"]}

    @router.post("/hours/{timetable_id}/keep")
    def keep(timetable_id: str, payload: KeepRequest, request: Request):
        """Stay open for the next hours, or (0) close as planned again."""
        with oc.lock():
            value = dict(writable(timetable_id, request))
            until = pc.stamp(pc.utcnow() + timedelta(hours=payload.hours)) if payload.hours else None
            value.pop("keepUntil", None)
            if until:
                value["keepUntil"] = until
            store(value)
        pc.audit("operating-hours.keep", timetable_id, f"{value['name']}: {'open until ' + until if until else 'closes as planned'}",
                 identity=pc.caller(request), team_id=value["teamId"])
        return {"id": timetable_id, "keepUntil": until}

    @router.delete("/hours/{timetable_id}")
    def delete(timetable_id: str, request: Request):
        with oc.lock():
            value = writable(timetable_id, request)
            pc.save(TIMETABLES_FILE, [row for row in timetables() if row["id"] != timetable_id])
            stopped = [key for key, entry in pc.load(STATE_FILE, {}).items() if entry.get("timetableId") == timetable_id and entry.get("stopped")]
        pc.audit("operating-hours.delete", timetable_id, value["name"], identity=pc.caller(request), team_id=value["teamId"])
        return {"deleted": True, "id": timetable_id, "stillStopped": len(stopped)}
