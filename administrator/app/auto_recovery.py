"""Automatic recovery of failed applications.

A policy covers one deployment, or (Technology Team) every deployment of an
environment. When a covered deployment stays in one of the policy's health
statuses for ``unhealthySeconds`` it is restarted. Restarts back off (the wait
doubles after every attempt) and stop after ``maxAttempts`` inside
``windowMinutes``; the policy then reports that a person is needed instead of
restarting for ever. While the deployment stays unhealthy every attempt counts,
however long the waits between them are. After giving up nothing is restarted
until ``windowMinutes`` have passed since the last attempt.

It never acts on a deployment someone stopped, during a change freeze or a
maintenance window that covers it, or while another worker operation runs.
Restarts run with the role the person who saved the policy had at that time, and
each is audited.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import timedelta
from typing import Any, Callable, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import maintenance, notifications
from . import ops_common as oc
from . import prod_common as pc

POLICIES_FILE = "recovery-policies.json"
STATE_FILE = "recovery-state.json"
EVENTS_FILE = "recovery-events.json"
MAX_POLICIES = 500
MAX_EVENTS = 1000
MAX_RESTARTS_PER_TICK = 3  # a restart waits for workers; do not hold up rollouts for a whole environment
SETTINGS = {"intervalSeconds": 15.0}
_RAN = {"at": 0.0}
_LOCK = threading.Lock()
LOG = logging.getLogger(__name__)
Status = Literal["UNHEALTHY", "UNRESPONSIVE", "DEGRADED"]


class PolicyRequest(BaseModel):
    name: pc.Name = Field(min_length=1, max_length=120)
    deploymentId: str | None = Field(default=None, max_length=160)
    environment: str | None = Field(default=None, max_length=120)
    statuses: list[Status] = Field(default_factory=lambda: ["UNHEALTHY", "UNRESPONSIVE"], min_length=1, max_length=3)
    unhealthySeconds: int = Field(default=120, ge=30, le=86_400)
    maxAttempts: int = Field(default=3, ge=1, le=20)
    windowMinutes: int = Field(default=60, ge=5, le=1440)
    backoffSeconds: int = Field(default=60, ge=15, le=3600)
    enabled: bool = True


def policies() -> list[dict[str, Any]]:
    return pc.load(POLICIES_FILE, [])


def events() -> list[dict[str, Any]]:
    return pc.load(EVENTS_FILE, [])


def policy_for(item: dict[str, Any], values: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The deployment's own policy (even a disabled one, so it can opt out), else its environment's."""
    own = next((value for value in values if value.get("deploymentId") == item["id"]), None)
    if own is not None:
        return own if own.get("enabled") else None
    return next((value for value in values if value.get("enabled") and not value.get("deploymentId")
                 and value.get("environment") == item.get("environment")), None)


def _blocked(item: dict[str, Any]) -> str | None:
    window = next((value for value in maintenance.active_windows()
                   if maintenance.in_scope(value, deployment_id=item["id"], plane_id=pc.plane_of(item))), None)
    if window is not None:
        return f"maintenance window '{window.get('name')}' is active"
    from . import change_control  # imported here: change_control imports modules that import this one
    freeze = change_control.any_freeze(item)
    if freeze is not None:
        return f"change freeze '{freeze.get('name')}' is active"
    try:
        pc.core().require_no_rollout(item)
    except HTTPException:
        return "another worker operation is in progress"
    return None


def _record(item: dict[str, Any], policy: dict[str, Any], result: str, detail: str) -> dict[str, Any]:
    event = {"id": pc.new_id(), "at": pc.stamp(), "deploymentId": item["id"], "application": item.get("application"),
             "environment": item.get("environment"), "teamId": item.get("teamId", pc.core().TECHNOLOGY_TEAM_ID),
             "policyId": policy["id"], "policyName": policy["name"], "result": result, "detail": pc.text(detail, 500)}
    with oc.lock():
        pc.save(EVENTS_FILE, pc.bounded([*events(), event], MAX_EVENTS))
    pc.audit("recovery." + result.lower(), item["id"], f"{policy['name']}: {event['detail']}", identity=policy.get("owner"),
             team_id=event["teamId"], outcome="success" if result in {"RESTARTED", "RECOVERED"} else "failure")
    failed = result in {"FAILED", "GAVE_UP"}
    # Giving up needs a person, so it goes to every channel that receives alerts, not only to subscribers of recovery events.
    notifications.notify("alert" if result == "GAVE_UP" else "recovery",
                         {"RESTARTED": "Automatic recovery restarted", "RECOVERED": "Recovered after automatic restart",
                          "FAILED": "Automatic restart failed", "GAVE_UP": "Automatic recovery gave up"}[result]
                         + f": {item.get('application') or item['id']}",
                         severity="critical" if result == "GAVE_UP" else "warning" if failed or result == "RESTARTED" else "info",
                         text=event["detail"], fields={"Application": item.get("application"), "Environment": item.get("environment"),
                                                       "Deployment": item["id"], "Policy": policy["name"]})
    return event


