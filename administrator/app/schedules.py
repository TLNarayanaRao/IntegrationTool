"""Schedule control for timer Starter Tasks.

Per deployment, operators can

* **pause / resume** a timer without restarting workers (the engine stops
  firing it through its intake controls; listeners and HTTP starters are
  managed in Intake controls),
* **run now**: one job of the Task starts at once in a separate runtime
  process, as if the timer had fired; the regular schedule is unaffected,
* define **blackout windows** - one-off (``startsAt``/``endsAt``) or daily
  (``HH:MM``-``HH:MM`` UTC on chosen weekdays, may cross midnight) - during
  which the listed starters (default: every timer) take no work,
* **pause during maintenance**: timers also pause while a maintenance window
  covering the deployment or its machine is active.

The next run time comes from the engine (interval timers report it); the
next blackout is computed here. Every change is audited.
"""
from __future__ import annotations

import re
from datetime import datetime, time as clock_time, timedelta, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import maintenance
from . import ops_common as oc
from . import prod_common as pc
from . import runtime_commands

SCHEDULES_FILE = "schedules.json"
MAX_BLACKOUTS = 50
HHMM = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")


class ReasonRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class RunNowRequest(ReasonRequest):
    input: Any = None
    timeoutSeconds: int | None = Field(default=None, ge=5, le=runtime_commands.MAX_TIMEOUT_SECONDS)
    expiresInSeconds: int | None = Field(default=None, ge=30, le=runtime_commands.MAX_EXPIRY_SECONDS)


class SettingsRequest(BaseModel):
    pauseDuringMaintenance: bool


class BlackoutRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    type: str = "once"
    starterIds: list[str] = Field(default_factory=list, max_length=200)
    startsAt: str | None = None
    endsAt: str | None = None
    dailyStart: str | None = None
    dailyEnd: str | None = None
    days: list[int] = Field(default_factory=lambda: list(range(7)), max_length=7)
    reason: str = Field(default="", max_length=500)


def documents() -> dict[str, Any]:
    return oc.load(SCHEDULES_FILE, {})


def document(deployment_id: str) -> dict[str, Any]:
    value = documents().get(deployment_id)
    return value if isinstance(value, dict) else {"starters": {}, "blackouts": [], "pauseDuringMaintenance": False}


def _update(deployment_id: str, change) -> dict[str, Any]:
    with oc.lock():
        values = documents()
        current = values.get(deployment_id) if isinstance(values.get(deployment_id), dict) else \
            {"starters": {}, "blackouts": [], "pauseDuringMaintenance": False}
        now = pc.utcnow()  # drop long-expired windows first: they must not count towards the limit
        current["blackouts"] = [value for value in current.get("blackouts", []) if value.get("type") == "daily"
                                or (pc.parse_time(value.get("endsAt")) or now) > now - timedelta(days=7)]
        change(current)
        values[deployment_id] = current
        known = {item["id"] for item in pc.deployments()}
        oc.save(SCHEDULES_FILE, {key: value for key, value in values.items() if key in known})
        return current


# ------------------------------------------------------------------ blackouts

def _daily_bounds(blackout: dict[str, Any], day: datetime) -> tuple[datetime, datetime]:
    start = datetime.combine(day.date(), clock_time.fromisoformat(blackout["dailyStart"]), timezone.utc)
    end = datetime.combine(day.date(), clock_time.fromisoformat(blackout["dailyEnd"]), timezone.utc)
    if end <= start:
        end += timedelta(days=1)
    return start, end


def occurrence(blackout: dict[str, Any], moment: datetime) -> tuple[datetime, datetime] | None:
    """The active occurrence at ``moment``, else None."""
    if blackout.get("type") == "daily":
        for offset in (0, -1):  # a window that started yesterday may still be open
            day = moment + timedelta(days=offset)
            if day.weekday() not in blackout.get("days", []):
                continue
            start, end = _daily_bounds(blackout, day)
            if start <= moment < end:
                return start, end
        return None
    start, end = pc.parse_time(blackout.get("startsAt")), pc.parse_time(blackout.get("endsAt"))
    return (start, end) if start and end and start <= moment < end else None


