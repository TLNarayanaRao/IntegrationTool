"""Who did what, which applications nobody uses, and labels to group applications.

* ``/activity`` (and ``/activity.csv``) - the audit trail of the caller's own teams with
  filters. The audit ledger (audit_ledger.py) is for the Technology Team only, so a
  delivery team could not see who stopped its application.
* ``/unused`` (and ``/unused.csv``) - deployments that did not run, or ran without one
  job, for a number of days, and removed ones whose record is still kept.
* ``/labels`` - short labels on applications ("payments", "nightly") to filter and select
  by. They are kept beside the deployments, so no lifecycle action can lose them.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import timedelta
from typing import Any, Iterable

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import logbook
from . import prod_common as pc
from .audit_ledger import matches, spreadsheet_safe

LABELS_FILE = "application-labels.json"
LABEL = re.compile(r"[^\W_][\w .:/-]{0,39}")
MAX_LABELS = 10
MAX_ROWS = 1000


class LabelsRequest(BaseModel):
    labels: list[str] = Field(default_factory=list, max_length=50)


def csv_response(name: str, headers: Iterable[str], rows: Iterable[Iterable[Any]]) -> Response:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(headers)
    writer.writerows([spreadsheet_safe(value) for value in row] for row in rows)
    return Response(buffer.getvalue().encode("utf-8", "replace"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


# ------------------------------------------------------------------ activity

def activity(request: Request, filters: dict[str, Any]) -> list[dict[str, Any]]:
    """Audit events the caller may see, newest first, with the application behind a deployment id."""
    core, teams = pc.core(), pc.caller_teams(request)
    names = {item["id"]: f"{item.get('application')} ({item.get('environment')})"
             for item in core.read_json(core.DEPLOYMENTS_FILE, [])}
    wanted = str(filters.pop("target", None) or "").lower()
    output = []
    for event in reversed(core.read_json(core.AUDIT_FILE, [])):
        if teams is not None and event.get("teamId") not in teams:
            continue
        if not matches({"event": event, "time": event.get("time")}, filters):
            continue
        name = names.get(event.get("target"))
        if wanted and wanted not in f"{event.get('target') or ''} {name or ''}".lower():
            continue
        output.append({**{key: event.get(key) for key in ("id", "time", "actor", "teamId", "action", "target", "outcome", "detail")},
                       "targetName": name})
    return output


# -------------------------------------------------------------------- unused

def unused(request: Request, days: int) -> dict[str, Any]:
    core = pc.core()
    # Older timings are deleted, so silence can only be proven inside the retention time.
    job_days = min(days, int(core.ACTIVITY_METRICS_RETENTION_DAYS))
    cutoff, job_cutoff = pc.utcnow() - timedelta(days=days), pc.utcnow() - timedelta(days=job_days)
    deployments = core.visible_assets(request, core.read_json(core.DEPLOYMENTS_FILE, []))
    since = pc.metric_time(job_cutoff)
    watched = {str(row[0]): pc.parse_time(row[1]) for row in pc.activity_query(
        "SELECT deployment, max(started) FROM collection WHERE stopped IS NULL GROUP BY deployment", [])}
    busy = {str(row[0]) for row in pc.activity_query("SELECT DISTINCT deployment FROM timings WHERE time>=?", [since])}
    known, rows = logbook.owners(), []
    for item in deployments:
        state = item.get("state")
        moment = pc.parse_time(item.get("updatedAt") or item.get("createdAt"))
        if state == "RUNNING":
            started = watched.get(item["id"])
            if started is None or started > job_cutoff or item["id"] in busy:
                continue
            # updatedAt moves with every agent report; the last recorded job tells how long it is quiet.
            last = pc.activity_query("SELECT max(time) FROM timings WHERE deployment=?", [item["id"]])
            moment = pc.parse_time(last[0][0] if last else None) or started
            reason, detail = "no-jobs", f"Runs, but no job in the last {job_days} days"
        elif moment is None or moment > cutoff:
            continue
        elif state == "UNDEPLOYED":
            reason, detail = "removed", "Undeployed; only the record is left"
        else:
            reason, detail = "not-running", f"{state or 'UNKNOWN'} without a change"
        owner = logbook.owner_of(str(item.get("application")), item.get("teamId", core.TECHNOLOGY_TEAM_ID), known) or {}
        rows.append({"deploymentId": item["id"], "application": item.get("application"), "environment": item.get("environment"),
                     "teamId": item.get("teamId", core.TECHNOLOGY_TEAM_ID), "dataPlaneId": pc.plane_of(item),
                     "packageId": item.get("packageId"), "state": state, "reason": reason, "detail": detail,
                     "instances": int(item.get("desiredInstances") or 1), "since": pc.stamp(moment) if moment else None,
                     "idleDays": (pc.utcnow() - moment).days if moment else None, "owner": owner.get("owner", "")})
    rows.sort(key=lambda row: -(row["idleDays"] or 0))
    unwatched = sum(1 for item in deployments if item.get("state") == "RUNNING" and item["id"] not in watched)
    return {"days": days, "jobDays": job_days, "items": rows, "total": len(rows), "notMeasured": unwatched}


# -------------------------------------------------------------------- labels

def labels() -> dict[str, list[str]]:
    return pc.load(LABELS_FILE, {})


def with_labels(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """main.list_deployments: the labels of each deployment."""
    stored = labels()
    return [{**item, "labels": stored.get(item.get("id")) or []} for item in items]


def clean(values: list[str]) -> list[str]:
    output: dict[str, str] = {}
    for value in values:
        text = " ".join(str(value).split())
        if not text:
            continue
        if not LABEL.fullmatch(text):
            raise HTTPException(422, f"Invalid label {text[:40]!r}: use at most 40 letters, digits, spaces and . : / - _")
        output.setdefault(text.casefold(), text)
    if len(output) > MAX_LABELS:
        raise HTTPException(422, f"An application can have at most {MAX_LABELS} labels")
    return sorted(output.values(), key=str.casefold)


def register(router: APIRouter) -> None:
    def selected(action, actor, target, outcome, teamId, since, until) -> dict[str, Any]:
        return {"action": action, "actor": actor, "target": target, "outcome": outcome, "teamId": teamId,
                "since": pc.require_time(since, "since") if since else None,
                "until": pc.require_time(until, "until") if until else None}

    def checked_days(days: int) -> int:
        if not 1 <= days <= 3650:
            raise HTTPException(422, "days must be between 1 and 3650")
        return days

    @router.get("/activity")
    def list_activity(request: Request, action: str | None = None, actor: str | None = None, target: str | None = None,
                      outcome: str | None = None, teamId: str | None = None, since: str | None = None, until: str | None = None,
                      limit: int = 100, offset: int = 0):
        rows = activity(request, selected(action, actor, target, outcome, teamId, since, until))
        limit, offset = max(1, min(limit, MAX_ROWS)), max(0, offset)
        return {"items": rows[offset:offset + limit], "total": len(rows), "limit": limit, "offset": offset}

    @router.get("/activity.csv")
    def activity_csv(request: Request, action: str | None = None, actor: str | None = None, target: str | None = None,
                     outcome: str | None = None, teamId: str | None = None, since: str | None = None, until: str | None = None):
        rows = activity(request, selected(action, actor, target, outcome, teamId, since, until))
        pc.audit("activity.export", "activity", f"{len(rows)} event(s)", identity=pc.caller(request))
        keys = ("time", "actor", "teamId", "action", "target", "targetName", "outcome", "detail")
        return csv_response("mina-activity.csv", keys, ([row[key] for key in keys] for row in rows))

    @router.get("/unused")
    def list_unused(request: Request, days: int = 30):
        with pc.batch():
            result = unused(request, checked_days(days))
        return {**result, "items": result["items"][:MAX_ROWS]}

    @router.get("/unused.csv")
    def unused_csv(request: Request, days: int = 30):
        with pc.batch():
            rows = unused(request, checked_days(days))["items"]
        keys = ("application", "environment", "teamId", "dataPlaneId", "packageId", "state", "reason", "since", "idleDays", "instances",
                "owner", "deploymentId")
        return csv_response("mina-unused-applications.csv", keys, ([row[key] for key in keys] for row in rows))

    @router.get("/labels")
    def list_labels(request: Request):
        stored = labels()
        own = {item["id"]: stored[item["id"]] for item in pc.visible_deployments(request) if stored.get(item["id"])}
        counts: dict[str, int] = {}
        for values in own.values():
            for value in values:
                counts[value] = counts.get(value, 0) + 1
        return {"labels": [{"label": key, "applications": counts[key]} for key in sorted(counts, key=str.casefold)], "deployments": own}

    @router.put("/labels/{deployment_id}")
    def put_labels(deployment_id: str, payload: LabelsRequest, request: Request):
        core, values = pc.core(), clean(payload.labels)
        with core.STATE_LOCK:
            deployments = core.read_json(core.DEPLOYMENTS_FILE, [])
            item = next((value for value in deployments if value.get("id") == deployment_id), None)
            if item is None:
                raise HTTPException(404, "Deployment not found")
            core.require_application_write(request, item)
            live = {value.get("id") for value in deployments}
            stored = {key: value for key, value in labels().items() if key in live}  # deleted deployments go
            before = stored.pop(deployment_id, [])
            if values:
                stored[deployment_id] = values
            if values != before:
                pc.save(LABELS_FILE, stored)
        if values != before:
            pc.audit("application.labels", deployment_id, f"{', '.join(before) or 'none'} -> {', '.join(values) or 'none'}",
                     identity=pc.caller(request), team_id=item.get("teamId", core.TECHNOLOGY_TEAM_ID))
        return {"deploymentId": deployment_id, "labels": values}
