"""Capacity and health dashboard per Data Plane.

For every machine: current CPU, memory, disk and process count, a trend from
the heartbeat history (``telemetry-history.json``), worker slots, and the
job picture of its deployments for a window: jobs, failures, job latency
p50/p95/p99 (a job is the activities sharing one correlation id in the
Activity-timing store; enable Activity timing on a deployment to measure it),
an hourly trend, and the queue picture (jobs in flight and waiting intake
from the engines, open failed jobs, pending runtime commands).

Host metrics are Technology Team only; delivery teams see the job picture of
their own deployments.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from . import failed_jobs
from . import ops_common as oc
from . import prod_common as pc
from . import runtime_commands

WINDOWS = {"15m": 900, "1h": 3600, "6h": 6 * 3600, "24h": 24 * 3600, "7d": 7 * 24 * 3600}
MAX_JOB_ROWS = 200_000
TREND_POINTS = 60


def _job_source(deployment_ids: list[str], since, until=None) -> tuple[str, list]:
    marks = ",".join("?" for _ in deployment_ids)
    clause, values = f"deployment IN ({marks}) AND time>=?", [*deployment_ids, pc.metric_time(since)]
    if until is not None:
        clause += " AND time<?"
        values.append(pc.metric_time(until))
    # Activities without a correlation id count as one job each (as in the SLO module).
    return (f"SELECT deployment, min(time) AS first, sum(duration) AS value, max(failed) AS failed FROM timings WHERE {clause} "
            f"GROUP BY deployment, CASE WHEN correlation='' THEN 'id:' || id ELSE correlation END"), values


def job_rows(deployment_ids: list[str], since, until=None) -> list[tuple]:
    """(deployment, first time, summed duration ms, failed) per job in the window, at most MAX_JOB_ROWS."""
    if not deployment_ids:
        return []
    sql, values = _job_source(deployment_ids, since, until)
    return pc.activity_query(f"{sql} LIMIT {MAX_JOB_ROWS}", values)


def totals(rows: list[tuple], complete: bool, deployment_ids: list[str], since, until=None) -> dict[str, Any]:
    """Exact ``summarize`` of the window for ``deployment_ids``, whose loaded rows are ``rows``.

    When the window holds more than MAX_JOB_ROWS jobs (not ``complete``), an arbitrary part of
    them is loaded; the store then counts the jobs itself."""
    if complete or not deployment_ids:
        return summarize(rows)
    sql, values = _job_source(deployment_ids, since, until)
    found = pc.activity_query(f"SELECT count(*), coalesce(sum(failed), 0) FROM ({sql})", values)
    count, failed = (int(found[0][0]), int(found[0][1])) if found else (0, 0)
    p50, p95, p99 = pc.ranked_values(f"SELECT coalesce(value, 0) AS value FROM ({sql})", values, count, (.50, .95, .99))
    return {"jobs": count, "failed": failed, "errorRatePercent": round(failed * 100 / count, 3) if count else None,
            "p50Ms": p50, "p95Ms": p95, "p99Ms": p99, "truncated": False}


def _summary(count: int, failed: int, percentiles) -> dict[str, Any]:
    return {"jobs": int(count), "failed": int(failed), "errorRatePercent": round(failed * 100 / count, 3) if count else None,
            **{name: None if value is None else round(float(value), 3) for name, value in zip(("p50Ms", "p95Ms", "p99Ms"), percentiles)},
            "truncated": False}


def counted_totals(deployment_ids: list[str], since, until=None) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """``totals`` of every deployment and of all together, counted by the store in one pass.

    Two queries for each of 300 deployments took more than 20 seconds."""
    found: dict[str, tuple] = {}
    if deployment_ids:
        sql, values = _job_source(deployment_ids, since, until)
        ranked = ", ".join(f"max(CASE WHEN {position}=max(1, ({count}*{part}+99)/100) THEN value END)"
                           for position, count in (("position", "n"), ("place", "total")) for part in (50, 95, 99))
        found = {row[0]: row[1:] for row in pc.activity_query(
            f"SELECT deployment, max(n), sum(failed), {ranked} FROM (SELECT deployment, failed, value, "
            "row_number() OVER (PARTITION BY deployment ORDER BY value) AS position, count(*) OVER (PARTITION BY deployment) AS n, "
            "row_number() OVER (ORDER BY value) AS place, count(*) OVER () AS total "
            f"FROM (SELECT deployment, coalesce(value, 0) AS value, coalesce(failed, 0) AS failed FROM ({sql}))) GROUP BY deployment", values)}
    empty = (0, 0, *[None] * 6)
    each = {key: _summary(*found.get(key, empty)[:2], found.get(key, empty)[2:5]) for key in deployment_ids}
    # Each overall percentile is one job, so exactly one deployment holds it.
    overall = [next((row[index] for row in found.values() if row[index] is not None), None) for index in (5, 6, 7)]
    return each, _summary(sum(row[0] for row in found.values()), sum(row[1] for row in found.values()), overall)


def totals_by_deployment(by_deployment: dict[str, list[tuple]], complete: bool, deployment_ids: list[str], since,
                         until=None) -> dict[str, dict[str, Any]]:
    """``totals`` of every deployment, from the loaded rows or from the store when they are not ``complete``."""
    if complete:
        return {key: summarize(by_deployment.get(key, [])) for key in deployment_ids}
    return counted_totals(deployment_ids, since, until)[0]


def summarize(rows: list[tuple]) -> dict[str, Any]:
    durations = sorted(float(row[2] or 0) for row in rows)
    failed = sum(int(row[3] or 0) for row in rows)
    count = len(rows)
    return {"jobs": count, "failed": failed, "errorRatePercent": round(failed * 100 / count, 3) if count else None,
            "p50Ms": pc.percentile(durations, .50), "p95Ms": pc.percentile(durations, .95), "p99Ms": pc.percentile(durations, .99),
            "truncated": count >= MAX_JOB_ROWS}


def trend(rows: list[tuple], since, seconds: int) -> list[dict[str, Any]]:
    bucket = max(60, seconds // 24)
    buckets: dict[int, list[tuple]] = {}
    for row in rows:
        moment = pc.parse_time(row[1])
        if moment is None:
            continue
        buckets.setdefault(int((moment - since).total_seconds() // bucket), []).append(row)
    output = []
    for index in range(max(1, seconds // bucket)):
        values = buckets.get(index, [])
        durations = sorted(float(row[2] or 0) for row in values)
        output.append({"start": (since + timedelta(seconds=index * bucket)).isoformat(), "jobs": len(values),
                       "failed": sum(int(row[3] or 0) for row in values), "p95Ms": pc.percentile(durations, .95)})
    return output


def host_trend(plane_id: str) -> list[dict[str, Any]]:
    history = pc.core().read_json(pc.core().TELEMETRY_FILE, {})
    samples = history.get(plane_id, []) if isinstance(history, dict) else []
    step = max(1, len(samples) // TREND_POINTS)
    return [{key: sample.get(key) for key in ("time", "cpuPercent", "memoryPercent", "diskPercent", "processCount")}
            for sample in samples[::step]][-TREND_POINTS:]


def pending_commands() -> dict[str, int]:
    """Pending (queued or delivered) runtime commands per deployment, from one read of the queue."""
    output: dict[str, int] = {}
    for command in runtime_commands.commands():
        if command.get("status") in {"QUEUED", "DELIVERED"}:
            output[command["deploymentId"]] = output.get(command["deploymentId"], 0) + 1
    return output


def open_failed_jobs(deployments: list[dict[str, Any]]) -> dict[str, int]:
    """Open failed jobs per deployment; only deployments that have a failed-job store are read."""
    stored = failed_jobs.recorded([item["id"] for item in deployments])
    output: dict[str, int] = {}
    for item in deployments:
        if item["id"] in stored:
            output[item["id"]] = sum(1 for job in failed_jobs.jobs(item["id"]) if job.get("status") in failed_jobs.OPEN)
    return output


def queue_picture(deployments: list[dict[str, Any]], pending: dict[str, int] | None = None,
                  open_failed: dict[str, int] | None = None) -> dict[str, Any]:
    pending = pending_commands() if pending is None else pending
    open_failed = open_failed_jobs(deployments) if open_failed is None else open_failed
    in_flight = waiting = 0
    breakers_open: list[str] = []
    for item in deployments:
        for task_id, status in oc.merged_starter_status(item["id"]).items():
            in_flight += int(status.get("inFlight") or 0)
            waiting += 1 if status.get("waitingFor") else 0
            if status.get("breaker") == "OPEN":
                breakers_open.append(f"{item.get('application')} / {task_id}")
    return {"inFlight": in_flight, "startersWaiting": waiting,
            "openFailedJobs": sum(open_failed.get(item["id"], 0) for item in deployments),
            "pendingCommands": sum(pending.get(item["id"], 0) for item in deployments), "breakersOpen": breakers_open[:20]}


def report(request: Request, window: str) -> dict[str, Any]:
    if window not in WINDOWS:
        raise HTTPException(422, f"window must be one of {', '.join(WINDOWS)}")
    identity = pc.caller(request)
    technology = pc.is_technology(identity)
    seconds = WINDOWS[window]
    since = pc.window_since(seconds)
    deployments = pc.visible_deployments(request)
    rows = job_rows([item["id"] for item in deployments], since)
    complete = len(rows) < MAX_JOB_ROWS
    by_deployment: dict[str, list[tuple]] = {}
    for row in rows:
        by_deployment.setdefault(row[0], []).append(row)
    # Shared state is read once per report, not once per deployment and plane.
    pending, open_failed = pending_commands(), open_failed_jobs(deployments)
    enabled = pc.metrics_enabled_deployments() if deployments else set()
    planes = {plane["id"]: plane for plane in pc.core().data_plane_inventory()}
    plane_ids = sorted({pc.plane_of(item) for item in deployments} | (set(planes) if technology else set()))
    output_planes = []
    for plane_id in plane_ids:
        plane = planes.get(plane_id, {"id": plane_id})
        hosted = [item for item in deployments if pc.plane_of(item) == plane_id]
        plane_rows = [row for item in hosted for row in by_deployment.get(item["id"], [])]
        entry = {"id": plane_id, "name": plane.get("name") or plane_id, "status": plane.get("status"),
                 "deployments": len(hosted), "running": sum(1 for item in hosted if item.get("state") == "RUNNING"),
                 "jobs": totals(plane_rows, complete, [item["id"] for item in hosted], since), "trend": trend(plane_rows, since, seconds),
                 "queue": queue_picture(hosted, pending, open_failed),
                 "agentLastSeenSeconds": oc.agent_age(plane_id), "agentMode": oc.agent_mode(plane_id)}
        if technology:
            system = (plane.get("telemetry") or {}).get("system") or {}
            entry["host"] = {key: system.get(key, plane.get(key)) for key in
                             ("cpuPercent", "memoryPercent", "memoryUsedBytes", "memoryTotalBytes", "diskPercent",
                              "diskFreeBytes", "loadAverage", "processCount")}
            entry.update(lastHeartbeat=plane.get("lastHeartbeat"), capacity=plane.get("capacity"),
                         reservedInstances=plane.get("reservedInstances"), freeSlots=plane.get("freeSlots"),
                         hostTrend=host_trend(plane_id))
        output_planes.append(entry)
    output_deployments = []
    job_totals = totals_by_deployment(by_deployment, complete, [item["id"] for item in deployments], since)
    for item in deployments:
        output_deployments.append({"id": item["id"], "application": item.get("application"), "environment": item.get("environment"),
                                   "dataPlaneId": pc.plane_of(item), "state": item.get("state"),
                                   "instances": int(item.get("desiredInstances") or 1),
                                   "metricsEnabled": item["id"] in enabled,
                                   "jobs": job_totals[item["id"]],
                                   "queue": queue_picture([item], pending, open_failed)})
    return {"window": window, "since": since.isoformat(), "time": pc.stamp(), "planes": output_planes,
            "deployments": output_deployments, "hostMetrics": technology, "trendTruncated": not complete}


def register(router: APIRouter) -> None:
    @router.get("/capacity")
    def capacity(request: Request, window: str = "1h"):
        return pc.core().plain_json(report(request, window))