def next_occurrence(blackout: dict[str, Any], moment: datetime) -> tuple[datetime, datetime] | None:
    active = occurrence(blackout, moment)
    if active:
        return active
    if blackout.get("type") == "daily":
        for offset in range(0, 8):
            day = moment + timedelta(days=offset)
            if day.weekday() in blackout.get("days", []):
                start, end = _daily_bounds(blackout, day)
                if start > moment:
                    return start, end
        return None
    start, end = pc.parse_time(blackout.get("startsAt")), pc.parse_time(blackout.get("endsAt"))
    return (start, end) if start and end and start > moment else None


def applies(blackout: dict[str, Any], starter: dict[str, Any]) -> bool:
    listed = blackout.get("starterIds") or []
    return starter["taskId"] in listed if listed else starter["kind"] == "timer"


def paused_reasons(item: dict[str, Any], moment: datetime | None = None) -> dict[str, str]:
    """Starter Task id -> why the schedule keeps it paused right now."""
    moment = moment or pc.utcnow()
    doc = document(item["id"])
    output: dict[str, str] = {}
    starters = oc.starters(item)
    maintenance_window = None
    if doc.get("pauseDuringMaintenance"):
        maintenance_window = next((window for window in maintenance.active_windows(moment)
                                   if maintenance.in_scope(window, deployment_id=item["id"], plane_id=pc.plane_of(item))), None)
    for starter in starters:
        manual = (doc.get("starters") or {}).get(starter["taskId"]) or {}
        if manual.get("paused"):
            output[starter["taskId"]] = f"schedule paused by {manual.get('by') or 'an operator'}"
            continue
        blackout = next((value for value in doc.get("blackouts", []) if applies(value, starter) and occurrence(value, moment)), None)
        if blackout:
            output[starter["taskId"]] = f"blackout window '{blackout.get('name')}'"
        elif maintenance_window and starter["kind"] == "timer":
            output[starter["taskId"]] = f"maintenance window '{maintenance_window.get('name')}'"
    return output


def view(item: dict[str, Any]) -> dict[str, Any]:
    moment = pc.utcnow()
    doc = document(item["id"])
    reasons = paused_reasons(item, moment)
    status = oc.merged_starter_status(item["id"])
    rows = []
    for starter in oc.starters(item):
        if starter["kind"] != "timer" and not any(starter["taskId"] in (value.get("starterIds") or []) for value in doc.get("blackouts", [])):
            continue
        manual = (doc.get("starters") or {}).get(starter["taskId"]) or {}
        upcoming = sorted(((window, span) for window in doc.get("blackouts", []) if applies(window, starter)
                           for span in [next_occurrence(window, moment)] if span), key=lambda pair: pair[1][0])
        live = status.get(starter["taskId"]) or {}
        rows.append({**starter, "paused": bool(manual.get("paused")), "pausedBy": manual.get("by"), "pausedAt": manual.get("at"),
                     "pauseReason": manual.get("reason"), "effectivePaused": starter["taskId"] in reasons,
                     "pausedBecause": reasons.get(starter["taskId"]), "nextRunAt": live.get("nextRunAt"),
                     "lastJobAt": live.get("lastJobAt"), "inFlight": live.get("inFlight"), "starterStopped": starter["state"] == "STOPPED",
                     "nextBlackout": {"name": upcoming[0][0].get("name"), "startsAt": upcoming[0][1][0].isoformat(),
                                      "endsAt": upcoming[0][1][1].isoformat(), "active": upcoming[0][1][0] <= moment}
                     if upcoming else None})
    maintenance_active = any(maintenance.in_scope(window, deployment_id=item["id"], plane_id=pc.plane_of(item))
                             for window in maintenance.active_windows(moment))
    return {"deploymentId": item["id"], "application": item.get("application"), "environment": item.get("environment"),
            "state": item.get("state"), "timers": rows, "blackouts": doc.get("blackouts", []),
            "pauseDuringMaintenance": bool(doc.get("pauseDuringMaintenance")), "maintenanceActive": maintenance_active,
            "supported": oc.hot_controls_supported(item), "time": moment.isoformat()}


