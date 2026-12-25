"""Known errors: what a failure means and how to fix it, matched to failed jobs.

Open failed jobs are grouped by the kind of failure (numbers, ids and quoted
values in the message are ignored), so 500 failures with one cause are one row.
A known error is matched by text in the failure message and, optionally, by
fault type and application. The most specific match wins.

All open jobs of one kind can be replayed or closed together, for example after
the cause is fixed.

The Technology Team's entries are shared with every team; a delivery team's own
entries are seen by that team only. Recording an entry never changes or replays a job.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import failed_jobs
from . import ops_common as oc
from . import prod_common as pc

STORE_FILE = "known-errors.json"
MAX_ENTRIES = 1000
MAX_GROUPS = 200
_VARIABLE = re.compile(r"""'[^']*'|"[^"]*"|\b[0-9a-f]{8}-[0-9a-f-]{27}\b|\b(?=[0-9a-f]*\d)[0-9a-f]{12,}\b|\d+(?:[.:,-]\d+)*""", re.I)


class KnownErrorRequest(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    messageContains: str = Field(min_length=4, max_length=500)
    faultType: str = Field(default="", max_length=120)
    application: str = Field(default="", max_length=200)
    cause: str = Field(default="", max_length=4000)
    fix: str = Field(min_length=3, max_length=8000)
    replay: Literal["after-fix", "safe", "never"] = "after-fix"
    link: str = Field(default="", max_length=1000)


class GroupRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)
    # The newest job the person saw. Jobs that failed after that are left open.
    seenUntil: str = Field(default="", max_length=64)


def entries() -> list[dict[str, Any]]:
    return pc.load(STORE_FILE, [])


