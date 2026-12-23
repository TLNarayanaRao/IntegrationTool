"""Known errors: what a failure means and how to fix it, matched to failed jobs.

Open failed jobs are grouped by the kind of failure (numbers, ids and quoted
values in the message are ignored), so 500 failures with one cause are one row.
A known error is matched by text in the failure message and, optionally, by
fault type and application. The most specific match wins.

The Technology Team's entries are shared with every team; a delivery team's own
entries are seen by that team only. Nothing here changes or replays a job.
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


def failures(request: Request) -> dict[str, Any]:
    known, groups, total = visible(request), {}, 0
    for item in pc.visible_deployments(request):
        for job in failed_jobs.jobs(item["id"]):
            if job.get("status") not in failed_jobs.OPEN:
                continue
            total += 1
            answer = match(job, known)
            # Two causes can look alike once ids are ignored; keep them apart when they match different entries.
            key = (signature(job), fault_type(job), (answer or {}).get("id"))
            at = str(job.get("receivedAt") or "")
            row = groups.get(key)
            if row is None:
                row = groups[key] = {"id": hashlib.sha256("\n".join(map(str, key)).encode()).hexdigest()[:16], "message": key[0],
                                     "faultType": key[1], "example": pc.text((job.get("fault") or {}).get("message") or "Job failed", 500),
                                     "count": 0, "applications": set(), "firstAt": at, "lastAt": at, "known": answer}
            row["count"] += 1
            row["applications"].add(f"{job.get('application')} ({job.get('environment')})")
            row["firstAt"], row["lastAt"] = min(row["firstAt"], at), max(row["lastAt"], at)
    rows = sorted(groups.values(), key=lambda row: (-row["count"], row["message"]))
    return {"openJobs": total, "kinds": len(rows), "explained": sum(row["count"] for row in rows if row["known"]),
            "groups": [{**row, "applications": sorted(row["applications"])} for row in rows[:MAX_GROUPS]]}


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