def validated_blackout(payload: BlackoutRequest, item: dict[str, Any]) -> dict[str, Any]:
    known = {value["taskId"] for value in oc.starters(item)}
    unknown = [value for value in payload.starterIds if value not in known]
    if unknown:
        raise HTTPException(404, f"Unknown Starter Tasks: {', '.join(unknown[:5])}")
    if not pc.text(payload.name, 120):
        raise HTTPException(422, "A name is required")
    blackout = {"id": pc.new_id(), "name": pc.text(payload.name, 120), "type": payload.type,
                "starterIds": list(dict.fromkeys(payload.starterIds)), "reason": pc.text(payload.reason, 500)}
    if payload.type == "once":
        starts, ends = pc.require_date(payload.startsAt, "startsAt"), pc.require_date(payload.endsAt, "endsAt")
        if ends <= starts:
            raise HTTPException(422, "endsAt must be after startsAt")
        if ends <= pc.utcnow():
            raise HTTPException(422, "The blackout window has already ended")
        if ends - starts > timedelta(days=31):
            raise HTTPException(422, "A blackout window can last at most 31 days")
        blackout.update(startsAt=starts.isoformat(), endsAt=ends.isoformat())
    elif payload.type == "daily":
        if not (payload.dailyStart and HHMM.fullmatch(payload.dailyStart) and payload.dailyEnd and HHMM.fullmatch(payload.dailyEnd)):
            raise HTTPException(422, "Daily windows need dailyStart and dailyEnd as HH:MM (UTC)")
        if payload.dailyStart == payload.dailyEnd:
            raise HTTPException(422, "dailyStart and dailyEnd must differ")
        days = sorted(set(payload.days))
        if not days or any(day not in range(7) for day in days):
            raise HTTPException(422, "days must list weekdays 0 (Monday) to 6 (Sunday)")
        blackout.update(dailyStart=payload.dailyStart, dailyEnd=payload.dailyEnd, days=days)
    else:
        raise HTTPException(422, "type must be once or daily")
    return blackout