def visible(request: Request, values: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    teams = pc.caller_teams(request)
    return [value for value in (entries() if values is None else values)
            if teams is None or value.get("shared") or value.get("teamId") in teams]


def editable(identity: dict[str, Any], value: dict[str, Any]) -> bool:
    return pc.is_technology(identity) or (oc.can_manage(identity) and not value.get("shared")
                                          and value.get("teamId") == identity.get("teamId"))


def _words(value: Any) -> str:
    return " ".join(str(value or "").lower().split())


def fault_type(job: dict[str, Any]) -> str:
    fault = job.get("fault") or {}
    return str(fault.get("faultType") or fault.get("faultCode") or fault.get("code") or fault.get("errorType") or "")


def match(job: dict[str, Any], values: list[dict[str, Any]]) -> dict[str, Any] | None:
    message, kind = _words((job.get("fault") or {}).get("message")), fault_type(job).lower()
    found = [value for value in values if _words(value["messageContains"]) in message
             and (value.get("shared") or value.get("teamId") == job.get("teamId"))
             and (not value.get("faultType") or value["faultType"].lower() == kind)
             and (not value.get("application") or value["application"].lower() == str(job.get("application") or "").lower())]
    return max(found, key=lambda value: (bool(value.get("application")), bool(value.get("faultType")), len(value["messageContains"])),
               default=None)


def signature(job: dict[str, Any]) -> str:
    return _VARIABLE.sub("…", " ".join(str((job.get("fault") or {}).get("message") or "Job failed").split()))[:300]


def for_job(request: Request, job: dict[str, Any]) -> dict[str, Any] | None:
    return match(job, visible(request))


def _open_jobs(request: Request):
    """(deployment, open failed job, matching known error, key of its kind of failure)"""
    known = visible(request)
    for item in pc.visible_deployments(request):
        for job in failed_jobs.jobs(item["id"]):
            if job.get("status") in failed_jobs.OPEN:
                answer = match(job, known)
                # Two causes can look alike once ids are ignored; keep them apart when they match different entries.
                yield item, job, answer, (signature(job), fault_type(job), (answer or {}).get("id"))


def _group_id(key: tuple) -> str:
    return hashlib.sha256("\n".join(map(str, key)).encode("utf-8", "replace")).hexdigest()[:16]


def failures(request: Request) -> dict[str, Any]:
    groups, total = {}, 0
    for _item, job, answer, key in _open_jobs(request):
        total += 1
        at = str(job.get("receivedAt") or "")
        row = groups.get(key)
        if row is None:
            row = groups[key] = {"id": _group_id(key), "message": key[0],
                                 "faultType": key[1], "example": pc.text((job.get("fault") or {}).get("message") or "Job failed", 500),
                                 "count": 0, "applications": set(), "firstAt": at, "lastAt": at, "known": answer}
        row["count"] += 1
        row["applications"].add(f"{job.get('application')} ({job.get('environment')})")
        row["firstAt"], row["lastAt"] = min(row["firstAt"], at), max(row["lastAt"], at)
    rows = sorted(groups.values(), key=lambda row: (-row["count"], row["message"]))
    return {"openJobs": total, "kinds": len(rows), "explained": sum(row["count"] for row in rows if row["known"]),
            "groups": [{**row, "applications": sorted(row["applications"])} for row in rows[:MAX_GROUPS]]}


def act_on_group(request: Request, group_id: str, action: str, payload: GroupRequest) -> dict[str, Any]:
    """Replay or close every open job of one kind of failure. Each deployment keeps the
    rules and limits of the failed-job inbox; what one refuses does not stop the others."""
    if not oc.can_manage(pc.caller(request)):
        raise HTTPException(403, "Application Viewer access is read-only")
    reason = oc.require_reason(payload.reason)
    selected: dict[str, list[str]] = {}
    names: dict[str, str] = {}
    known = None
    for item, job, answer, key in _open_jobs(request):
        if _group_id(key) != group_id or (payload.seenUntil and str(job.get("receivedAt") or "") > payload.seenUntil):
            continue
        known = answer
        selected.setdefault(item["id"], []).append(job["id"])
        names[item["id"]] = f"{item.get('application')} ({item.get('environment')})"
    if not selected:
        raise HTTPException(404, "These jobs are no longer open. Refresh the page")
    if action == "replay" and (known or {}).get("replay") == "never":
        raise HTTPException(409, f"The known error “{known['title']}” says these jobs must not be replayed")
    total, done, skipped, first_error = sum(map(len, selected.values())), 0, [], None
    for deployment_id, ids in selected.items():
        step = failed_jobs.MAX_BULK if action == "replay" else 500
        # Replays run one after another on the data plane: queue one batch per deployment at a time.
        batches = [ids[:step]] if action == "replay" else [ids[start:start + step] for start in range(0, len(ids), step)]
        try:
            for batch in batches:
                if action == "replay":
                    result = failed_jobs.replay(failed_jobs.ReplayRequest(deploymentId=deployment_id, jobIds=batch, reason=reason), request)
                    done += len(result["queued"])
                    skipped.extend({"application": names[deployment_id], "reason": value["reason"]} for value in result["skipped"])
                else:
                    done += len(failed_jobs.close(failed_jobs.CloseRequest(deploymentId=deployment_id, jobIds=batch, reason=reason,
                                                                            outcome="RESOLVED" if action == "resolve" else "DISCARDED"), request)["updated"])
        except HTTPException as error:
            first_error = first_error or error
            skipped.append({"application": names[deployment_id], "reason": str(error.detail)})
    if not done and first_error is not None:
        raise first_error
    return {"jobs": total, "done": done, "remaining": total - done, "skipped": skipped[:50]}


def _fields(payload: KnownErrorRequest) -> dict[str, Any]:
    fields = {key: value.strip() for key, value in payload.model_dump().items()}
    if len(_words(fields["messageContains"])) < 4 or len(fields["title"]) < 3 or len(fields["fix"]) < 3:
        raise HTTPException(422, "Enter a title, at least 4 characters of the message, and the fix")
    if fields["link"] and (urlsplit(fields["link"]).scheme not in {"http", "https"} or not urlsplit(fields["link"]).hostname):
        raise HTTPException(422, "The link must be an http(s) URL")
    return fields


def register(router: APIRouter) -> None:
    @router.get("/known-errors")
    def list_known(request: Request, q: str = ""):
        words, identity = q.lower().split()[:8], pc.caller(request)
        return [{**value, "canEdit": editable(identity, value)} for value in sorted(visible(request), key=lambda value: value["title"].lower())
                if all(word in " ".join(str(item) for item in value.values()).lower() for word in words)]

    @router.get("/failures")
    def grouped_failures(request: Request):
        return failures(request)

    @router.post("/failures/{group_id}/{action}")
    def group_action(group_id: str, action: Literal["replay", "resolve", "discard"], payload: GroupRequest, request: Request):
        return act_on_group(request, group_id, action, payload)

    @router.post("/known-errors")
    def create(payload: KnownErrorRequest, request: Request):
        identity = pc.caller(request)
        if not oc.can_manage(identity):
            raise HTTPException(403, "Application Viewer access is read-only")
        value = {"id": pc.new_id(), **_fields(payload), "teamId": identity.get("teamId"), "shared": pc.is_technology(identity),
                 "createdAt": pc.stamp(), "createdBy": pc.actor(identity)["name"]}
        with oc.lock():
            values = entries()
            if len(values) >= MAX_ENTRIES:
                raise HTTPException(409, f"At most {MAX_ENTRIES} known errors can be kept. Delete the ones that no longer happen")
            pc.save(STORE_FILE, [*values, value])
        pc.audit("known-error.create", value["id"], value["title"], identity=identity, team_id=value["teamId"])
        return value

    def change(request: Request, entry_id: str, fields: dict[str, Any] | None) -> dict[str, Any]:
        identity = pc.caller(request)
        with oc.lock():
            values = entries()
            value = next((row for row in visible(request, values) if row["id"] == entry_id), None)
            if value is None:
                raise HTTPException(404, "Known error not found")
            if not editable(identity, value):
                raise HTTPException(403, "Only the team that wrote this entry can change it")
            if fields is None:
                values = [row for row in values if row["id"] != entry_id]
            else:
                value.update(fields, updatedAt=pc.stamp(), updatedBy=pc.actor(identity)["name"])
            pc.save(STORE_FILE, values)
        pc.audit("known-error.delete" if fields is None else "known-error.update", entry_id, value["title"], identity=identity,
                 team_id=value.get("teamId"))
        return value

    @router.put("/known-errors/{entry_id}")
    def update(entry_id: str, payload: KnownErrorRequest, request: Request):
        return change(request, entry_id, _fields(payload))

    @router.delete("/known-errors/{entry_id}")
    def delete(entry_id: str, request: Request):
        change(request, entry_id, None)
        return {"deleted": True, "id": entry_id}
