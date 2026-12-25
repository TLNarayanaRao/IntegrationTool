"""Message stores, data stewardship and backup endpoints of running applications.

Engines report counts with their live status (no message content). Operators
browse a message store, redeliver or drop messages, pause and resume a store,
and decide golden records that wait in quarantine. Each request runs on the
Data Plane through the runtime command channel (``backend/app/
integration_stores.py``, ``control``).

Message and record content is only held in memory here, for ten minutes, for
the person who asked. It is never written to the Control Plane's data folder.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import ops_common as oc
from . import prod_common as pc
from . import runtime_commands

READS = {"browse", "golden", "quarantine"}
STORE_ACTIONS = {"browse", "redeliver", "drop", "activate", "deactivate"}
RESULT_SECONDS = 600
MAX_RESULTS = 100
_LOCK = threading.Lock()
_RESULTS: dict[str, tuple[float, dict[str, Any]]] = {}


class ActionRequest(BaseModel):
    action: Literal["browse", "redeliver", "drop", "activate", "deactivate", "golden", "quarantine", "approve", "link", "reject", "merge"]
    storeName: str | None = Field(default=None, max_length=200)
    messageIds: list[str] = Field(default_factory=list, max_length=500)
    goldenDomain: str | None = Field(default=None, max_length=200)
    quarantineId: str | None = Field(default=None, max_length=80)
    goldenId: str | None = Field(default=None, max_length=200)
    mergeGoldenId: str | None = Field(default=None, max_length=200)
    q: str | None = Field(default=None, max_length=200)
    limit: int = Field(default=25, ge=1, le=100)
    offset: int = Field(default=0, ge=0)
    reason: str | None = Field(default=None, max_length=500)


def keep_result(command_id: str, output: dict[str, Any]) -> None:
    now = time.monotonic()
    with _LOCK:
        for key in [key for key, (until, _value) in _RESULTS.items() if until <= now]:
            del _RESULTS[key]
        while len(_RESULTS) >= MAX_RESULTS:
            del _RESULTS[next(iter(_RESULTS))]
        _RESULTS[command_id] = now + RESULT_SECONDS, output


def _count(value: Any) -> int:
    return int(pc.core().reported_number(value) or 0)


def clean_status(value: dict[str, Any]) -> dict[str, Any]:
    """The store part of an engine status document (untrusted): typed and bounded."""
    output: dict[str, Any] = {}
    if isinstance(value.get("stores"), dict):
        rows = lambda key: [row for row in (value["stores"].get(key) or [])[:200] if isinstance(row, dict)] if isinstance(value["stores"].get(key), list) else []
        output["stores"] = [{**{key: pc.text(row.get(key), 200) for key in ("name", "failAction", "failStore", "oldestAt")},
                             "reason": pc.text(row.get("reason"), 500), "active": row.get("active") is not False,
                             **{key: _count(row.get(key)) for key in ("maxAttempts", "waiting", "failed", "inDelivery")}} for row in rows("stores")]
        output["golden"] = [{"domain": pc.text(row.get("domain"), 200), "records": _count(row.get("records")),
                             "quarantined": _count(row.get("quarantined"))} for row in rows("golden")]
    if isinstance(value.get("endpoints"), list):
        output["endpoints"] = [{"endpoint": pc.text(row.get("endpoint"), 500), "error": pc.text(row.get("error"), 200),
                                "retryInSeconds": pc.core().reported_number(row.get("retryInSeconds")), "failures": _count(row.get("failures"))}
                               for row in value["endpoints"][:100] if isinstance(row, dict)]
    return output


def view(item: dict[str, Any]) -> dict[str, Any]:
    status = oc.status_of(item["id"]) or {}
    instances = status.get("instances") or []
    # Instances on one host share the store file: the newest report is the state, not a sum.
    newest = max((row for row in instances if "stores" in row), key=lambda row: row.get("updatedAt") or "", default={})
    suspended = [{**row, "instanceId": instance.get("instanceId")} for instance in instances for row in instance.get("endpoints") or []]
    return {"deploymentId": item["id"], "application": item.get("application"), "environment": item.get("environment"), "state": item.get("state"),
            "dataPlaneId": pc.plane_of(item), "supported": oc.hot_controls_supported(item), "agentLastSeenSeconds": oc.agent_age(pc.plane_of(item)),
            "statusAgeSeconds": status.get("ageSeconds"), "stores": newest.get("stores") or [], "golden": newest.get("golden") or [],
            "endpoints": suspended, "reported": "stores" in newest or any("endpoints" in row for row in instances)}


def _parameters(payload: ActionRequest) -> tuple[dict[str, Any], str]:
    def need(value: str | None, label: str) -> str:
        text = pc.text(value, 200)
        if not text:
            raise HTTPException(422, f"{label} is required")
        return text

    values: dict[str, Any] = {"action": payload.action}
    if payload.action in READS:
        values.update(limit=payload.limit, offset=payload.offset)
    if payload.action in STORE_ACTIONS:
        values["storeName"] = label = need(payload.storeName, "storeName")
        if payload.action in {"redeliver", "drop"}:
            if not payload.messageIds:
                raise HTTPException(422, "Choose at least one message")
            values["messageIds"] = payload.messageIds
            label += f", {len(payload.messageIds)} message(s)"
        return values, label
    values["goldenDomain"] = label = need(payload.goldenDomain, "goldenDomain")
    if payload.action == "golden":
        values["q"] = payload.q or ""
    if payload.action in {"approve", "link", "reject"}:
        values["quarantineId"] = need(payload.quarantineId, "quarantineId")
        label += f", record {values['quarantineId']}"
    if payload.action in {"link", "merge"}:
        values["goldenId"] = need(payload.goldenId, "goldenId")
        label += f", golden record {values['goldenId']}"
    if payload.action == "merge":
        values["mergeGoldenId"] = need(payload.mergeGoldenId, "mergeGoldenId")
        label += f" with {values['mergeGoldenId']}"
    return values, label


def register(router: APIRouter) -> None:
    @router.get("/stores")
    def list_stores(request: Request):
        return [view(item) for item in pc.visible_deployments(request) if oc.is_python_runtime(item)]

    @router.post("/stores/{deployment_id}/actions")
    def act(deployment_id: str, payload: ActionRequest, request: Request):
        read = payload.action in READS
        item, identity = oc.writable_deployment(request, deployment_id)  # content too: counts are what viewers see
        parameters, label = _parameters(payload)
        reason = "Viewed" if read else oc.require_reason(payload.reason)
        if not oc.hot_controls_supported(item):
            raise HTTPException(409, "Message stores and golden records need a Python application on a host-based Data Plane")
        command = runtime_commands.enqueue(item, {"mode": "store"}, parameters, identity=identity, reason=reason,
                                           origin={"kind": "store-read" if read else "store", "id": pc.actor(identity)["name"],
                                                   "label": f"{payload.action} {label}"[:300]},
                                           expires_in=120 if read else None, timeout=60)
        if not read:
            pc.audit(f"store.{payload.action}", deployment_id, f"{label} — {reason}"[:1000], identity=identity, team_id=item.get("teamId"))
        return {"commandId": command["id"], "agentLastSeenSeconds": oc.agent_age(pc.plane_of(item))}

    @router.get("/stores/results/{command_id}")
    def result(command_id: str, request: Request):
        command = next((value for value in runtime_commands.commands() if value.get("id") == command_id), None)
        origin = (command or {}).get("origin") or {}
        if (command is None or origin.get("kind") not in {"store", "store-read"} or command["deploymentId"] not in oc.visible_ids(request)
                or origin.get("id") != pc.actor(pc.caller(request))["name"]):
            raise HTTPException(404, "Store request not found")
        with _LOCK:
            kept = _RESULTS.get(command_id)
        message = (command.get("result") or {}).get("message")
        if command["status"] == "FAILED" and "Unknown task: None" in str((command.get("result") or {}).get("stderrTail")):
            message = "This deployment was exported before message stores were added. Export it again with the current Studio and redeploy."
        return {"status": command["status"], "finished": command["status"] in runtime_commands.FINAL, "message": message,
                "output": kept[1] if kept and kept[0] > time.monotonic() else None}
