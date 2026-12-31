"""Throughput and intake controls per Starter Task (back-pressure without undeploying).

For each Starter Task of a deployment operators set

* ``paused`` - stop taking new work (listeners and consumers stop receiving,
  so messages stay on the broker; HTTP listeners answer 503; timers stop firing),
* ``maxConcurrent`` - jobs in flight per worker,
* ``ratePerMinute`` - admitted jobs per minute per worker (HTTP answers 429),
* ``breaker`` - circuit breaker: open after ``failureThreshold`` consecutive
  failed jobs for ``cooldownSeconds``, then one trial job (half-open).

Settings are versioned (revision + bounded history), changed with optimistic
concurrency (``expectedRevision``), audited with a reason, and can be rolled
back to an earlier revision. They apply **without a restart**: the effective
control document (operator settings plus schedule pauses from blackout and
maintenance windows) is delivered to the agent on its next poll and written to
the engine's control file; the engine reports the revision it applied, so the
console shows "applied" or "pending". A pause-all switch covers every
listener and consumer of a deployment at once.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import ops_common as oc
from . import prod_common as pc
from . import schedules

CONTROLS_FILE = "intake-controls.json"
EFFECTIVE_FILE = "effective-controls.json"
HISTORY_LIMIT = 50


class BreakerSettings(BaseModel):
    failureThreshold: int = Field(ge=1, le=10000)
    cooldownSeconds: int = Field(default=60, ge=1, le=86400)


class StarterSettings(BaseModel):
    paused: bool = False
    maxConcurrent: int | None = Field(default=None, ge=1, le=10000)
    ratePerMinute: int | None = Field(default=None, ge=1, le=600000)
    breaker: BreakerSettings | None = None
    reason: str = Field(min_length=3, max_length=500)
    expectedRevision: int | None = None


class BulkRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)
    kinds: list[str] = Field(default_factory=lambda: ["message", "http"])


class RollbackRequest(BaseModel):
    revision: int = Field(ge=0)
    reason: str = Field(min_length=3, max_length=500)


def documents() -> dict[str, Any]:
    return oc.load(CONTROLS_FILE, {})


def desired(deployment_id: str) -> dict[str, Any]:
    value = documents().get(deployment_id)
    return value if isinstance(value, dict) else {"revision": 0, "starters": {}, "history": []}


def _clean(settings: dict[str, Any]) -> dict[str, Any]:
    output = {key: value for key, value in settings.items() if key in {"paused", "maxConcurrent", "ratePerMinute", "breaker", "reason"}
              and value not in (None, False, "")}
    return output


def change(item: dict[str, Any], identity: dict[str, Any], reason: str, mutate, expected: int | None = None) -> dict[str, Any]:
    """Apply ``mutate(starters)`` as a new revision (optimistic concurrency, bounded history)."""
    with oc.lock():
        values = documents()
        current = values.get(item["id"]) if isinstance(values.get(item["id"]), dict) else {"revision": 0, "starters": {}, "history": []}
        if expected is not None and expected != current.get("revision", 0):
            raise HTTPException(409, f"Intake controls changed (revision {current.get('revision', 0)}); refresh and try again")
        starters = json.loads(json.dumps(current.get("starters") or {}))
        mutate(starters)
        starters = {task_id: _clean(value) for task_id, value in starters.items() if _clean(value)}
        if starters == (current.get("starters") or {}):
            return current
        revision = int(current.get("revision", 0)) + 1
        history = [*(current.get("history") or []), {"revision": revision, "at": pc.utcnow().isoformat(),
                                                    "by": pc.actor(identity)["name"], "reason": reason, "starters": starters}]
        current = {"revision": revision, "starters": starters, "updatedAt": pc.utcnow().isoformat(),
                   "updatedBy": pc.actor(identity)["name"], "history": history[-HISTORY_LIMIT:]}
        values[item["id"]] = current
        known = {value["id"] for value in pc.deployments()}
        oc.save(CONTROLS_FILE, {key: value for key, value in values.items() if key in known})
        return current


def _effective_starters(item: dict[str, Any]) -> tuple[dict[str, Any], str]:
    starters: dict[str, Any] = {}
    for task_id, value in (desired(item["id"]).get("starters") or {}).items():
        entry = {key: value[key] for key in ("paused", "maxConcurrent", "ratePerMinute", "breaker") if key in value}
        if entry.get("paused"):
            entry["reason"] = "operator"
        starters[task_id] = entry
    for task_id, reason in schedules.paused_reasons(item).items():
        starters.setdefault(task_id, {}).update(paused=True, reason=reason)
    return starters, hashlib.sha256(json.dumps(starters, sort_keys=True).encode()).hexdigest()


def _revisions(items: list[dict[str, Any]], digests: dict[str, str]) -> dict[str, int]:
    """Stable revision per deployment: bumped when its effective document changed. One write at most."""
    with oc.lock():
        values = pc.load(oc.name(EFFECTIVE_FILE), {})  # fresh under the lock, never a read-pass copy
        changed = False
        for item in items:
            stored = values.get(item["id"]) if isinstance(values.get(item["id"]), dict) else {"revision": 0}
            if stored.get("digest") != digests[item["id"]]:
                values[item["id"]] = {"revision": int(stored.get("revision", 0)) + 1, "digest": digests[item["id"]]}
                changed = True
        if changed:
            known = {value["id"] for value in pc.deployments()}
            oc.save(EFFECTIVE_FILE, {key: value for key, value in values.items() if key in known})
        return {item["id"]: int(values[item["id"]]["revision"]) for item in items}


def effective_documents(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Control documents for the engines (operator settings + schedule pauses), with stable revisions."""
    with oc.read_pass():
        computed = {item["id"]: _effective_starters(item) for item in items}
        revisions = _revisions(items, {key: value[1] for key, value in computed.items()})
    return {key: {"revision": revisions[key], "deploymentId": key, "starters": value[0]} for key, value in computed.items()}


