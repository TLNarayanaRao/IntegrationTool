"""Maintenance windows: alert silences and change freezes.

A window has a time range and a scope (everything, or listed machines and
deployments). ``suppressAlerts`` silences alert notifications for targets in
scope (incidents are still recorded). ``freezeChanges`` makes the Control Plane
refuse deployment changes in scope with HTTP 423 unless a Technology Team
operator sends ``X-MINA-Freeze-Override: <reason>`` (audited).
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import prod_common as pc

WINDOWS_FILE = "maintenance-windows.json"
RETAIN_EXPIRED_DAYS = 30
MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
# Mitigations stay allowed during a freeze: stopping, killing and rolling back
# (POST /api/deployments/{id}/revert restores an earlier revision).
FREEZE_EXEMPT_ACTIONS = {"stop", "kill", "revert", "activity-metrics"}
# Change control (calendar freezes, protected environments) keeps governing a
# direct revert: it can move a deployment into a protected environment.
POLICY_EXEMPT_ACTIONS = FREEZE_EXEMPT_ACTIONS - {"revert"}
# Bulk actions (POST /api/deployments/bulk) name the action in the body.
BULK_EXEMPT_ACTIONS = {"stop"}
BULK_PATH = re.compile(r"/api/deployments/bulk/?")


def bulk_exempt(body: Any) -> bool:
    action = body.get("action") if isinstance(body, dict) else None
    return isinstance(action, str) and action in BULK_EXEMPT_ACTIONS


class WindowUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    startsAt: str
    endsAt: str
    suppressAlerts: bool = True
    freezeChanges: bool = False
    comment: str = Field(default="", max_length=1000)


class WindowRequest(WindowUpdate):
    dataPlaneIds: list[str] = Field(default_factory=list, max_length=200)
    deploymentIds: list[str] = Field(default_factory=list, max_length=500)


def windows() -> list[dict[str, Any]]:
    return pc.load(WINDOWS_FILE, [])


def active_windows(moment=None) -> list[dict[str, Any]]:
    moment = moment or pc.utcnow()
    output = []
    for window in windows():
        starts, ends = pc.parse_time(window.get("startsAt")), pc.parse_time(window.get("endsAt"))
        if starts and ends and starts <= moment < ends and not window.get("cancelledAt"):
            output.append(window)
    return output


def in_scope(window: dict[str, Any], *, deployment_id: str | None = None, plane_id: str | None = None) -> bool:
    planes, deployments = window.get("dataPlaneIds") or [], window.get("deploymentIds") or []
    if not planes and not deployments:
        return True
    return bool((deployment_id and deployment_id in deployments) or (plane_id and plane_id in planes))


def suppressing(*, deployment_id: str | None = None, plane_id: str | None = None) -> dict[str, Any] | None:
    return next((window for window in active_windows() if window.get("suppressAlerts")
                 and in_scope(window, deployment_id=deployment_id, plane_id=plane_id)), None)


def freezing(*, deployment_id: str | None = None, plane_id: str | None = None, global_only: bool = False) -> dict[str, Any] | None:
    for window in active_windows():
        if not window.get("freezeChanges"):
            continue
        scoped = bool(window.get("dataPlaneIds") or window.get("deploymentIds"))
        if global_only and scoped:
            continue
        if in_scope(window, deployment_id=deployment_id, plane_id=plane_id):
            return window
    return None


ROTATE_PATH = re.compile(r"/api/governance/secrets/rotate/?")


def listed_ids(body: Any) -> list[str]:
    """The different deployment ids a request names. It is not validated yet: the route answers 422 for a wrong list."""
    values = body.get("deploymentIds") if isinstance(body, dict) else None
    return list(dict.fromkeys(value for value in values if isinstance(value, str))) if isinstance(values, list) else []


def freeze_target(method: str, path: str, body: Any = None, *,
                  exempt: set[str] | frozenset[str] = frozenset(FREEZE_EXEMPT_ACTIONS)) -> dict[str, Any] | None:
    """Return the scope a mutating request touches, or None when it is not guarded.

    ``{"deploymentId": id}`` is checked against scoped and global freezes;
    ``{"global": True}`` (new deployments, bulk actions, profile redeploys,
    rollout and promotion starts) only against freezes without a scope. Staged
    rollouts also re-check each deployment's scope before every wave.

    A bulk request is guarded unless ``body`` shows an exempt action (a bulk
    stop, like a single stop); callers that have not read the body get
    ``{"global": True, "bulk": True}`` and decide after reading it. A bulk action
    and a secret rotation change each listed deployment directly, so with a body
    their ``deploymentIds`` are checked against scoped freezes too."""
    if method not in MUTATING:
        return None
    if re.fullmatch(r"/api/deployments/?", path):
        return {"global": True}
    match = re.fullmatch(r"/api/deployments/([^/]+)(?:/(.*))?", path)
    if match:
        first, rest = match[1], (match[2] or "").strip("/")
        if first == "preflight":
            return None
        if first == "bulk" and not rest:
            if bulk_exempt(body):
                return None
            ids = listed_ids(body)
            return {"global": True, "bulk": True, **({"deploymentIds": ids} if ids else {})}
        if first == "bulk":
            return {"global": True}
        action = rest.split("/")[-1] if rest else ""
        if action in exempt:
            return None
        return {"deploymentId": first}
    if re.fullmatch(r"/api/packages/[^/]+/[^/]+/environments/[^/]+", path):
        return {"global": True}
    if re.fullmatch(r"/api/production/rollouts/?", path) or re.fullmatch(r"/api/production/rollouts/[^/]+/promote", path):
        return {"global": True}
    if re.fullmatch(r"/api/production/promotions/[^/]+/execute", path):
        return {"global": True}
    match = re.fullmatch(r"/api/production/drift/([^/]+)/reconcile", path)
    if match:
        return {"deploymentId": match[1]}
    # Secret rotation and rollback change (and may restart) running deployments,
    # like PUT /api/deployments/{id}/secrets; restarting leftover workers starts them.
    if ROTATE_PATH.fullmatch(path):
        ids = listed_ids(body)
        return {"global": True, "deploymentIds": ids} if ids else {"global": True}
    match = re.fullmatch(r"/api/governance/secrets/([^/]+)/[^/]+/rollback", path)
    if match:
        return {"deploymentId": match[1]}
    match = re.fullmatch(r"/api/delivery/runtime-residue/([^/]+)/restart", path)
    if match:
        return {"deploymentId": match[1]}
    return None


def blocking_window(target: dict[str, Any]) -> dict[str, Any] | None:
    if target.get("deploymentId"):
        item = pc.deployment(target["deploymentId"])
        return freezing(deployment_id=target["deploymentId"], plane_id=pc.plane_of(item) if item else None)
    if target.get("deploymentIds"):
        planes = {item.get("id"): pc.plane_of(item) for item in pc.deployments()}
        found = (freezing(deployment_id=key, plane_id=planes.get(key)) for key in dict.fromkeys(target["deploymentIds"]))
        return next((window for window in found if window is not None), None)
    return freezing(global_only=True)


async def freeze_middleware(request: Request, call_next):
    target = freeze_target(request.method, request.url.path)
    if target is not None and (target.get("bulk") or ROTATE_PATH.fullmatch(request.url.path)):
        try:
            target = freeze_target(request.method, request.url.path, await pc.read_json_body(request))
        except pc.UninspectableBody as error:
            if not target.get("bulk"):  # which deployments a rotation touches is unknown
                return JSONResponse(status_code=error.status, content={"detail": error.detail})
            # fail closed: an unreadable bulk body is treated as a change
    if target is not None:
        window = await asyncio.to_thread(blocking_window, target)
        if window is not None:
            override = (request.headers.get("x-mina-freeze-override") or "").strip()
            identity = await asyncio.to_thread(lambda: pc.core().agent_identity(request) or pc.core().resolve_identity(request))
            if not identity:
                return await call_next(request)  # the authentication middleware answers 401
            if override and pc.is_technology(identity):
                await asyncio.to_thread(pc.audit, "freeze.override", request.url.path,
                                        f"{window.get('name')}: {override[:500]}", identity=identity)
            else:
                return JSONResponse(status_code=423, content={
                    "detail": f"Change freeze '{window.get('name')}' is active until {window.get('endsAt')}. "
                              "Technology Team operators can override with the X-MINA-Freeze-Override header.",
                    "maintenanceWindowId": window.get("id")})
    return await call_next(request)


def checked_times(payload: WindowUpdate, starts: datetime) -> tuple[datetime, datetime]:
    if not pc.text(payload.name, 120):
        raise HTTPException(422, "A name is required")
    ends = pc.require_date(payload.endsAt, "endsAt")
    if ends <= starts:
        raise HTTPException(422, "endsAt must be after startsAt")
    if ends - starts > timedelta(days=31):
        raise HTTPException(422, "A maintenance window can last at most 31 days")
    if not payload.suppressAlerts and not payload.freezeChanges:
        raise HTTPException(422, "Choose alert suppression, a change freeze, or both")
    return starts, ends


def register(router: APIRouter) -> None:
    @router.get("/maintenance-windows")
    def list_windows(request: Request, includeExpired: bool = False):
        identity = pc.caller(request)
        current = pc.utcnow()
        values = []
        technology = pc.is_technology(identity)
        own = {item["id"]: pc.plane_of(item) for item in ([] if technology else pc.visible_deployments(request))}
        for window in windows():
            if not technology:
                # Delivery teams see global windows and those covering their own
                # deployments, never other teams' deployment or machine ids.
                scoped = bool(window.get("dataPlaneIds") or window.get("deploymentIds"))
                if scoped and not any(in_scope(window, deployment_id=key, plane_id=plane) for key, plane in own.items()):
                    continue
                window = {**window, "deploymentIds": [value for value in window.get("deploymentIds") or [] if value in own],
                          "dataPlaneIds": [value for value in window.get("dataPlaneIds") or [] if value in own.values()]}
            ends = pc.parse_time(window.get("endsAt"))
            starts = pc.parse_time(window.get("startsAt"))
            status = ("CANCELLED" if window.get("cancelledAt") else "EXPIRED" if ends and ends <= current
                      else "ACTIVE" if starts and starts <= current else "SCHEDULED")
            if status in {"EXPIRED", "CANCELLED"} and not includeExpired:
                continue
            values.append({**window, "status": status})
        return values

    @router.post("/maintenance-windows")
    def create_window(payload: WindowRequest, request: Request):
        identity = pc.require_technology(request)
        starts, ends = checked_times(payload, pc.require_date(payload.startsAt, "startsAt"))
        known_planes = {plane["id"] for plane in pc.core().data_plane_inventory()}
        unknown = [value for value in payload.dataPlaneIds if value not in known_planes]
        if unknown:
            raise HTTPException(404, f"Unknown data planes: {', '.join(unknown[:5])}")
        known_deployments = {item["id"] for item in pc.core().read_json(pc.core().DEPLOYMENTS_FILE, [])}
        unknown = [value for value in payload.deploymentIds if value not in known_deployments]
        if unknown:
            raise HTTPException(404, f"Unknown deployments: {', '.join(unknown[:5])}")
        item = {"id": pc.new_id(), **payload.model_dump(), "startsAt": starts.isoformat(), "endsAt": ends.isoformat(),
                "createdBy": identity.get("name"), "createdAt": pc.stamp()}
        with pc.core().STATE_LOCK:
            cutoff = pc.utcnow() - timedelta(days=RETAIN_EXPIRED_DAYS)
            values = [window for window in windows() if (pc.parse_time(window.get("endsAt")) or cutoff) > cutoff]
            if len(values) >= 500:
                raise HTTPException(409, "Too many maintenance windows; cancel or let some expire first")
            values.append(item)
            pc.save(WINDOWS_FILE, values)
        pc.audit("maintenance.create", item["id"], f"{item['name']} {item['startsAt']} - {item['endsAt']} "
                 f"suppress={item['suppressAlerts']} freeze={item['freezeChanges']}", identity=identity)
        return item

    @router.put("/maintenance-windows/{window_id}")
    def update_window(window_id: str, payload: WindowUpdate, request: Request):
        """Extend, shorten or reschedule a window that has not ended. Its scope stays as it is,
        and a window that has started keeps its start."""
        identity = pc.require_technology(request)
        with pc.core().STATE_LOCK:
            values, now = windows(), pc.utcnow()
            item = next((value for value in values if value.get("id") == window_id), None)
            if item is None:
                raise HTTPException(404, "Maintenance window not found")
            previous, stored = pc.parse_time(item.get("endsAt")), pc.parse_time(item.get("startsAt"))
            if item.get("cancelledAt") or previous is None or stored is None or previous <= now:
                raise HTTPException(409, "The maintenance window has ended; schedule a new one")
            starts, ends = checked_times(payload, stored if stored <= now else pc.require_date(payload.startsAt, "startsAt"))
            if ends <= now:
                raise HTTPException(422, "endsAt has passed. Cancel the window to end it now")
            item.update(payload.model_dump(exclude_unset=True), startsAt=starts.isoformat(), endsAt=ends.isoformat(),
                        updatedBy=identity.get("name"), updatedAt=pc.stamp())
            pc.save(WINDOWS_FILE, values)
        pc.audit("maintenance.update", window_id, f"{item['name']} {item['startsAt']} - {item['endsAt']} (ended {previous.isoformat()} before) "
                 f"suppress={item['suppressAlerts']} freeze={item['freezeChanges']}", identity=identity)
        return item

    @router.post("/maintenance-windows/{window_id}/cancel")
    def cancel_window(window_id: str, request: Request):
        identity = pc.require_technology(request)
        with pc.core().STATE_LOCK:
            values = windows()
            item = next((value for value in values if value.get("id") == window_id), None)
            if item is None:
                raise HTTPException(404, "Maintenance window not found")
            if item.get("cancelledAt"):
                raise HTTPException(409, "The maintenance window is already cancelled")
            item.update(cancelledAt=pc.stamp(), cancelledBy=identity.get("name"))
            pc.save(WINDOWS_FILE, values)
        pc.audit("maintenance.cancel", window_id, item.get("name", ""), identity=identity)
        return item
