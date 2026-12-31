"""Change governance for the Control Plane: policy, freeze calendar and enforcement.

``install(app, core)`` is the only hook into ``main``. It registers
``/api/change-control/*``:

* **Change policy** (Technology Team): protected environments, the number of
  independent approvals a change to them needs (four-eyes), whether a change
  ticket is required, and optional *enforcement*: direct deployment changes to
  protected environments are refused with HTTP 428 so they go through an
  approved change request. A Technology Team operator can still act in an
  emergency with ``X-MINA-Change-Override: <reason>`` (audited).
* **Freeze calendar**: recurring weekly freezes (for example Friday 16:00 to
  Monday 08:00 UTC, with ``endDay`` 0) and dated freezes (for example the year-end period, up to
  a year), scoped to environments and/or machines. Deployment changes in scope
  are refused with HTTP 423, the same contract as maintenance-window freezes:
  a Technology Team operator can override with ``X-MINA-Freeze-Override:
  <reason>`` (audited). Stop and kill stay allowed as mitigations.
* change requests (:mod:`change_requests`) and release insight
  (:mod:`release_insight`) register their routes on the same router.

State lives under ``<data dir>/production/change-*.json`` and is written with
the Control Plane's atomic ``write_json`` under ``STATE_LOCK``.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import maintenance, promotions, rollouts
from . import prod_common as pc

LOG = logging.getLogger(__name__)
POLICY_FILE = "change-policy.json"
CALENDAR_FILE = "change-freeze-calendar.json"
SETTINGS = {"loops": True, "intervalSeconds": 20}
MAX_RULES = 200
HHMM = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
DEFAULT_POLICY: dict[str, Any] = {
    "protectedEnvironments": ["production", "prod"],
    "requiredApprovals": 2,
    "unprotectedApprovals": 0,
    "allowSelfApproval": False,
    "requireTicket": True,
    "ticketPattern": "",
    "enforceDirectChanges": False,
    "maxScheduleDays": 90,
}


# ------------------------------------------------------------------- policy

class PolicyRequest(BaseModel):
    protectedEnvironments: list[str] = Field(default_factory=list, max_length=50)
    requiredApprovals: int = Field(default=2, ge=0, le=10)
    unprotectedApprovals: int = Field(default=0, ge=0, le=10)
    allowSelfApproval: bool = False
    requireTicket: bool = True
    ticketPattern: str = Field(default="", max_length=200)
    enforceDirectChanges: bool = False
    maxScheduleDays: int = Field(default=90, ge=1, le=366)


def policy() -> dict[str, Any]:
    stored = pc.load(POLICY_FILE, {})
    return {**DEFAULT_POLICY, **{key: value for key, value in stored.items() if key in DEFAULT_POLICY}}


def protected(environment: str | None) -> bool:
    names = {str(value).strip().casefold() for value in policy().get("protectedEnvironments") or []}
    return bool(environment) and str(environment).strip().casefold() in names


def ticket_problem(ticket: str, *, required: bool) -> str | None:
    current = policy()
    ticket = (ticket or "").strip()
    if required and current.get("requireTicket") and not ticket:
        return "A change ticket is required for changes to protected environments"
    pattern = current.get("ticketPattern") or ""
    if ticket and pattern:
        try:
            if not re.fullmatch(pattern, ticket):
                return f"The change ticket must match {pattern}"
        except re.error:
            return None
    return None


# ----------------------------------------------------------- freeze calendar

class FreezeRuleRequest(BaseModel):
    name: pc.Name = Field(min_length=1, max_length=120)
    kind: Literal["weekly", "dates"] = "weekly"
    days: list[int] = Field(default_factory=list, max_length=7)
    start: str = Field(default="00:00", pattern=HHMM)
    end: str = Field(default="00:00", pattern=HHMM)
    endDay: int | None = Field(default=None, ge=0, le=6)
    startsAt: str | None = None
    endsAt: str | None = None
    environments: list[str] = Field(default_factory=list, max_length=50)
    dataPlaneIds: list[str] = Field(default_factory=list, max_length=200)
    reason: str = Field(default="", max_length=1000)
    enabled: bool = True


def rules() -> list[dict[str, Any]]:
    # Only well-formed rules: a damaged entry must not freeze every environment.
    return [rule for rule in pc.load(CALENDAR_FILE, [])
            if isinstance(rule, dict) and rule.get("id") and rule.get("kind") in ("weekly", "dates")]


def _minutes(value: str) -> int:
    hours, minutes = value.split(":")
    return int(hours) * 60 + int(minutes)


def weekly_intervals(rule: dict[str, Any], start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    """Occurrences of a weekly rule overlapping [start, end) (UTC)."""
    output = []
    begin, finish = _minutes(rule.get("start") or "00:00"), _minutes(rule.get("end") or "00:00")
    length = finish - begin if finish > begin else finish + 1440 - begin
    days = set(rule.get("days") or range(7))
    until = rule.get("endDay")
    day = (start - timedelta(days=1 if until is None else 7)).replace(hour=0, minute=0, second=0, microsecond=0)
    while day < end:
        if day.weekday() in days:
            opens = day + timedelta(minutes=begin)
            closes = opens + timedelta(minutes=length)
            if until is not None:  # one freeze over several days, such as Friday 16:00 to Monday 08:00
                closes = day + timedelta(days=(until - day.weekday()) % 7, minutes=finish)
                if closes <= opens:
                    closes += timedelta(days=7)
            if closes > start and opens < end:
                output.append((opens, closes))
        day += timedelta(days=1)
    return output


def rule_intervals(rule: dict[str, Any], start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    if not rule.get("enabled", True):
        return []
    if rule.get("kind") == "dates":
        opens, closes = pc.parse_time(rule.get("startsAt")), pc.parse_time(rule.get("endsAt"))
        return [(opens, closes)] if opens and closes and closes > start and opens < end else []
    return weekly_intervals(rule, start, end)


def rule_scope_matches(rule: dict[str, Any], *, environment: str | None, plane_id: str | None) -> bool:
    environments = {str(value).casefold() for value in rule.get("environments") or []}
    planes = set(rule.get("dataPlaneIds") or [])
    if environments and (not environment or str(environment).casefold() not in environments):
        return False
    if planes and (not plane_id or plane_id not in planes):
        return False
    return True


def freeze_rule(*, environment: str | None, plane_id: str | None, moment: datetime | None = None) -> dict[str, Any] | None:
    """The calendar rule freezing a change to ``environment`` on ``plane_id`` at ``moment``."""
    moment = moment or pc.utcnow()
    for rule in rules():
        if not rule_scope_matches(rule, environment=environment, plane_id=plane_id):
            continue
        for opens, closes in rule_intervals(rule, moment, moment + timedelta(seconds=1)):
            if opens <= moment < closes:
                return {**rule, "activeFrom": opens.isoformat(), "activeUntil": closes.isoformat()}
    return None


def any_freeze(item: dict[str, Any], moment: datetime | None = None) -> dict[str, Any] | None:
    """Calendar or maintenance-window freeze covering a deployment (``moment`` applies to the calendar)."""
    plane = pc.plane_of(item)
    rule = freeze_rule(environment=item.get("environment"), plane_id=plane, moment=moment)
    if rule:
        return {"source": "calendar", "id": rule["id"], "name": rule.get("name"), "until": rule.get("activeUntil")}
    if moment is None or abs((moment - pc.utcnow()).total_seconds()) < 60:
        window = maintenance.freezing(deployment_id=item.get("id"), plane_id=plane)
        if window:
            return {"source": "maintenance", "id": window.get("id"), "name": window.get("name"), "until": window.get("endsAt")}
    return None


def upcoming(days: int = 14, *, environment: str | None = None, plane_id: str | None = None) -> list[dict[str, Any]]:
    start = pc.utcnow()
    end = start + timedelta(days=max(1, min(days, 90)))
    output = []
    for rule in rules():
        if (environment or plane_id) and not rule_scope_matches(rule, environment=environment, plane_id=plane_id):
            continue
        for opens, closes in rule_intervals(rule, start, end):
            output.append({"ruleId": rule["id"], "name": rule.get("name"), "startsAt": opens.isoformat(), "endsAt": closes.isoformat(),
                           "active": opens <= start < closes, "environments": rule.get("environments") or [],
                           "dataPlaneIds": rule.get("dataPlaneIds") or [], "reason": rule.get("reason") or ""})
    return sorted(output, key=lambda value: value["startsAt"])[:500]


def checked_rule(payload: FreezeRuleRequest) -> dict[str, Any]:
    value = payload.model_dump()
    value["environments"] = sorted({pc.text(item, 120) for item in payload.environments if pc.text(item, 120)})
    value["dataPlaneIds"] = sorted(set(payload.dataPlaneIds))
    known = {plane["id"] for plane in pc.core().data_plane_inventory()}
    unknown = [plane for plane in value["dataPlaneIds"] if plane not in known]
    if unknown:
        raise HTTPException(404, f"Unknown data planes: {', '.join(unknown[:5])}")
    if payload.kind == "weekly":
        if any(day < 0 or day > 6 for day in payload.days):
            raise HTTPException(422, "days are 0 (Monday) to 6 (Sunday)")
        value["days"] = sorted(set(payload.days))
        if not value["days"]:
            raise HTTPException(422, "Choose at least one day")
        if payload.start == payload.end and payload.endDay is None and payload.start != "00:00":
            raise HTTPException(422, "start and end must differ, except 00:00 to 00:00 for the whole day; "
                                     "set endDay for a freeze over several days")
        if payload.endDay in value["days"] and payload.start == payload.end:
            raise HTTPException(422, "endDay must differ from the start day when start and end are the same time")
        value["startsAt"] = value["endsAt"] = None
    else:
        starts, ends = pc.require_date(payload.startsAt, "startsAt"), pc.require_date(payload.endsAt, "endsAt")
        if ends <= starts:
            raise HTTPException(422, "endsAt must be after startsAt")
        if ends - starts > timedelta(days=366):
            raise HTTPException(422, "A dated freeze can last at most 366 days")
        value.update(startsAt=starts.isoformat(), endsAt=ends.isoformat(), days=[], start="00:00", end="00:00", endDay=None)
    return value


def describe_rule(rule: dict[str, Any]) -> str:
    if rule.get("kind") == "dates":
        return f"{rule.get('startsAt')} - {rule.get('endsAt')}"
    days = ",".join(DAY_NAMES[day] for day in rule.get("days") or [])
    until = f"{DAY_NAMES[rule['endDay']]} " if rule.get("endDay") is not None else ""
    return f"weekly {days} {rule.get('start')}-{until}{rule.get('end')} UTC"


# -------------------------------------------------------------- enforcement

def _plane_env(deployment_id: str) -> tuple[str | None, str | None, dict[str, Any] | None]:
    item = pc.deployment(deployment_id)
    return (item.get("environment"), pc.plane_of(item), item) if item else (None, None, None)


def _plane_id(body: dict[str, Any]) -> str | None:
    """The machine a request names: ``dataPlaneId``, or ``machine`` with the id or the name of a machine."""
    wanted = next((value for value in (body.get("dataPlaneId"), body.get("machine")) if isinstance(value, str) and value), None)
    if not wanted:
        return None
    planes = pc.core().data_plane_inventory()
    if any(plane.get("id") == wanted for plane in planes):
        return wanted
    named = [plane.get("id") for plane in planes if str(plane.get("name") or "").casefold() == wanted.casefold()]
    return named[0] if len(named) == 1 else wanted


def request_scopes(method: str, path: str, body: Any) -> list[dict[str, Any]] | None:
    """The deployments/environments a mutating request touches, or None when it is not a guarded change."""
    # A bulk stop is a mitigation, like a single stop; a direct revert stays governed here.
    target = maintenance.freeze_target(method, path, body, exempt=maintenance.POLICY_EXEMPT_ACTIONS)
    if target is None:
        return None
    body = body if isinstance(body, dict) else {}
    if target.get("deploymentId"):
        environment, plane, item = _plane_env(target["deploymentId"])
        if not item:
            return []
        scopes = [{"deploymentId": target["deploymentId"], "environment": environment, "dataPlaneId": plane}]
        # Moving a deployment to another environment changes that environment too.
        moved = pc.text(body.get("environment"), 120) if isinstance(body.get("environment"), str) else ""
        if moved and moved != environment:
            scopes.append({"deploymentId": target["deploymentId"], "environment": moved, "dataPlaneId": plane})
        # Moving it to another machine changes that machine too.
        if re.fullmatch(r"/api/deployments/[^/]+/move/?", path):
            destination = _plane_id(body)
            if destination and destination != plane:
                scopes.append({"deploymentId": target["deploymentId"], "environment": environment, "dataPlaneId": destination})
        return scopes
    if re.fullmatch(r"/api/governance/secrets/rotate/?", path):
        ids = maintenance.listed_ids(body)
        return [{"deploymentId": deployment_id, "environment": environment, "dataPlaneId": plane}
                for deployment_id in ids for environment, plane, item in [_plane_env(deployment_id)] if item]
    if re.fullmatch(r"/api/deployments/?", path):
        # A new deployment is created stopped (DEPLOYED); starting it is the governed change.
        return [{"deploymentId": None, "environment": pc.text(body.get("environment"), 120) or None,
                 "dataPlaneId": _plane_id(body), "approved": True}]
    ids: list[str] = []
    if path.rstrip("/") in {"/api/deployments/bulk", "/api/production/rollouts"}:
        ids = maintenance.listed_ids(body)
    match = re.fullmatch(r"/api/packages/[^/]+/[^/]+/environments/([^/]+)", path)
    if match:
        # Saving a profile without redeploy changes no running worker (it marks deployments pending).
        return [{"deploymentId": None, "environment": match[1], "dataPlaneId": None, "approved": not body.get("redeploy")}]
    match = re.fullmatch(r"/api/production/rollouts/([^/]+)/promote", path)
    if match:
        ids = list((rollouts.find(match[1]) or {}).get("deployments", {}))
    match = re.fullmatch(r"/api/production/promotions/([^/]+)/execute", path)
    if match:
        promotion = next((value for value in promotions.promotions() if value.get("id") == match[1]), None)
        if promotion:
            return [{"deploymentId": None, "environment": promotion.get("targetEnvironment"), "dataPlaneId": None, "approved": True}]
        return []
    output = []
    for deployment_id in ids:
        environment, plane, item = _plane_env(deployment_id)
        if item:
            output.append({"deploymentId": deployment_id, "environment": environment, "dataPlaneId": plane,
                           "approved": "/promote" in path})
    return output


def calendar_block(scopes: list[dict[str, Any]]) -> dict[str, Any] | None:
    for scope in scopes:
        rule = freeze_rule(environment=scope.get("environment"), plane_id=scope.get("dataPlaneId"))
        if rule:
            return rule
    return None


def protected_scope(scopes: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not policy().get("enforceDirectChanges"):
        return None
    for scope in scopes:
        # Approved promotions and their rollouts already passed an approval workflow.
        if scope.get("approved"):
            continue
        if protected(scope.get("environment")):
            return scope
    return None


UninspectableBody = pc.UninspectableBody


async def _body(request: Request) -> Any:
    return await pc.read_json_body(request)


def guard_environment_change(request: Request, environment: str | None, plane_id: str | None, action: str) -> None:
    """Apply freeze and protected-environment rules to the environment a change moves a deployment into.

    The middleware decides scope from the deployment's current environment;
    moving a deployment (configuration, revert, restore) is a change to the
    target environment too."""
    scopes = [{"deploymentId": None, "environment": environment, "dataPlaneId": plane_id}]
    rule = calendar_block(scopes)
    guard = protected_scope(scopes)
    if rule is None and guard is None:
        return
    identity = pc.core().agent_identity(request) or pc.core().resolve_identity(request)
    technology = bool(identity) and pc.is_technology(identity)
    if rule is not None:
        override = (request.headers.get("x-mina-freeze-override") or "").strip()
        if not (override and technology):
            raise HTTPException(423, f"Change freeze '{rule.get('name')}' ({describe_rule(rule)}) applies to "
                                     f"{environment}; {action} is blocked until {rule.get('activeUntil')}.")
        pc.audit("change-freeze.override", request.url.path, f"{rule.get('name')}: {override[:500]}", identity=identity)
    if guard is not None:
        override = (request.headers.get("x-mina-change-override") or "").strip()
        if not (override and technology):
            raise HTTPException(428, f"Environment {environment} is protected: {action} into it needs a change request "
                                     "with the required approvals (Change control).")
        pc.audit("change-policy.override", request.url.path, f"{environment}: {override[:500]}", identity=identity)


async def change_middleware(request: Request, call_next):
    path = request.url.path
    if request.method not in maintenance.MUTATING or maintenance.freeze_target(
            request.method, path, exempt=maintenance.POLICY_EXEMPT_ACTIONS) is None:
        return await call_next(request)
    try:
        body = await _body(request)
    except UninspectableBody as error:
        return JSONResponse(status_code=error.status, content={"detail": error.detail})
    scopes = await asyncio.to_thread(request_scopes, request.method, path, body)
    if not scopes:
        return await call_next(request)
    rule = await asyncio.to_thread(calendar_block, scopes)
    guard = await asyncio.to_thread(protected_scope, scopes)
    if rule is None and guard is None:
        return await call_next(request)
    identity = await asyncio.to_thread(lambda: pc.core().agent_identity(request) or pc.core().resolve_identity(request))
    if not identity:
        return await call_next(request)  # the authentication middleware answers 401
    technology = pc.is_technology(identity)
    if rule is not None:
        override = (request.headers.get("x-mina-freeze-override") or "").strip()
        if not (override and technology):
            return JSONResponse(status_code=423, content={
                "detail": f"Change freeze '{rule.get('name')}' ({describe_rule(rule)}) is active until {rule.get('activeUntil')}. "
                          "Technology Team operators can override with the X-MINA-Freeze-Override header.",
                "freezeRuleId": rule.get("id")})
        await asyncio.to_thread(pc.audit, "change-freeze.override", path, f"{rule.get('name')}: {override[:500]}", identity=identity)
    if guard is not None:
        override = (request.headers.get("x-mina-change-override") or "").strip()
        if not (override and technology):
            return JSONResponse(status_code=428, content={
                "detail": f"Environment {guard.get('environment')} is protected: create a change request with the required "
                          "approvals (Change control) instead of changing it directly. Technology Team operators can act "
                          "in an emergency with the X-MINA-Change-Override header.",
                "environment": guard.get("environment")})
        await asyncio.to_thread(pc.audit, "change-policy.override", path,
                                f"{guard.get('environment')}: {override[:500]}", identity=identity)
    # A rollout started with this override does not wait for the freeze that was overridden.
    token = pc.FREEZE_OVERRIDDEN.set(rule is not None)
    try:
        return await call_next(request)
    finally:
        pc.FREEZE_OVERRIDDEN.reset(token)


# ------------------------------------------------------------------- routes

def register(router: APIRouter) -> None:
    @router.get("/policy")
    def get_policy(request: Request):
        pc.caller(request)
        return policy()

    @router.put("/policy")
    def put_policy(payload: PolicyRequest, request: Request):
        identity = pc.require_technology(request)
        value = payload.model_dump()
        value["protectedEnvironments"] = sorted({pc.text(item, 120) for item in payload.protectedEnvironments if pc.text(item, 120)})
        if value["ticketPattern"]:
            try:
                re.compile(value["ticketPattern"])
            except re.error as error:
                raise HTTPException(422, f"ticketPattern is not a valid regular expression: {error}") from error
        with pc.core().STATE_LOCK:
            pc.save(POLICY_FILE, value)
        pc.audit("change-policy.update", "change-policy",
                 f"protected={','.join(value['protectedEnvironments']) or '-'} approvals={value['requiredApprovals']} "
                 f"ticket={value['requireTicket']} enforce={value['enforceDirectChanges']}", identity=identity)
        return policy()

    @router.get("/freeze-calendar")
    def list_rules(request: Request):
        identity = pc.caller(request)
        technology = pc.is_technology(identity)
        now = pc.utcnow()
        output = []
        for rule in rules():
            current = next(((opens, closes) for opens, closes in rule_intervals(rule, now, now + timedelta(seconds=1))
                            if opens <= now < closes), None)
            value = {**rule, "activeNow": bool(current), "activeUntil": current[1].isoformat() if current else None,
                     "summary": describe_rule(rule)}
            if not technology:
                value["dataPlaneIds"] = []  # machine ids are Technology-only inventory
            output.append(value)
        return output

    @router.get("/freeze-calendar/upcoming")
    def upcoming_freezes(request: Request, days: int = 14, environment: str | None = None):
        identity = pc.caller(request)
        values = upcoming(days, environment=environment)
        if not pc.is_technology(identity):
            values = [{**value, "dataPlaneIds": []} for value in values]
        return values

    @router.get("/freeze-calendar/check")
    def check_freeze(request: Request, deploymentId: str, at: str | None = None):
        identity = pc.caller(request)
        item = pc.deployment(deploymentId)
        if item is None or not pc.reads_team(identity, item.get("teamId")):
            raise HTTPException(404, "Deployment not found")
        moment = pc.require_date(at, "at") if at else None
        return {"deploymentId": deploymentId, "at": (moment or pc.utcnow()).isoformat(), "freeze": any_freeze(item, moment)}

    @router.post("/freeze-calendar")
    def create_rule(payload: FreezeRuleRequest, request: Request):
        identity = pc.require_technology(request)
        value = {"id": pc.new_id(), **checked_rule(payload), "createdBy": pc.text(identity.get("name"), 200), "createdAt": pc.stamp()}
        with pc.core().STATE_LOCK:
            values = rules()
            if len(values) >= MAX_RULES:
                raise HTTPException(409, f"At most {MAX_RULES} freeze rules; delete old ones first")
            values.append(value)
            pc.save(CALENDAR_FILE, values)
        pc.audit("change-freeze.create", value["id"], f"{value['name']}: {describe_rule(value)}", identity=identity)
        return value

    @router.put("/freeze-calendar/{rule_id}")
    def update_rule(rule_id: str, payload: FreezeRuleRequest, request: Request):
        identity = pc.require_technology(request)
        checked = checked_rule(payload)
        with pc.core().STATE_LOCK:
            values = rules()
            rule = next((value for value in values if value.get("id") == rule_id), None)
            if rule is None:
                raise HTTPException(404, "Freeze rule not found")
            rule.update(checked, updatedBy=pc.text(identity.get("name"), 200), updatedAt=pc.stamp())
            pc.save(CALENDAR_FILE, values)
        pc.audit("change-freeze.update", rule_id, f"{rule['name']}: {describe_rule(rule)} enabled={rule['enabled']}", identity=identity)
        return rule

    @router.delete("/freeze-calendar/{rule_id}")
    def delete_rule(rule_id: str, request: Request):
        identity = pc.require_technology(request)
        with pc.core().STATE_LOCK:
            values = rules()
            rule = next((value for value in values if value.get("id") == rule_id), None)
            if rule is None:
                raise HTTPException(404, "Freeze rule not found")
            pc.save(CALENDAR_FILE, [value for value in values if value.get("id") != rule_id])
        pc.audit("change-freeze.delete", rule_id, rule.get("name", ""), identity=identity)
        return {"deleted": rule_id}


def install(app: FastAPI, core: Any) -> None:
    from . import approvals_inbox, change_requests, release_insight  # noqa: PLC0415 - they import this module

    pc.bind(core)
    SETTINGS["loops"] = core.env_value("MINA_ADMIN_PRODUCTION_LOOPS", "1").strip() != "0"
    SETTINGS["intervalSeconds"] = pc.env_int("MINA_ADMIN_CHANGE_CONTROL_INTERVAL_SECONDS", 20, minimum=2)
    router = APIRouter(prefix="/api/change-control", tags=["change-control"])

    @router.get("/overview")
    def overview(request: Request):
        identity = pc.caller(request)
        visible = [value for value in change_requests.requests() if change_requests.visible(identity, value)]
        counts: dict[str, int] = {}
        for value in visible:
            counts[value.get("status", "")] = counts.get(value.get("status", ""), 0) + 1
        scheduled = sorted((value for value in visible if value.get("status") == "APPROVED" and value.get("scheduledFor")),
                           key=lambda value: value.get("scheduledFor") or "")[:10]
        freezes = upcoming(14)
        if not pc.is_technology(identity):
            freezes = [{**value, "dataPlaneIds": []} for value in freezes]
        return {"time": pc.stamp(), "policy": policy(), "counts": counts,
                "activeFreezes": [value for value in freezes if value["active"]],
                "upcomingFreezes": freezes[:20],
                "maintenanceFreezeActive": any(window.get("freezeChanges") for window in maintenance.active_windows()),
                "scheduled": [change_requests.summary(value) for value in scheduled],
                "awaitingApproval": [change_requests.summary(value) for value in visible if value.get("status") == "PENDING_APPROVAL"][:20]}

    @router.post("/tick")
    def tick_now(request: Request):
        pc.require_technology(request)
        return {"executed": change_requests.tick()}

    register(router)
    change_requests.register(router)
    release_insight.register(router)
    approvals_inbox.register(router)
    app.include_router(router)
    app.middleware("http")(change_middleware)

    async def loop() -> None:
        while True:
            await asyncio.sleep(SETTINGS["intervalSeconds"])
            try:
                await asyncio.to_thread(change_requests.tick)
            except Exception:
                LOG.exception("Change-control scheduler failed")

    async def start() -> None:
        if SETTINGS["loops"]:
            app.state.change_control_task = asyncio.create_task(loop())

    async def stop() -> None:
        task = getattr(app.state, "change_control_task", None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            app.state.change_control_task = None

    app.router.on_startup.append(start)
    app.router.on_shutdown.append(stop)