def evaluate() -> list[dict[str, Any]]:
    """Check every covered deployment once and restart those that are due."""
    with _LOCK:
        values = policies()
        state = pc.load(STATE_FILE, {})
        previous, output, restarts, now = dict(state), [], 0, pc.utcnow()
        covered = set()
        for item in pc.deployments() if values else []:
            policy = policy_for(item, values)
            # STOPPED, DEPLOYED and STARTING are intentional or temporary.
            if policy is None or item.get("state") not in {"RUNNING", "FAILED"}:
                continue
            covered.add(item["id"])
            entry = dict(state.get(item["id"]) or {})
            health = pc.core().deployment_health(item)
            tried = entry.get("attempts") or []
            attempts = [value for value in tried
                        if (pc.parse_time(value) or now) > now - timedelta(minutes=policy["windowMinutes"])]
            if health["status"] == "HEALTHY":
                if entry.get("restarted"):
                    output.append(_record(item, policy, "RECOVERED", f"Healthy again after {len(attempts) or 1} restart(s)"))
                # Attempts stay counted for the window, so an application that fails again and again still runs out.
                entry = {"attempts": attempts} if attempts else {}
            elif health["status"] in policy["statuses"]:
                since = pc.parse_time(entry.get("since")) or now
                if entry.get("gaveUp") and not attempts:
                    entry.pop("gaveUp")
                elif entry.get("episode"):  # not healthy since its last restart: the waits must not let attempts expire
                    attempts = tried
                entry.update(since=since.isoformat(), status=health["status"], attempts=attempts)
                if (now - since).total_seconds() >= policy["unhealthySeconds"] and restarts < MAX_RESTARTS_PER_TICK:
                    def remember(entry=entry, key=item["id"]) -> None:
                        pc.save(STATE_FILE, {**state, key: dict(entry)})
                    done = _recover(item, policy, entry, health, now, remember)
                    if done:
                        output.append(done)
                        restarts += done["result"] != "GAVE_UP"
            elif health["status"] in {"UNHEALTHY", "UNRESPONSIVE", "DEGRADED"}:
                entry.pop("since", None)  # not a status of this policy: its waiting time starts again
            # PENDING and STALE say nothing yet: keep what is known.
            state[item["id"]] = entry
        state = {key: value for key, value in state.items() if key in covered and value}
        if state != previous:
            pc.save(STATE_FILE, state)
        return output


def _recover(item: dict[str, Any], policy: dict[str, Any], entry: dict[str, Any], health: dict[str, Any], now,
             remember: Callable[[], None]) -> dict[str, Any] | None:
    attempts = entry["attempts"]
    if entry.get("gaveUp"):
        return None
    if len(attempts) >= policy["maxAttempts"]:
        entry["gaveUp"] = True
        return _record(item, policy, "GAVE_UP", f"Still {health['status']} after {len(attempts)} restart(s): "
                                                f"{health.get('message') or 'no detail'}. Someone must look at it.")
    if attempts:
        last = pc.parse_time(attempts[-1]) or now
        if (now - last).total_seconds() < policy["backoffSeconds"] * 2 ** (len(attempts) - 1):
            return None
    reason = _blocked(item)
    if reason:
        entry["waiting"] = reason
        return None
    entry.pop("waiting", None)
    if (pc.deployment(item["id"]) or {}).get("state") not in {"RUNNING", "FAILED"}:
        return None  # stopped since this check began; restart would start it again
    attempts.append(now.isoformat())
    entry["episode"] = True
    remember()  # an attempt counts even when the Control Plane ends during it
    label = f"attempt {len(attempts)} of {policy['maxAttempts']}, was {health['status']}: {health.get('message') or 'no detail'}"
    try:
        pc.core().lifecycle(item["id"], "restart", pc.service_request(policy.get("owner") or {}))
    except HTTPException as error:
        return _record(item, policy, "FAILED", f"{error.detail} ({label})")
    except Exception as error:
        LOG.exception("Automatic recovery failed")
        return _record(item, policy, "FAILED", f"{type(error).__name__} ({label})")
    entry.update(restarted=True, since=pc.utcnow().isoformat())
    return _record(item, policy, "RESTARTED", label[0].upper() + label[1:])


