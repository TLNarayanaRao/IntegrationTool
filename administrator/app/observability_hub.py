"""Insight hub: observability and troubleshooting of running integration flows.

``install(app, core)`` is the only hook into ``main``. It registers
``/api/insight/*``:

* ``executions`` - transaction explorer across every visible deployment:
  search by correlation id, application, deployment, Task, status, time
  range and business key (tracked fields, see :mod:`insight_business_keys`)
  (Activity-timing store plus captured failed jobs), and one execution
  with its activity timeline, failed-job record (fault, replays, an optional
  redacted input snapshot) and the log lines carrying its correlation id;
* ``logs`` - centralized log search and live tail over local worker logs and
  agent-reported tails, with level/text/correlation/Task/time filters and an
  audited NDJSON or text download (see :mod:`insight_logs`);
* ``dashboard`` - throughput, error rate and latency per deployment with a
  time series, and a per-Task breakdown;
* ``topology`` and ``endpoints`` - the integration map derived from deployed
  packages, with TCP/TLS reachability checks of the external endpoints (see
  :mod:`insight_topology`);
* ``reports`` - usage and SLA reports as JSON or CSV, and scheduled reports
  (see :mod:`insight_reports`).

Reads follow the caller's team visibility like every other route; changes and
downloads are recorded in the audit ledger. A background loop (every 60 s,
disabled with ``MINA_ADMIN_PRODUCTION_LOOPS=0``) generates due scheduled
reports and, when ``MINA_ADMIN_ENDPOINT_CHECK_INTERVAL_SECONDS`` is set,
checks endpoints of running deployments.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from . import capacity, failed_jobs, insight_logs, insight_reports, insight_topology, notifications, tracking
from . import insight_business_keys
from . import ops_common as oc
from . import prod_common as pc

LOG = logging.getLogger(__name__)
SETTINGS = {"loops": True, "intervalSeconds": 60}
WINDOWS = {"1h": 3600, "6h": 6 * 3600, "24h": 24 * 3600, "7d": 7 * 24 * 3600, "30d": 30 * 24 * 3600}
SERIES_POINTS = 30
MAX_EXECUTION_ROWS = 2000
MIN_RECHECK_SECONDS = 10
_STATE = {"lastEndpointRun": 0.0}


class CheckRequest(BaseModel):
    endpointIds: list[str] = Field(default_factory=list, max_length=insight_topology.MAX_CHECK_BATCH)
    deploymentId: str | None = Field(default=None, max_length=160)


# ------------------------------------------------------------------ helpers

def visible(request: Request, deployment_id: str | None = None, plane_id: str | None = None,
            application: str | None = None) -> list[dict[str, Any]]:
    values = [item for item in pc.visible_deployments(request)
              if (not deployment_id or item["id"] == deployment_id) and (not plane_id or pc.plane_of(item) == plane_id)
              and (not application or item.get("application") == application)]
    if deployment_id and not values:
        raise HTTPException(404, "Deployment not found")
    return values


def optional_time(value: str | None, field: str):
    return pc.require_time(value, field) if value else None


def window_seconds(window: str) -> int:
    if window not in WINDOWS:
        raise HTTPException(422, f"window must be one of {', '.join(WINDOWS)}")
    return WINDOWS[window]


# --------------------------------------------------------------- executions

def _failed_index(deployments: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    output: dict[tuple[str, str], dict[str, Any]] = {}
    recorded = failed_jobs.recorded([item["id"] for item in deployments])
    for item in deployments:
        for job in failed_jobs.jobs(item["id"]) if item["id"] in recorded else ():
            if job.get("correlationId"):
                output[(item["id"], job["correlationId"])] = job  # the newest record of a correlation wins
    return output


def _failed_summary(job: dict[str, Any] | None) -> dict[str, Any] | None:
    if not job:
        return None
    fault = job.get("fault") or {}
    return {"id": job["id"], "status": job.get("status"), "faultMessage": fault.get("message"), "faultCode": fault.get("faultCode") or fault.get("code"),
            "activityId": fault.get("activityId"), "replayable": bool(job.get("sealedInput")) and not job.get("inputTruncated"),
            "replays": len(job.get("replays") or [])}


def execution_search(request: Request, *, correlation: str | None, deployment_id: str | None, application: str | None,
                     task_id: str | None, status: str | None, since, until, limit: int, offset: int,
                     business: tuple[str, str, bool] | None = None) -> dict[str, Any]:
    deployments = {item["id"]: item for item in visible(request, deployment_id, application=application)}
    limit, offset = max(1, min(int(limit), 500)), max(0, int(offset))
    wanted = min(MAX_EXECUTION_ROWS, offset + limit)
    clause, values = "", []
    timing_rows: list[dict[str, Any]] = []
    timing_total = 0
    # Business-key search (tracked fields): only jobs of visible deployments with a matching field.
    # The search returns the newest matches only, so it runs for the requested time range too; the
    # search without a range keeps jobs whose field was recorded just outside it.
    pairs: list[tuple[str, str]] = []
    if business is not None:
        pairs = insight_business_keys.matching_pairs(pc.activity_query, list(deployments), business)
        if since or until:
            pairs = list(dict.fromkeys([*insight_business_keys.matching_pairs(
                pc.activity_query, list(deployments), business, pc.metric_time(since) if since else None,
                pc.metric_time(until) if until else None), *pairs]))
    index = _failed_index(list(deployments.values()))
    if deployments:
        marks = ",".join("?" for _ in deployments)
        clause, values = f"deployment IN ({marks}) AND correlation<>''", list(deployments)
        if business is not None:
            if pairs:
                clause += f" AND (deployment, correlation) IN (VALUES {','.join('(?,?)' for _ in pairs)})"
                values.extend(part for pair in pairs for part in pair)
            else:
                clause += " AND 0"
        if correlation:
            clause += " AND correlation LIKE ? ESCAPE '\\'"
            values.append(tracking.like_prefix(correlation))
        if task_id:
            clause += " AND task=?"
            values.append(task_id)
        if since:
            clause += " AND time>=?"
            values.append(pc.metric_time(since))
        if until:
            clause += " AND time<?"
            values.append(pc.metric_time(until))
        # A job can fail without a failed activity (e.g. a timeout): its failed-job record decides, as in the detail view.
        having = ""
        if status in ("failed", "succeeded"):
            having = ("HAVING " + ("" if status == "failed" else "NOT ") + "(max(failed)=1 OR (deployment, correlation) IN "
                      "(SELECT json_extract(value,'$[0]'), json_extract(value,'$[1]') FROM json_each(?)))")
            values.append(json.dumps(list(index)))
        grouped = f"FROM timings WHERE {clause} GROUP BY deployment, task, correlation {having}"
        total = pc.activity_query(f"SELECT count(*) FROM (SELECT 1 {grouped})", values)
        timing_total = int(total[0][0]) if total else 0
        rows = pc.activity_query(f"SELECT deployment, task, correlation, min(time), max(time), count(*), max(failed), sum(duration) "
                                 f"{grouped} ORDER BY max(time) DESC LIMIT {int(wanted)}", values)
        for deployment, task, correlation_id, first, last, count, failed, duration in rows:
            timing_rows.append({"source": "timing", "deploymentId": deployment, "taskId": task, "correlationId": correlation_id,
                                "firstActivityAt": first, "lastActivityAt": last, "activityCount": count,
                                "status": "FAILED" if failed or (deployment, correlation_id) in index else "SUCCEEDED",
                                "activityTimeMs": round(float(duration or 0), 3)})
    failed_only: list[dict[str, Any]] = []
    matched = set(pairs)
    if status in (None, "", "failed") and index:
        candidates = [job for (deployment, correlation_id), job in index.items()
                      if (not correlation or correlation_id.startswith(correlation)) and (not task_id or job.get("taskId") == task_id)
                      and (not since or (pc.parse_time(job.get("failedAt") or job.get("receivedAt")) or since) >= since)
                      and (not until or (pc.parse_time(job.get("failedAt") or job.get("receivedAt")) or until) < until)
                      and (business is None or (deployment, correlation_id) in matched or insight_business_keys.job_matches(job, business))]
        tracked: set[tuple[str, str]] = set()
        keys = [(job["deploymentId"], job["correlationId"]) for job in candidates]
        for start in range(0, len(keys), 400):
            chunk = keys[start:start + 400]
            condition = " OR ".join("(deployment=? AND correlation=?)" for _ in chunk)
            parameters = [value for pair in chunk for value in pair]
            tracked.update((row[0], row[1]) for row in pc.activity_query(
                f"SELECT DISTINCT deployment, correlation FROM timings WHERE {condition}", parameters))
        for job in candidates:
            if (job["deploymentId"], job["correlationId"]) in tracked:
                continue
            # The format of the timing rows, so both sort together whatever offset a worker reported.
            failed_at = pc.parse_time(job.get("failedAt")) or pc.parse_time(job.get("receivedAt"))
            moment = pc.metric_time(failed_at) if failed_at else None
            failed_only.append({"source": "failed-job", "deploymentId": job["deploymentId"], "taskId": job.get("taskId"),
                                "correlationId": job["correlationId"], "firstActivityAt": moment, "lastActivityAt": moment,
                                "activityCount": 0, "status": "FAILED", "activityTimeMs": job.get("durationMs")})
    merged = sorted(timing_rows + failed_only, key=lambda row: str(row.get("lastActivityAt") or ""), reverse=True)[:MAX_EXECUTION_ROWS]
    page = merged[offset:offset + limit]
    can_manage = oc.can_manage(pc.caller(request))
    for row in page:
        item = deployments.get(row["deploymentId"], {})
        row.update(application=item.get("application"), environment=item.get("environment"), dataPlaneId=pc.plane_of(item),
                   teamId=item.get("teamId"), failedJob=_failed_summary(index.get((row["deploymentId"], row["correlationId"]))),
                   canReplay=can_manage)
    recorded = insight_business_keys.fields_for(pc.activity_query, [(row["deploymentId"], row["correlationId"]) for row in page])
    for row in page:
        pair = (row["deploymentId"], row["correlationId"])
        fields = insight_business_keys.merge(recorded.get(pair, []), insight_business_keys.job_fields(index.get(pair)))
        if fields:
            row["trackedFields"] = fields
    enabled = pc.metrics_enabled_deployments()
    return {"items": page, "total": timing_total + len(failed_only), "offset": offset, "limit": limit,
            "truncated": timing_total + len(failed_only) > MAX_EXECUTION_ROWS, "visibleDeployments": len(deployments),
            "trackedDeployments": len(set(deployments) & enabled)}


def execution_detail(request: Request, deployment_id: str, correlation: str, include_input: bool) -> dict[str, Any]:
    item = oc.visible_deployment(request, deployment_id)
    events = tracking.timeline(deployment_id, correlation)
    jobs = [job for job in failed_jobs.jobs(deployment_id) if job.get("correlationId") == correlation]
    logs = insight_logs.search([item], correlation_id=correlation, limit=200)
    if not events and not jobs and not logs["entries"]:
        raise HTTPException(404, "Nothing is recorded for this correlation id")
    identity = pc.caller(request)
    output_jobs = []
    for job in jobs[-10:]:
        value = failed_jobs.summary_view(job)
        if include_input and job.get("sealedInput"):
            snapshot = oc.unseal(job["sealedInput"])
            value["inputSnapshot"] = insight_logs.redact_value(snapshot)
            pc.audit("failed-job.view", deployment_id, f"{job['id']} (redacted snapshot)", identity=identity, team_id=item.get("teamId"))
        output_jobs.append(value)
    failed = any(event["failed"] for event in events) or bool(jobs)
    tracked_fields = insight_business_keys.merge(
        insight_business_keys.fields_for(pc.activity_query, [(deployment_id, correlation)]).get((deployment_id, correlation), []),
        *(insight_business_keys.job_fields(job) for job in jobs[-10:]))
    return {"trackedFields": tracked_fields,
            "deploymentId": deployment_id, "application": item.get("application"), "environment": item.get("environment"),
            "dataPlaneId": pc.plane_of(item), "correlationId": correlation, "status": "FAILED" if failed else "SUCCEEDED",
            "firstActivityAt": events[0]["time"] if events else None, "lastActivityAt": events[-1]["time"] if events else None,
            "activityTimeMs": round(sum(float(event["durationMs"] or 0) for event in events), 3),
            "activities": events, "failedJobs": output_jobs, "logs": logs["entries"], "canReplay": oc.can_manage(identity),
            "metricsEnabled": pc.metrics_enabled(deployment_id)}


# ---------------------------------------------------------------- dashboard

def series_starts(since, seconds: int) -> list[str]:
    bucket = max(60, seconds // SERIES_POINTS)
    return [(since + timedelta(seconds=position * bucket)).isoformat() for position in range(max(1, seconds // bucket))]


def series(rows: list[tuple], since, seconds: int, starts: list[str] | None = None) -> list[dict[str, Any]]:
    bucket = max(60, seconds // SERIES_POINTS)
    starts = starts or series_starts(since, seconds)
    groups: dict[int, list[tuple]] = {}
    for row in rows:
        moment = pc.parse_time(row[1])
        if moment is not None:
            groups.setdefault(int((moment - since).total_seconds() // bucket), []).append(row)
    output = []
    for position, start in enumerate(starts):
        values = groups.get(position)
        if not values:
            output.append({"start": start, "jobs": 0, "failed": 0, "perMinute": 0.0, "avgMs": None, "p95Ms": None})
            continue
        durations = sorted(float(row[2] or 0) for row in values)
        output.append({"start": start, "jobs": len(values),
                       "failed": sum(int(row[3] or 0) for row in values),
                       "perMinute": round(len(values) * 60 / bucket, 3),
                       "avgMs": round(sum(durations) / len(durations), 3) if durations else None,
                       "p95Ms": pc.percentile(durations, .95)})
    return output


def task_breakdown(deployment_id: str, since) -> list[dict[str, Any]]:
    rows = pc.activity_query(
        "SELECT task, sum(duration), max(failed) FROM timings WHERE deployment=? AND time>=? "
        f"GROUP BY task, CASE WHEN correlation='' THEN 'id:' || id ELSE correlation END LIMIT {capacity.MAX_JOB_ROWS}",
        [deployment_id, pc.metric_time(since)])
    groups: dict[str, list[tuple]] = {}
    for task, duration, failed in rows:
        groups.setdefault(str(task), []).append((float(duration or 0), int(failed or 0)))
    output = []
    for task, values in groups.items():
        durations = sorted(value[0] for value in values)
        failed = sum(value[1] for value in values)
        output.append({"taskId": task, "jobs": len(values), "failed": failed, "errorRatePercent": round(failed * 100 / len(values), 3),
                       "p50Ms": pc.percentile(durations, .5), "p95Ms": pc.percentile(durations, .95), "maxMs": round(durations[-1], 3)})
    return sorted(output, key=lambda value: value["jobs"], reverse=True)[:100]


def dashboard(request: Request, window: str, deployment_id: str | None, application: str | None) -> dict[str, Any]:
    seconds = window_seconds(window)
    since = pc.window_since(seconds)
    deployments = visible(request, deployment_id, application=application)
    rows = capacity.job_rows([item["id"] for item in deployments], since)
    complete = len(rows) < capacity.MAX_JOB_ROWS
    by_deployment: dict[str, list[tuple]] = {}
    for row in rows:
        by_deployment.setdefault(row[0], []).append(row)
    enabled = pc.metrics_enabled_deployments() if deployments else set()
    open_failed = capacity.open_failed_jobs(deployments)
    output = []
    starts = series_starts(since, seconds)
    if complete:
        job_totals, total = capacity.totals_by_deployment(by_deployment, True, [item["id"] for item in deployments], since), capacity.summarize(rows)
    else:
        job_totals, total = capacity.counted_totals([item["id"] for item in deployments], since)
    for item in deployments:
        values = by_deployment.get(item["id"], [])
        summary = job_totals[item["id"]]
        output.append({"id": item["id"], "application": item.get("application"), "environment": item.get("environment"),
                       "dataPlaneId": pc.plane_of(item), "state": item.get("state"), "health": (item.get("healthReport") or {}).get("status"),
                       "metricsEnabled": item["id"] in enabled, "openFailedJobs": open_failed.get(item["id"], 0),
                       "jobs": summary, "perMinute": round(summary["jobs"] * 60 / seconds, 3),
                       "series": series(values, since, seconds, starts)})
    return {"window": window, "since": since.isoformat(), "time": pc.stamp(), "totals": {**total, "perMinute": round(total["jobs"] * 60 / seconds, 3)},
            "series": series(rows, since, seconds), "seriesTruncated": not complete, "deployments": output,
            "tasks": task_breakdown(deployment_id, since) if deployment_id else None,
            "metricsEnabled": len(set(item["id"] for item in deployments) & enabled), "visibleDeployments": len(deployments)}


# ---------------------------------------------------------------- endpoints

def endpoint_view(request: Request, deployment_id: str | None) -> dict[str, Any]:
    deployments = visible(request, deployment_id)
    model = insight_topology.topology(deployments)
    checks = insight_topology.load_checks()
    for endpoint in model["endpoints"]:
        endpoint["history"] = (checks.get(endpoint["id"]) or {}).get("history") or []
        endpoint["applications"] = sorted({value["application"] for value in model["deployments"] if value["id"] in endpoint["deployments"]})
    statuses: dict[str, int] = {}
    for endpoint in model["endpoints"]:
        statuses[endpoint["status"]] = statuses.get(endpoint["status"], 0) + 1
    return {"time": model["time"], "endpoints": model["endpoints"], "byStatus": statuses,
            "intervalSeconds": insight_topology.SETTINGS.get("intervalSeconds", 0),
            "canCheck": oc.can_manage(pc.caller(request)), "timeoutSeconds": insight_topology.SETTINGS["timeoutSeconds"]}


def check_endpoints(request: Request, payload: CheckRequest) -> dict[str, Any]:
    identity = pc.caller(request)
    if not oc.can_manage(identity):
        raise HTTPException(403, "Application Viewer access is read-only")
    deployments = visible(request, payload.deploymentId)
    if payload.deploymentId:
        pc.core().require_application_write(request, deployments[0])
    owners = insight_topology.endpoint_owners(deployments)
    wanted = list(dict.fromkeys(payload.endpointIds)) or list(owners)
    unknown = [value for value in wanted if value not in owners]
    if unknown:
        raise HTTPException(404, f"Endpoints not found: {', '.join(unknown[:5])}")
    stored = insight_topology.load_checks()
    targets, recent = {}, {}
    for identifier in wanted[:insight_topology.MAX_CHECK_BATCH]:
        last = (stored.get(identifier) or {}).get("last") or {}
        age = pc.age_seconds(last.get("checkedAt"))
        if age is not None and age < MIN_RECHECK_SECONDS:
            recent[identifier] = last  # protects external systems from rapid repeated clicks
        elif owners[identifier].get("port"):
            targets[identifier] = owners[identifier]
    results = insight_topology.run_checks(targets, pc.is_technology(identity)) if targets else {}
    teams = {item.get("teamId", pc.core().TECHNOLOGY_TEAM_ID) for item in deployments}
    if results:
        down = sum(1 for value in results.values() if value["status"] != "UP")
        pc.audit("insight.endpoint.check", payload.deploymentId or "endpoints",
                 f"{len(results)} endpoint(s) checked, {down} not up: " + ", ".join(owners[key]["key"] for key in list(results)[:10]),
                 identity=identity, team_id=next(iter(teams)) if len(teams) == 1 else None)
    return {"results": {**recent, **results}, "checked": len(results), "skippedRecent": len(recent),
            "skippedNoPort": len([value for value in wanted if value not in targets and value not in recent]),
            "truncated": len(wanted) > insight_topology.MAX_CHECK_BATCH}


# ------------------------------------------------------------------- reports

def _schedule_visible(request: Request, value: dict[str, Any]) -> bool:
    teams = pc.caller_teams(request)
    return teams is None or (not value.get("technology") and value.get("teamId") in teams)


def _validate_schedule(payload: insight_reports.ScheduleRequest, request: Request, identity: dict[str, Any]) -> dict[str, Any]:
    if not oc.can_manage(identity):
        raise HTTPException(403, "Application Viewer access is read-only")
    if not pc.text(payload.name, 120):
        raise HTTPException(422, "A name is required")
    allowed = {item["id"] for item in pc.visible_deployments(request)}
    unknown = [value for value in payload.deploymentIds if value not in allowed]
    if unknown:
        raise HTTPException(404, f"Deployments not found: {', '.join(unknown[:5])}")
    if payload.channelIds:
        if not pc.is_technology(identity):
            raise HTTPException(403, "Only the Technology Team can send reports to notification channels")
        known = {value.get("id") for value in notifications.channels()}
        missing = [value for value in payload.channelIds if value not in known]
        if missing:
            raise HTTPException(404, f"Notification channels not found: {', '.join(missing[:5])}")
    return payload.model_dump()


def register(router: APIRouter) -> None:
    @router.get("/overview")
    def overview(request: Request):
        deployments = visible(request)
        ids = {item["id"] for item in deployments}
        since = pc.window_since(24 * 3600)
        rows = capacity.job_rows(sorted(ids), since)
        summary = capacity.totals(rows, len(rows) < capacity.MAX_JOB_ROWS, sorted(ids), since)
        checks = insight_topology.load_checks()
        identity = pc.caller(request)
        if not pc.is_technology(identity):  # the stored checks cover every team's endpoints
            own = insight_topology.endpoint_owners(deployments)
            checks = {key: value for key, value in checks.items() if key in own}
        reports = [value for value in insight_reports.stored_reports() if _schedule_visible(request, value)]
        return {"time": pc.stamp(), "deployments": len(deployments), "metricsEnabled": len(ids & pc.metrics_enabled_deployments()),
                "jobs24h": summary["jobs"], "failed24h": summary["failed"], "errorRatePercent24h": summary["errorRatePercent"],
                "p95Ms24h": summary["p95Ms"], "openFailedJobs": sum(capacity.open_failed_jobs(deployments).values()),
                "endpointsDown": sum(1 for value in checks.values() if (value.get("last") or {}).get("status") in {"DOWN", "DEGRADED"}),
                "endpointsChecked": len(checks) if pc.is_technology(identity) else None,
                "reports": len(reports), "canManage": oc.can_manage(identity), "technology": pc.is_technology(identity)}

    # executions
    @router.get("/executions")
    def executions(request: Request, correlationId: str | None = None, deploymentId: str | None = None, application: str | None = None,
                   taskId: str | None = None, status: str | None = None, since: str | None = None, until: str | None = None,
                   limit: int = 50, offset: int = 0, key: str | None = None, value: str | None = None):
        if status not in (None, "", "failed", "succeeded"):
            raise HTTPException(422, "status must be failed or succeeded")
        if correlationId is not None and len(correlationId) > 250:
            raise HTTPException(422, "correlationId is too long")
        try:  # business key (tracked field) search: ?key=orderNumber&value=SO-1001 (value* for a prefix)
            business = insight_business_keys.query_terms(key, value)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return execution_search(request, correlation=(correlationId or "").strip() or None, deployment_id=deploymentId,
                                application=application, task_id=taskId or None, status=status or None,
                                since=optional_time(since, "since"), until=optional_time(until, "until"), limit=limit, offset=offset,
                                business=business)

    @router.get("/executions/{deployment_id}")
    def execution(deployment_id: str, correlationId: str, request: Request, includeInput: bool = False):
        if not correlationId or len(correlationId) > 250:
            raise HTTPException(422, "correlationId is required (at most 250 characters)")
        return execution_detail(request, deployment_id, correlationId, includeInput)

    # logs
    def log_query(request, deploymentId, dataPlaneId, application, instanceId, level, q, correlationId, taskId, since, until, limit):
        if level and level.upper() not in insight_logs.LEVELS:
            raise HTTPException(422, "Unknown log level")
        deployments = visible(request, deploymentId, dataPlaneId, application)
        return insight_logs.search(deployments, level=level, q=q, correlation_id=correlationId, task_id=taskId, instance_id=instanceId,
                                   since=optional_time(since, "since"), until=optional_time(until, "until"), limit=limit)

    @router.get("/logs")
    def logs(request: Request, deploymentId: str | None = None, dataPlaneId: str | None = None, application: str | None = None,
             instanceId: str | None = None, level: str | None = None, q: str | None = None, correlationId: str | None = None,
             taskId: str | None = None, since: str | None = None, until: str | None = None, limit: int = 200):
        result = log_query(request, deploymentId, dataPlaneId, application, instanceId, level, q, correlationId, taskId, since, until,
                           min(max(limit, 1), insight_logs.MAX_RESULTS))
        for entry in result["entries"]:
            entry.pop("ordinal", None)
        return result

    @router.get("/logs/export")
    def export_logs(request: Request, format: str = "ndjson", deploymentId: str | None = None, dataPlaneId: str | None = None,
                    application: str | None = None, instanceId: str | None = None, level: str | None = None, q: str | None = None,
                    correlationId: str | None = None, taskId: str | None = None, since: str | None = None, until: str | None = None,
                    limit: int = insight_logs.MAX_EXPORT):
        if format not in ("ndjson", "txt"):
            raise HTTPException(422, "format must be ndjson or txt")
        result = log_query(request, deploymentId, dataPlaneId, application, instanceId, level, q, correlationId, taskId, since, until,
                           min(max(limit, 1), insight_logs.MAX_EXPORT))
        identity = pc.caller(request)
        pc.audit("insight.logs.export", deploymentId or "logs", f"{len(result['entries'])} line(s) as {format}"
                 + (f", level>={level}" if level else "") + (f", text '{(q or '')[:60]}'" if q else ""), identity=identity)
        name = f"mina-logs-{pc.utcnow().strftime('%Y%m%dT%H%M%SZ')}.{'ndjson' if format == 'ndjson' else 'log'}"
        return StreamingResponse(insight_logs.export_lines(result["entries"], format),
                                 media_type="application/x-ndjson" if format == "ndjson" else "text/plain; charset=utf-8",
                                 headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})

    # dashboards
    @router.get("/dashboard")
    def get_dashboard(request: Request, window: str = "24h", deploymentId: str | None = None, application: str | None = None):
        return pc.core().plain_json(dashboard(request, window, deploymentId, application))

    # topology and endpoints
    @router.get("/topology")
    def get_topology(request: Request, deploymentId: str | None = None, dataPlaneId: str | None = None):
        return insight_topology.topology(visible(request, deploymentId, dataPlaneId))

    @router.get("/endpoints")
    def get_endpoints(request: Request, deploymentId: str | None = None):
        return endpoint_view(request, deploymentId)

    @router.post("/endpoints/check")
    def post_check(payload: CheckRequest, request: Request):
        return check_endpoints(request, payload)

    # reports
    @router.get("/reports/usage")
    def usage_report(request: Request, since: str | None = None, until: str | None = None, format: str = "json",
                     deploymentId: str | None = None, application: str | None = None):
        if format not in ("json", "csv"):
            raise HTTPException(422, "format must be json or csv")
        end = optional_time(until, "until") or pc.utcnow()
        try:
            start = optional_time(since, "since") or end - timedelta(days=1)
        except OverflowError:
            raise HTTPException(422, "until is too early") from None
        report = insight_reports.build(visible(request, deploymentId, application=application), start, end)
        if format == "json":
            return report
        pc.audit("insight.report.export", deploymentId or "usage", f"CSV {report['since']} – {report['until']}", identity=pc.caller(request))
        return Response(insight_reports.to_csv(report), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="mina-usage-{start.strftime("%Y%m%d")}-{end.strftime("%Y%m%d")}.csv"',
                                 "Cache-Control": "no-store"})

    @router.get("/reports")
    def list_reports(request: Request, limit: int = 100):
        values = [value for value in insight_reports.stored_reports() if _schedule_visible(request, value)]
        return list(reversed(values))[:max(1, min(limit, insight_reports.MAX_STORED))]

    @router.get("/reports/{report_id}/download")
    def download_report(report_id: str, request: Request):
        entry = next((value for value in insight_reports.stored_reports() if value.get("id") == report_id and _schedule_visible(request, value)), None)
        if entry is None:
            raise HTTPException(404, "Report not found")
        path = pc.data_path(f"{insight_reports.REPORT_DIR}/{pc.checked_id(report_id, 'report id')}.csv")
        if not path.is_file():
            raise HTTPException(404, "The report file is no longer stored")
        return Response(path.read_bytes(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="mina-report-{entry["generatedAt"][:10]}-{report_id[:8]}.csv"',
                                 "Cache-Control": "no-store"})

    @router.get("/report-schedules")
    def list_schedules(request: Request):
        return [value for value in insight_reports.schedules() if _schedule_visible(request, value)]

    @router.post("/report-schedules")
    def create_schedule(payload: insight_reports.ScheduleRequest, request: Request):
        identity = pc.caller(request)
        values = _validate_schedule(payload, request, identity)
        value = {"id": pc.new_id(), **values, "teamId": identity.get("teamId"), "technology": pc.is_technology(identity),
                 "createdBy": pc.actor(identity)["name"], "createdAt": pc.utcnow().isoformat()}
        value["nextRunAt"] = insight_reports.next_run(value, pc.utcnow()).isoformat()
        with pc.core().STATE_LOCK:
            stored = insight_reports.schedules()
            if len(stored) >= insight_reports.MAX_SCHEDULES:
                raise HTTPException(409, f"At most {insight_reports.MAX_SCHEDULES} report schedules can be defined")
            stored.append(value)
            pc.save(insight_reports.SCHEDULES_FILE, stored)
        pc.audit("insight.report-schedule.create", value["id"], f"{value['name']} ({value['frequency']} {value['hourUtc']:02d}:00 UTC)",
                 identity=identity)
        return value

    @router.put("/report-schedules/{schedule_id}")
    def update_schedule(schedule_id: str, payload: insight_reports.ScheduleRequest, request: Request):
        identity = pc.caller(request)
        values = _validate_schedule(payload, request, identity)
        with pc.core().STATE_LOCK:
            stored = insight_reports.schedules()
            value = next((entry for entry in stored if entry.get("id") == schedule_id and _schedule_visible(request, entry)), None)
            if value is None:
                raise HTTPException(404, "Report schedule not found")
            value.update(values, updatedBy=pc.actor(identity)["name"], updatedAt=pc.utcnow().isoformat())
            value["nextRunAt"] = insight_reports.next_run(value, pc.utcnow()).isoformat()
            pc.save(insight_reports.SCHEDULES_FILE, stored)
        pc.audit("insight.report-schedule.update", schedule_id, value["name"], identity=identity)
        return value

    @router.delete("/report-schedules/{schedule_id}")
    def delete_schedule(schedule_id: str, request: Request):
        identity = pc.caller(request)
        if not oc.can_manage(identity):
            raise HTTPException(403, "Application Viewer access is read-only")
        with pc.core().STATE_LOCK:
            stored = insight_reports.schedules()
            value = next((entry for entry in stored if entry.get("id") == schedule_id and _schedule_visible(request, entry)), None)
            if value is None:
                raise HTTPException(404, "Report schedule not found")
            pc.save(insight_reports.SCHEDULES_FILE, [entry for entry in stored if entry.get("id") != schedule_id])
        pc.audit("insight.report-schedule.delete", schedule_id, value.get("name", ""), identity=identity)
        return {"deleted": True, "id": schedule_id}

    @router.post("/report-schedules/{schedule_id}/run")
    def run_schedule(schedule_id: str, request: Request):
        identity = pc.caller(request)
        if not oc.can_manage(identity):
            raise HTTPException(403, "Application Viewer access is read-only")
        value = next((entry for entry in insight_reports.schedules() if entry.get("id") == schedule_id and _schedule_visible(request, entry)), None)
        if value is None:
            raise HTTPException(404, "Report schedule not found")
        return insight_reports.generate(value, trigger="manual", by=pc.actor(identity)["name"])

    @router.post("/tick")
    def tick_now(request: Request):
        """Run the Insight hub loop once now (Technology Team)."""
        pc.require_technology(request)
        return tick(force_endpoints=False)


# --------------------------------------------------------------------- loop

def tick(force_endpoints: bool = False) -> dict[str, Any]:
    reports = insight_reports.tick()
    checked = 0
    interval = int(insight_topology.SETTINGS.get("intervalSeconds") or 0)
    if interval > 0 and (force_endpoints or time.monotonic() - _STATE["lastEndpointRun"] >= interval):
        _STATE["lastEndpointRun"] = time.monotonic()
        checked = insight_topology.background_checks()
    return {"reports": reports, "endpointsChecked": checked}


async def loop() -> None:
    while True:
        await asyncio.sleep(SETTINGS["intervalSeconds"])
        try:
            await asyncio.to_thread(tick)
        except Exception:
            LOG.exception("Insight hub loop failed")


def install(app: FastAPI, core: Any) -> None:
    pc.bind(core)
    SETTINGS["loops"] = core.env_value("MINA_ADMIN_PRODUCTION_LOOPS", "1").strip() != "0"
    insight_topology.SETTINGS["intervalSeconds"] = pc.env_int("MINA_ADMIN_ENDPOINT_CHECK_INTERVAL_SECONDS", 0, 0)
    if 0 < insight_topology.SETTINGS["intervalSeconds"] < 60:
        insight_topology.SETTINGS["intervalSeconds"] = 60
    try:
        timeout = float(core.env_value("MINA_ADMIN_ENDPOINT_CHECK_TIMEOUT_SECONDS", "3") or 3)
    except ValueError:
        timeout = 3.0
    insight_topology.SETTINGS["timeoutSeconds"] = min(30.0, max(0.5, timeout))
    router = APIRouter(prefix="/api/insight", tags=["insight"])
    register(router)
    app.include_router(router)

    async def start() -> None:
        if SETTINGS["loops"]:
            app.state.insight_task = asyncio.create_task(loop())

    async def stop() -> None:
        task = getattr(app.state, "insight_task", None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            app.state.insight_task = None

    app.router.on_startup.append(start)
    app.router.on_shutdown.append(stop)