def register(router: APIRouter) -> None:
    @router.get("/schedules")
    def schedules_overview(request: Request):
        output = []
        with oc.read_pass(), pc.batch():  # schedules, maintenance windows and the package inventory are read once
            for item in pc.visible_deployments(request):
                if not oc.is_python_runtime(item):
                    continue
                value = view(item)
                if value["timers"]:
                    output.append(value)
        return pc.core().plain_json(output)

    @router.get("/schedules/{deployment_id}")
    def schedule_detail(deployment_id: str, request: Request):
        return view(oc.visible_deployment(request, deployment_id))

    @router.post("/schedules/{deployment_id}/{task_id}/pause")
    def pause_schedule(deployment_id: str, task_id: str, payload: ReasonRequest, request: Request):
        item, identity = oc.writable_deployment(request, deployment_id)
        oc.starter(item, task_id)
        reason = oc.require_reason(payload.reason)

        def change(doc):
            doc.setdefault("starters", {})[task_id] = {"paused": True, "by": pc.actor(identity)["name"],
                                                        "at": pc.utcnow().isoformat(), "reason": reason}
        _update(deployment_id, change)
        pc.audit("schedule.pause", deployment_id, f"{task_id}: {reason}", identity=identity, team_id=item.get("teamId"))
        return view(item)

    @router.post("/schedules/{deployment_id}/{task_id}/resume")
    def resume_schedule(deployment_id: str, task_id: str, payload: ReasonRequest, request: Request):
        item, identity = oc.writable_deployment(request, deployment_id)
        oc.starter(item, task_id)
        reason = oc.require_reason(payload.reason)
        _update(deployment_id, lambda doc: doc.setdefault("starters", {}).pop(task_id, None))
        pc.audit("schedule.resume", deployment_id, f"{task_id}: {reason}", identity=identity, team_id=item.get("teamId"))
        return view(item)

    @router.post("/schedules/{deployment_id}/{task_id}/run-now")
    def run_now(deployment_id: str, task_id: str, payload: RunNowRequest, request: Request):
        item, identity = oc.writable_deployment(request, deployment_id)
        starter = oc.starter(item, task_id)
        reason = oc.require_reason(payload.reason)
        if item.get("state") != "RUNNING":
            raise HTTPException(409, "Start the deployment before running a job")
        job_input = oc.require_input_size(payload.input) if payload.input is not None else {
            "manualRun": True, "firedAt": pc.utcnow().isoformat(), "requestedBy": pc.actor(identity)["name"]}
        event = starter["eventActivityId"] if starter["kind"] == "timer" else None
        spec = {"taskId": task_id, "entryActivityId": event, "mode": "event" if event else "task", "inputEncoding": "json"}
        command = runtime_commands.enqueue(item, spec, job_input, identity=identity, reason=reason,
                                           origin={"kind": "run-now", "id": task_id}, timeout=payload.timeoutSeconds,
                                           expires_in=payload.expiresInSeconds)
        pc.audit("schedule.run-now", deployment_id, f"{task_id}: {reason}", identity=identity, team_id=item.get("teamId"))
        return {"command": runtime_commands.public(command), "agentLastSeenSeconds": oc.agent_age(pc.plane_of(item))}

    @router.put("/schedules/{deployment_id}/settings")
    def schedule_settings(deployment_id: str, payload: SettingsRequest, request: Request):
        item, identity = oc.writable_deployment(request, deployment_id)
        _update(deployment_id, lambda doc: doc.update(pauseDuringMaintenance=payload.pauseDuringMaintenance))
        pc.audit("schedule.settings", deployment_id, f"pauseDuringMaintenance={payload.pauseDuringMaintenance}",
                 identity=identity, team_id=item.get("teamId"))
        return view(item)

    @router.post("/schedules/{deployment_id}/blackouts")
    def add_blackout(deployment_id: str, payload: BlackoutRequest, request: Request):
        item, identity = oc.writable_deployment(request, deployment_id)
        blackout = validated_blackout(payload, item)
        blackout.update(createdBy=pc.actor(identity)["name"], createdAt=pc.utcnow().isoformat())

        def change(doc):
            if len(doc.setdefault("blackouts", [])) >= MAX_BLACKOUTS:
                raise HTTPException(409, f"At most {MAX_BLACKOUTS} blackout windows per deployment")
            doc["blackouts"].append(blackout)
        _update(deployment_id, change)
        when = (f"{blackout['startsAt']} - {blackout['endsAt']}" if blackout["type"] == "once"
                else f"daily {blackout['dailyStart']}-{blackout['dailyEnd']} UTC days {blackout['days']}")
        pc.audit("schedule.blackout.create", deployment_id, f"{blackout['name']} {when}", identity=identity, team_id=item.get("teamId"))
        return view(item)

    @router.delete("/schedules/{deployment_id}/blackouts/{blackout_id}")
    def delete_blackout(deployment_id: str, blackout_id: str, request: Request):
        item, identity = oc.writable_deployment(request, deployment_id)
        removed = []

        def change(doc):
            before = doc.get("blackouts", [])
            doc["blackouts"] = [value for value in before if value.get("id") != blackout_id]
            removed.extend(value for value in before if value.get("id") == blackout_id)
        _update(deployment_id, change)
        if not removed:
            raise HTTPException(404, "Blackout window not found")
        pc.audit("schedule.blackout.delete", deployment_id, removed[0].get("name", ""), identity=identity, team_id=item.get("teamId"))
        return view(item)
