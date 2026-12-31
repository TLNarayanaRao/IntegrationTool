"""Failed-job inbox, replay and dead-letter view.

The exported engine writes every failed job of a Starter Task (task, entry
activity, correlation id, fault and input) when its Data Plane asks for it
(``MINA_FAILED_JOBS_DIR``). Agents upload these records; the Control Plane
reads them directly for its own ``localhost`` workers.

Operators browse failed jobs per deployment (fault type, code, activity,
correlation id), inspect the input, and **replay** single jobs or up to 100 at
a time, optionally with an edited payload (single job). Every replay needs a
reason and is audited; it runs through the runtime command channel (at most
once, queued while the agent is offline). Jobs started by message
listeners/consumers form the **dead-letter** view.

Inputs are encrypted at rest with the Control Plane key. Records are bounded
per deployment (``MAX_PER_DEPLOYMENT``) and kept for
``MINA_ADMIN_FAILED_JOB_RETENTION_DAYS`` (default 30) days.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import ops_common as oc
from . import prod_common as pc
from . import runtime_commands
from .business_key_wire import clean_fields

MAX_PER_DEPLOYMENT = 2000
MAX_UPLOAD = 200
MAX_INPUT_CHARS = oc.MAX_JOB_INPUT_CHARS  # 256 KiB of input, base64 or JSON text
MAX_BULK = 100
STATUSES = {"NEW", "REPLAY_QUEUED", "REPLAYED", "REPLAY_FAILED", "DISCARDED", "RESOLVED"}
OPEN = {"NEW", "REPLAY_FAILED"}
JOB_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}")


class UploadRequest(BaseModel):
    jobs: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_UPLOAD)


class ReplayRequest(BaseModel):
    deploymentId: str
    jobIds: list[str] = Field(min_length=1, max_length=MAX_BULK)
    reason: str = Field(min_length=3, max_length=500)
    input: Any = None
    useEditedInput: bool = False
    expiresInSeconds: int | None = Field(default=None, ge=30, le=runtime_commands.MAX_EXPIRY_SECONDS)
    timeoutSeconds: int | None = Field(default=None, ge=5, le=runtime_commands.MAX_TIMEOUT_SECONDS)


class CloseRequest(BaseModel):
    deploymentId: str
    jobIds: list[str] = Field(min_length=1, max_length=500)
    outcome: str = "DISCARDED"
    reason: str = Field(min_length=3, max_length=500)


def retention_days() -> int:
    return pc.env_int("MINA_ADMIN_FAILED_JOB_RETENTION_DAYS", 30, 1)


def store_name(deployment_id: str) -> str:
    return f"failed-jobs/{pc.core().safe(deployment_id)}.json"


def jobs(deployment_id: str) -> list[dict[str, Any]]:
    return oc.load(store_name(deployment_id), [])


def recorded(deployment_ids: Any) -> set[str]:
    """The deployments that have a failed-job store, from one directory listing."""
    directory = pc.data_path(oc.name("failed-jobs"))
    stored = {path.name for path in directory.glob("*.json")} if directory.is_dir() else set()
    return {value for value in deployment_ids if f"{pc.core().safe(value)}.json" in stored}


def save_jobs(deployment_id: str, values: list[dict[str, Any]]) -> None:
    cutoff = pc.utcnow() - timedelta(days=retention_days())
    values = [value for value in values if (pc.parse_time(value.get("receivedAt")) or cutoff) > cutoff
              or value.get("status") == "REPLAY_QUEUED"]
    if len(values) > MAX_PER_DEPLOYMENT:
        closed = [value["id"] for value in values if value.get("status") not in OPEN | {"REPLAY_QUEUED"}]
        drop = set(closed[:len(values) - MAX_PER_DEPLOYMENT])
        values = [value for value in values if value["id"] not in drop]
        if len(values) > MAX_PER_DEPLOYMENT:  # still too many open jobs: the oldest go
            values = values[-MAX_PER_DEPLOYMENT:]
    oc.save(store_name(deployment_id), values)


def summary_view(job: dict[str, Any]) -> dict[str, Any]:
    view = {key: value for key, value in job.items() if key != "sealedInput"} | {"hasInput": bool(job.get("sealedInput"))}
    if view.get("trackedFields"):  # digests of masked business keys stay server-side
        view["trackedFields"] = [{key: item for key, item in field.items() if key != "hash"} for field in view["trackedFields"]]
    return view


def _clean_fault(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {"message": pc.text(value, 2000) or "Job failed"}
    return {pc.text(key, 40): pc.text(item, 2000) for key, item in list(value.items())[:10]
            if key in {"message", "activityId", "activityName", "activityType", "faultType", "faultCode", "code", "errorType"}}


def _input_types(value: Any) -> list[dict[str, Any]]:
    """Where the input holds amounts, dates or bytes that were written as text (the engine restores them on replay)."""
    output = []
    for item in value[:2000] if isinstance(value, list) else []:
        path = item.get("path") if isinstance(item, dict) else None
        if (isinstance(path, list) and len(path) <= 100 and item.get("type") in {"decimal", "bytes", "datetime", "date", "time", "uuid"}
                and all(isinstance(step, str) and len(step) <= 500 or type(step) is int for step in path)):
            output.append({"path": path, "type": item["type"]})
    return output


def normalize(raw: dict[str, Any], item: dict[str, Any], starter_kinds: dict[str, str]) -> dict[str, Any] | None:
    """Agents are untrusted: keep only known fields, bounded and typed."""
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), str) or not JOB_ID.fullmatch(raw["id"]):
        return None
    try:  # half of an emoji, NaN and Infinity could be stored but never sent to a browser again
        text = json.dumps(raw)
        job_input = json.loads(text, parse_constant=str).get("input")  # exactly what the job received: it is replayed
        # Names and messages show half of an emoji as the text \ud83d.
        raw = json.loads(re.sub("[\ud800-\udfff]", lambda half: f"\\\\u{ord(half[0]):04x}", json.dumps(raw, ensure_ascii=False)), parse_constant=str)
    except (TypeError, ValueError, RecursionError):
        return None
    task_id = pc.text(raw.get("taskId"), 160)
    if not task_id:
        return None
    encoding = raw.get("inputEncoding") if raw.get("inputEncoding") in {"json", "base64"} else None
    truncated = bool(raw.get("inputTruncated")) or encoding is None
    if encoding is not None:
        try:
            size = len(json.dumps(job_input, ensure_ascii=False))
        except (TypeError, ValueError):
            size = MAX_INPUT_CHARS + 1
        if size > MAX_INPUT_CHARS or (encoding == "base64" and not isinstance(job_input, str)):
            truncated, encoding = True, None
    starter_type = pc.text(raw.get("starterType"), 40)
    mode = raw.get("mode") if raw.get("mode") in {"event", "entry", "task"} else "task"
    kind = oc.classify(starter_type) if starter_type else starter_kinds.get(task_id, "direct")
    return {"id": raw["id"], "deploymentId": item["id"], "dataPlaneId": pc.plane_of(item),
            "teamId": item.get("teamId") or pc.core().TECHNOLOGY_TEAM_ID, "application": item.get("application"),
            "environment": item.get("environment"), "taskId": task_id, "taskName": pc.text(raw.get("taskName"), 200) or task_id,
            "starterType": starter_type, "kind": kind,
            "entryActivityId": pc.text(raw.get("entryActivityId"), 160) or None, "mode": mode,
            "correlationId": pc.text(raw.get("correlationId"), 250) or None, "runId": pc.text(raw.get("runId"), 120) or None,
            "failedAt": pc.text(raw.get("failedAt"), 64), "receivedAt": pc.utcnow().isoformat(),
            "instanceId": pc.text(raw.get("instanceId"), 160), "durationMs": pc.core().reported_number(raw.get("durationMs")),
            "fault": _clean_fault(raw.get("fault")), "inputEncoding": encoding, "inputTruncated": truncated,
            "inputBytes": pc.core().reported_number(raw.get("inputBytes")),
            "inputLossy": [pc.text(value, 40) for value in raw.get("inputLossy") or []][:10] if isinstance(raw.get("inputLossy"), list) else [],
            **({"inputTypes": types} if encoding == "json" and (types := _input_types(raw.get("inputTypes"))) else {}),
            "sealedInput": oc.seal(job_input) if encoding else None,
            "status": "NEW", "replays": [],
            **({"trackedFields": fields} if (fields := clean_fields(raw.get("trackedFields"))) else {})}


def ingest(item: dict[str, Any], raw_jobs: list[dict[str, Any]]) -> list[str]:
    """Store uploaded failed jobs (idempotent by job id). Returns the ids that are now stored."""
    kinds = {value["taskId"]: value["kind"] for value in oc.starters(item)}
    accepted, fresh = [], []
    with oc.lock():
        values = jobs(item["id"])
        known = {value["id"] for value in values}
        for raw in raw_jobs[:MAX_UPLOAD]:
            job = normalize(raw, item, kinds)
            if job is None:
                continue
            accepted.append(job["id"])
            if job["id"] not in known:
                known.add(job["id"])
                values.append(job)
                fresh.append(job)
        if fresh:
            save_jobs(item["id"], values)
    return accepted


def collect_local(item: dict[str, Any], directory: Path) -> int:
    """Read failed-job files written by localhost workers, store them, delete the stored files."""
    if not directory.is_dir():
        return 0
    files = sorted(directory.glob("*.json"))[:MAX_UPLOAD]
    raw = []
    for path in files:
        try:
            raw.append((path, json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            path.unlink(missing_ok=True)  # torn or foreign file: nothing to keep
    accepted = set(ingest(item, [value for _, value in raw]))
    for path, value in raw:
        if not isinstance(value, dict) or value.get("id") in accepted or not JOB_ID.fullmatch(str(value.get("id") or "")):
            path.unlink(missing_ok=True)
    return len(accepted)


def on_command(command: dict[str, Any]) -> None:
    origin = command.get("origin") or {}
    if origin.get("kind") != "failed-job":
        return
    status = {"SUCCEEDED": "REPLAYED"}.get(command["status"], "REPLAY_FAILED")
    with oc.lock():
        values = jobs(command["deploymentId"])
        job = next((value for value in values if value["id"] == origin.get("id")), None)
        if job is None:
            return
        for replay in job.get("replays") or []:
            if replay.get("commandId") == command["id"]:
                replay.update(status=command["status"], completedAt=command.get("completedAt"),
                              result={key: (command.get("result") or {}).get(key) for key in
                                      ("message", "jobStatus", "correlationId", "durationMs", "fault")})
        if job.get("pendingCommandId") == command["id"]:
            job.pop("pendingCommandId", None)
            job["status"] = status
        elif ((command.get("result") or {}).get("lateResult") and job.get("status") == "REPLAY_FAILED"
              and (job.get("replays") or [{}])[-1].get("commandId") == command["id"]):
            job["status"] = status  # the agent's real outcome arrived after the lease ended (was UNKNOWN)
        save_jobs(command["deploymentId"], values)


def _select(values: list[dict[str, Any]], ids: list[str]) -> list[dict[str, Any]]:
    wanted = list(dict.fromkeys(ids))
    by_id = {value["id"]: value for value in values}
    missing = [value for value in wanted if value not in by_id]
    if missing:
        raise HTTPException(404, f"Failed jobs not found: {', '.join(missing[:5])}")
    return [by_id[value] for value in wanted]


def replay(payload: ReplayRequest, request: Request) -> dict[str, Any]:
    item, identity = oc.writable_deployment(request, payload.deploymentId)
    reason = oc.require_reason(payload.reason)
    if payload.useEditedInput and len(payload.jobIds) != 1:
        raise HTTPException(422, "An edited payload can be used when replaying a single job")
    if payload.useEditedInput:
        oc.require_input_size(payload.input)
    queued, skipped = [], []
    with oc.lock():
        values = jobs(item["id"])
        selected = _select(values, payload.jobIds)
        for position, job in enumerate(selected):
            if job["status"] == "REPLAY_QUEUED":
                skipped.append({"id": job["id"], "reason": "A replay of this job is already pending"})
                continue
            if payload.useEditedInput:
                job_input, encoding, edited = payload.input, "json", True
            else:
                if job.get("inputTruncated") or not job.get("sealedInput"):
                    skipped.append({"id": job["id"], "reason": "The original input was too large or not serializable; replay it with an edited payload"})
                    continue
                job_input, encoding, edited = oc.unseal(job["sealedInput"]), job.get("inputEncoding") or "json", False
            spec = {"taskId": job["taskId"], "entryActivityId": job.get("entryActivityId"), "mode": job.get("mode"),
                    "inputEncoding": encoding, **({"inputTypes": job["inputTypes"]} if job.get("inputTypes") else {})}
            try:
                command = runtime_commands.enqueue(item, spec, job_input, identity=identity, reason=reason,
                                                   origin={"kind": "failed-job", "id": job["id"]},
                                                   expires_in=payload.expiresInSeconds, timeout=payload.timeoutSeconds)
            except HTTPException as error:
                if not queued:
                    raise  # nothing changed yet: report the error as is
                # Keep what was queued consistent (saved below) and report the rest as skipped.
                skipped.extend({"id": value["id"], "reason": str(error.detail)} for value in selected[position:])
                break
            job["status"], job["pendingCommandId"] = "REPLAY_QUEUED", command["id"]
            job.setdefault("replays", []).append({"commandId": command["id"], "requestedAt": command["createdAt"],
                                                  "requestedBy": pc.actor(identity)["name"], "reason": reason,
                                                  "editedInput": edited, "status": "QUEUED"})
            job["replays"] = job["replays"][-20:]
            queued.append({"jobId": job["id"], "commandId": command["id"]})
        if queued:
            save_jobs(item["id"], values)
    if queued:
        pc.audit("failed-job.replay", item["id"], f"{len(queued)} job(s){' with edited input' if payload.useEditedInput else ''}: "
                 f"{', '.join(value['jobId'] for value in queued[:10])} — {reason}", identity=identity, team_id=item.get("teamId"))
    return {"queued": queued, "skipped": skipped, "dataPlaneId": pc.plane_of(item),
            "agentLastSeenSeconds": oc.agent_age(pc.plane_of(item))}


def close(payload: CloseRequest, request: Request) -> dict[str, Any]:
    if payload.outcome not in {"DISCARDED", "RESOLVED"}:
        raise HTTPException(422, "outcome must be DISCARDED or RESOLVED")
    item, identity = oc.writable_deployment(request, payload.deploymentId)
    reason = oc.require_reason(payload.reason)
    changed = []
    with oc.lock():
        values = jobs(item["id"])
        for job in _select(values, payload.jobIds):
            if job["status"] == "REPLAY_QUEUED":
                raise HTTPException(409, f"Job {job['id']} has a pending replay; cancel the command first")
            job.update(status=payload.outcome, closedAt=pc.utcnow().isoformat(), closedBy=pc.actor(identity)["name"], closeReason=reason)
            job.pop("sealedInput", None) if payload.outcome == "DISCARDED" else None
            changed.append(job["id"])
        save_jobs(item["id"], values)
    pc.audit(f"failed-job.{payload.outcome.lower()}", item["id"], f"{len(changed)} job(s): {', '.join(changed[:10])} — {reason}",
             identity=identity, team_id=item.get("teamId"))
    return {"updated": changed}


def search(request: Request, *, deployment_id: str | None, status: str | None, task_id: str | None, kind: str | None,
           text: str | None, limit: int, offset: int) -> dict[str, Any]:
    deployments = [item for item in pc.visible_deployments(request) if not deployment_id or item["id"] == deployment_id]
    if deployment_id and not deployments:
        raise HTTPException(404, "Deployment not found")
    needle = (text or "").strip().lower()[:200]
    rows: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    stored = recorded([item["id"] for item in deployments])  # one directory listing instead of one file check per deployment
    for item in deployments:
        for job in jobs(item["id"]) if item["id"] in stored else ():
            counts[job["status"]] = counts.get(job["status"], 0) + 1
            if status == "OPEN" and job["status"] not in OPEN:
                continue
            if status and status != "OPEN" and job["status"] != status:
                continue
            if task_id and job["taskId"] != task_id:
                continue
            if kind and job.get("kind") != kind:
                continue
            if needle and needle not in " ".join(str(value or "") for value in (
                    job.get("correlationId"), job.get("taskId"), job.get("taskName"), *(job.get("fault") or {}).values())).lower():
                continue
            rows.append(summary_view(job))
    rows.sort(key=lambda value: value.get("receivedAt") or "", reverse=True)
    limit = max(1, min(limit, 500))
    offset = max(0, offset)
    return {"total": len(rows), "offset": offset, "limit": limit, "items": rows[offset:offset + limit], "byStatus": counts,
            "retentionDays": retention_days()}


def register(router: APIRouter, agent_router: APIRouter) -> None:
    @router.get("/failed-jobs")
    def list_failed_jobs(request: Request, deploymentId: str | None = None, status: str | None = None, taskId: str | None = None,
                         kind: str | None = None, deadLetter: bool = False, q: str | None = None, limit: int = 100, offset: int = 0):
        if status and status.upper() not in STATUSES | {"OPEN"}:
            raise HTTPException(422, "Unknown failed-job status")
        return search(request, deployment_id=deploymentId, status=status.upper() if status else None, task_id=taskId,
                      kind="message" if deadLetter else kind, text=q, limit=limit, offset=offset)

    @router.get("/failed-jobs/{deployment_id}/{job_id}")
    def get_failed_job(deployment_id: str, job_id: str, request: Request):
        item = oc.visible_deployment(request, deployment_id)
        job = next((value for value in jobs(item["id"]) if value["id"] == job_id), None)
        if job is None:
            raise HTTPException(404, "Failed job not found")
        output = summary_view(job)
        if job.get("sealedInput"):
            output["input"] = oc.unseal(job["sealedInput"])
            pc.audit("failed-job.view", item["id"], job_id, identity=pc.caller(request), team_id=item.get("teamId"))
        output["canReplay"] = oc.can_manage(pc.caller(request))
        from . import known_errors  # imports this module
        output["knownError"] = known_errors.for_job(request, job)
        return oc.json_answer(output)

    @router.post("/failed-jobs/replay")
    def replay_failed_jobs(payload: ReplayRequest, request: Request):
        return replay(payload, request)

    @router.post("/failed-jobs/close")
    def close_failed_jobs(payload: CloseRequest, request: Request):
        return close(payload, request)

    @agent_router.post("/deployments/{deployment_id}/failed-jobs")
    def upload_failed_jobs(plane_id: str, deployment_id: str, payload: UploadRequest, request: Request):
        pc.core().require_runtime_agent(request, plane_id)
        item = pc.deployment(deployment_id)
        if item is None or pc.plane_of(item) != plane_id:
            raise HTTPException(404, "Deployment not found on this data plane")
        return {"accepted": ingest(item, payload.jobs)}