def effective_document(item: dict[str, Any]) -> dict[str, Any]:
    return effective_documents([item])[item["id"]]


def plane_documents(plane_id: str) -> dict[str, dict[str, Any]]:
    return effective_documents([item for item in pc.deployments() if pc.plane_of(item) == plane_id and oc.is_python_runtime(item)])


def view(item: dict[str, Any], effective: dict[str, Any] | None = None) -> dict[str, Any]:
    doc = desired(item["id"])
    effective = effective or effective_document(item)
    status = oc.status_of(item["id"]) or {}
    live = oc.merged_starter_status(item["id"])
    lost = {row["taskId"]: row for row in oc.reconnecting(item)}
    revisions = [instance.get("controlRevision") for instance in status.get("instances") or []]
    applied = min((value for value in revisions if isinstance(value, int)), default=None) if revisions else None
    rows = []
    for starter in oc.starters(item):
        rows.append({**starter, "settings": (doc.get("starters") or {}).get(starter["taskId"], {}),
                     "effective": effective["starters"].get(starter["taskId"], {}), "status": live.get(starter["taskId"]),
                     "reconnecting": lost.get(starter["taskId"])})
    return {"deploymentId": item["id"], "application": item.get("application"), "environment": item.get("environment"),
            "state": item.get("state"), "dataPlaneId": pc.plane_of(item), "revision": doc.get("revision", 0),
            "updatedAt": doc.get("updatedAt"), "updatedBy": doc.get("updatedBy"), "effectiveRevision": effective["revision"],
            "appliedRevision": applied, "applied": applied is not None and applied >= effective["revision"],
            "statusAgeSeconds": status.get("ageSeconds"), "supported": oc.hot_controls_supported(item),
            "agentLastSeenSeconds": oc.agent_age(pc.plane_of(item)), "starters": rows,
            "history": [{key: value for key, value in entry.items()} for entry in reversed(doc.get("history") or [])][:HISTORY_LIMIT]}


def register(router: APIRouter) -> None:
    @router.get("/intake")
    def intake_overview(request: Request):
        with oc.read_pass():
            items = [item for item in pc.visible_deployments(request) if oc.is_python_runtime(item)]
            effective = effective_documents(items)
            return pc.core().plain_json([view(item, effective[item["id"]]) for item in items])

    @router.get("/intake/{deployment_id}")
    def intake_detail(deployment_id: str, request: Request):
        return view(oc.visible_deployment(request, deployment_id))

    @router.put("/intake/{deployment_id}/{task_id}")
    def set_intake(deployment_id: str, task_id: str, payload: StarterSettings, request: Request):
        item, identity = oc.writable_deployment(request, deployment_id)
        oc.starter(item, task_id)
        reason = oc.require_reason(payload.reason)
        settings = {"paused": payload.paused, "maxConcurrent": payload.maxConcurrent, "ratePerMinute": payload.ratePerMinute,
                    "breaker": payload.breaker.model_dump() if payload.breaker else None}

        def mutate(starters):
            starters[task_id] = settings
        result = change(item, identity, reason, mutate, payload.expectedRevision)
        pc.audit("intake.update", deployment_id, f"{task_id} revision {result['revision']}: "
                 f"{json.dumps({key: value for key, value in settings.items() if value not in (None, False)})} — {reason}",
                 identity=identity, team_id=item.get("teamId"))
        return view(item)

    def bulk(deployment_id: str, payload: BulkRequest, request: Request, paused: bool):
        item, identity = oc.writable_deployment(request, deployment_id)
        reason = oc.require_reason(payload.reason)
        targets = [value["taskId"] for value in oc.starters(item) if value["kind"] in set(payload.kinds)]
        if not targets:
            raise HTTPException(404, "No Starter Tasks of the selected kinds")

        def mutate(starters):
            for task_id in targets:
                starters.setdefault(task_id, {})["paused"] = paused
        result = change(item, identity, reason, mutate)
        pc.audit("intake.pause-all" if paused else "intake.resume-all", deployment_id,
                 f"{len(targets)} starter(s) revision {result['revision']} — {reason}", identity=identity, team_id=item.get("teamId"))
        return view(item)

    @router.post("/intake/{deployment_id}/pause-all")
    def pause_all(deployment_id: str, payload: BulkRequest, request: Request):
        return bulk(deployment_id, payload, request, True)

    @router.post("/intake/{deployment_id}/resume-all")
    def resume_all(deployment_id: str, payload: BulkRequest, request: Request):
        return bulk(deployment_id, payload, request, False)

    @router.post("/intake/{deployment_id}/rollback")
    def rollback(deployment_id: str, payload: RollbackRequest, request: Request):
        item, identity = oc.writable_deployment(request, deployment_id)
        reason = oc.require_reason(payload.reason)
        doc = desired(deployment_id)
        if payload.revision == 0:
            target = {}
        else:
            entry = next((value for value in doc.get("history") or [] if value.get("revision") == payload.revision), None)
            if entry is None:
                raise HTTPException(404, "That revision is no longer in the history")
            target = entry["starters"]

        def mutate(starters):
            starters.clear()
            starters.update(json.loads(json.dumps(target)))
        result = change(item, identity, reason, mutate)
        pc.audit("intake.rollback", deployment_id, f"to revision {payload.revision} as {result['revision']} — {reason}",
                 identity=identity, team_id=item.get("teamId"))
        return view(item)