def maybe_evaluate() -> None:
    if time.monotonic() - _RAN["at"] < SETTINGS["intervalSeconds"] and _RAN["at"]:
        return
    _RAN["at"] = time.monotonic()
    evaluate()


def visible(request: Request, value: dict[str, Any]) -> bool:
    teams = pc.caller_teams(request)
    return teams is None or value.get("teamId") in teams


def register(router: APIRouter) -> None:
    def validated(payload: PolicyRequest, request: Request, policy_id: str | None = None) -> dict[str, Any]:
        identity = pc.caller(request)
        if bool(payload.deploymentId) == bool(payload.environment):
            raise HTTPException(422, "Choose either one deployment or one environment")
        if payload.deploymentId:
            item, identity = oc.writable_deployment(request, payload.deploymentId)
            team_id = item.get("teamId", pc.core().TECHNOLOGY_TEAM_ID)
        else:
            pc.require_technology(request)
            team_id = pc.core().TECHNOLOGY_TEAM_ID
        if any(value["id"] != policy_id and value.get("deploymentId") == payload.deploymentId
               and value.get("environment") == payload.environment for value in policies()):
            raise HTTPException(409, "A recovery policy for this scope already exists; edit it instead")
        return {**payload.model_dump(), "statuses": sorted(set(payload.statuses)), "teamId": team_id,
                "owner": {**pc.actor(identity), "controlPlaneAccess": bool(identity.get("controlPlaneAccess")), "teamKind": identity.get("teamKind")}}

    def writable(policy_id: str, request: Request) -> dict[str, Any]:
        policy = next((value for value in policies() if value["id"] == policy_id and visible(request, value)), None)
        if policy is None:
            raise HTTPException(404, "Recovery policy not found")
        if policy.get("deploymentId") and pc.deployment(policy["deploymentId"]):
            pc.core().require_application_write(request, pc.deployment(policy["deploymentId"]))
        elif not policy.get("deploymentId"):
            pc.require_technology(request)
        elif not oc.can_manage(pc.caller(request)):
            raise HTTPException(403, "Application Viewer access is read-only")
        return policy

    @router.get("/recovery")
    def recovery(request: Request):
        state, values, output = pc.load(STATE_FILE, {}), policies(), []
        for item in pc.visible_deployments(request):
            policy, entry = policy_for(item, values), state.get(item["id"]) or {}
            if policy is None or not entry.get("since"):
                continue
            output.append({"deploymentId": item["id"], "application": item.get("application"), "environment": item.get("environment"),
                           "status": entry.get("status"), "since": entry["since"], "attempts": len(entry.get("attempts") or []),
                           "maxAttempts": policy["maxAttempts"], "gaveUp": bool(entry.get("gaveUp")), "waiting": entry.get("waiting")})
        return {"policies": [{key: val for key, val in value.items() if key != "owner"} | {"owner": (value.get("owner") or {}).get("name")}
                             for value in values if visible(request, value)],
                "recovering": output, "events": [value for value in reversed(events()) if visible(request, value)][:200]}

    @router.post("/recovery/policies")
    def create(payload: PolicyRequest, request: Request):
        with oc.lock():
            values = policies()
            if len(values) >= MAX_POLICIES:
                raise HTTPException(409, f"At most {MAX_POLICIES} recovery policies")
            policy = {"id": pc.new_id(), **validated(payload, request), "createdAt": pc.stamp()}
            pc.save(POLICIES_FILE, [*values, policy])
        pc.audit("recovery-policy.create", policy["id"], policy["name"], identity=pc.caller(request), team_id=policy["teamId"])
        return {"id": policy["id"], "name": policy["name"]}

    @router.put("/recovery/policies/{policy_id}")
    def update(policy_id: str, payload: PolicyRequest, request: Request):
        with oc.lock():
            existing = writable(policy_id, request)
            policy = {**existing, **validated(payload, request, policy_id), "updatedAt": pc.stamp()}
            pc.save(POLICIES_FILE, [policy if value["id"] == policy_id else value for value in policies()])
        pc.audit("recovery-policy.update", policy_id, policy["name"], identity=pc.caller(request), team_id=policy["teamId"])
        return {"id": policy_id, "name": policy["name"]}

    @router.delete("/recovery/policies/{policy_id}")
    def delete(policy_id: str, request: Request):
        with oc.lock():
            policy = writable(policy_id, request)
            pc.save(POLICIES_FILE, [value for value in policies() if value["id"] != policy_id])
        pc.audit("recovery-policy.delete", policy_id, policy["name"], identity=pc.caller(request), team_id=policy["teamId"])
        return {"deleted": True, "id": policy_id}
