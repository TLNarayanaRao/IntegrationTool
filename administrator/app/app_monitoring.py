"""Application Monitoring: the Starter Tasks and the execution times of each deployed application.

``install(app, core)`` is the only hook into ``main``. It registers read-only routes:

* ``GET /api/monitoring/applications`` - every application the caller may see, with its Starter Tasks and job numbers;
* ``GET /api/monitoring/applications/{id}`` - one application: Starter Tasks with their live state, workers, jobs over
  time, the time of every activity (calls, failures, min, mean, P95, max, total: the numbers of the Debug metrics in
  the Studio) and its latest runs;
* ``GET /api/monitoring/applications/{id}/run`` - the activities of one run in the order they ended.

Starting and stopping a Starter Task uses ``POST /api/deployments/{id}/starters/{task}/{action}``, and switching the
timings on uses ``PUT /api/deployments/{id}/activity-metrics``, so roles, freezes, maintenance windows and the audit
trail apply as everywhere else. The routes belong to the area Applications (see section_access).
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request

from . import capacity, observability_hub, section_access, tracking
from . import ops_common as oc
from . import prod_common as pc

MAX_ACTIVITIES = 200
MAX_RUNS = 30
RUN_ROWS = 5000  # the newest activity records that the latest runs are taken from
WORKER_KEYS = ("instanceId", "pid", "state", "startedAt", "rssBytes", "averageCpuPercent", "threadCount")


def activity_times(deployment_id: str, since) -> tuple[list[dict[str, Any]], bool]:
    """The time of every activity in the window, the highest total first, with exact P95 values."""
    group = "task, activity, name, type, operation"
    rows = pc.activity_query(
        f"SELECT {group}, max(n), sum(failed), min(duration), avg(duration), max(CASE WHEN position=(n*95+99)/100 THEN duration END), "
        f"max(duration), sum(duration) AS total FROM (SELECT {group}, failed, duration, "
        f"row_number() OVER (PARTITION BY {group} ORDER BY duration) AS position, count(*) OVER (PARTITION BY {group}) AS n "
        f"FROM timings WHERE deployment=? AND time>=?) GROUP BY {group} ORDER BY total DESC LIMIT {MAX_ACTIVITIES + 1}",
        [deployment_id, pc.metric_time(since)])
    keys = ("taskId", "activityId", "activityName", "activityType", "operation", "count", "failed", "minMs", "averageMs", "p95Ms",
            "maxMs", "totalMs")
    values = [{key: round(value, 3) if isinstance(value, float) else value for key, value in zip(keys, row)} for row in rows]
    return values[:MAX_ACTIVITIES], len(values) > MAX_ACTIVITIES


def latest_runs(deployment_id: str, since, names: dict[str, str]) -> list[dict[str, Any]]:
    """The newest runs, newest first. A run is the activities that share one correlation id."""
    where, values = "deployment=? AND time>=?", [deployment_id, pc.metric_time(since)]
    newest = pc.activity_query(f"SELECT correlation, time FROM timings WHERE {where} AND correlation<>'' ORDER BY time DESC, id DESC LIMIT {RUN_ROWS}", values)
    ended: dict[str, str] = {}
    for correlation, time in newest:
        ended.setdefault(correlation, time)
    chosen = list(ended)[:MAX_RUNS]
    if not chosen:
        return []
    # Every activity of these runs counts, however many other runs ended in between. The record order breaks a tie in
    # time; SQLite takes the task and duration from the row that holds the only min().
    rows = pc.activity_query("SELECT correlation, task, duration, min(time || printf(' %015d', id)), count(*), sum(duration), sum(failed) FROM timings "
                             f"WHERE {where} AND correlation IN ({','.join('?' * len(chosen))}) GROUP BY correlation", [*values, *chosen])
    found = {row[0]: row[1:] for row in rows}
    output = []
    for correlation in chosen:
        if correlation not in found:  # removed by the retention in the meantime
            continue
        task, before, first, count, total, failed = found[correlation]
        # The run began before its first activity ended.
        start, end = pc.parse_time(first.rsplit(" ", 1)[0]), pc.parse_time(ended[correlation])
        elapsed = (end - start).total_seconds() * 1000 + before if start and end else None
        output.append({"correlationId": correlation, "endedAt": ended[correlation], "activities": count, "failed": bool(failed), "taskId": task,
                       "taskName": names.get(task, task), "activityTimeMs": round(total, 3),
                       "elapsedMs": round(elapsed, 3) if elapsed is not None else None})
    return output


def starter_rows(item: dict[str, Any], tasks: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The Starter Tasks with the wanted state, what the running engine reports, and their job numbers."""
    live = oc.merged_starter_status(item["id"]) if item.get("state") == "RUNNING" else {}
    lost = {row["taskId"]: row for row in oc.reconnecting(item)}
    keys = ("inFlight", "completed", "failed", "waitingFor", "lastJobAt", "nextRunAt", "paused", "breaker")
    return [{**row, "live": {key: live[row["taskId"]].get(key) for key in keys} if row["taskId"] in live else None,
             "lostSeconds": lost[row["taskId"]]["seconds"] if row["taskId"] in lost else None, "jobs": tasks.get(row["taskId"])}
            for row in oc.starters(item)]


def can_manage(identity: dict[str, Any], item: dict[str, Any]) -> bool:
    """The caller's role and the team's level for the area Applications both allow changes."""
    if not pc.can_write(identity, item):
        return False
    if pc.is_technology(identity):
        return True
    team = next((value for value in pc.core().read_json(pc.core().TEAMS_FILE, []) if value.get("id") == item.get("teamId")), None)
    return section_access.levels(team)["applications"] == "manage"


def facts(item: dict[str, Any], identity: dict[str, Any], enabled: bool) -> dict[str, Any]:
    core = pc.core()
    return {"id": item["id"], "application": item.get("application"), "environment": item.get("environment"), "packageId": item.get("packageId"),
            "teamId": item.get("teamId", core.TECHNOLOGY_TEAM_ID), "dataPlaneId": pc.plane_of(item), "state": item.get("state"),
            "health": core.deployment_health(item)["status"], "instances": len(item.get("instances") or []),
            "desiredInstances": item.get("desiredInstances") or 1, "metricsEnabled": enabled,
            "metricsSupported": bool(core.metrics_collection_supported(item)), "canManage": can_manage(identity, item)}


def applications(request: Request, window: str) -> dict[str, Any]:
    seconds = observability_hub.window_seconds(window)
    since, identity = pc.window_since(seconds), pc.caller(request)
    with pc.batch():
        deployments = [item for item in pc.visible_deployments(request) if item.get("state") != "UNDEPLOYED"]
        ids = [item["id"] for item in deployments]
        enabled = pc.metrics_enabled_deployments()
        job_totals, totals = capacity.counted_totals(ids, since)
        output = []
        for item in deployments:
            starters = oc.starters(item)
            output.append({**facts(item, identity, item["id"] in enabled), "starters": len(starters),
                           "startersStopped": sum(1 for row in starters if row["state"] == "STOPPED"),
                           "reconnecting": len(oc.reconnecting(item)),
                           "jobs": job_totals[item["id"]]})
    return {"window": window, "time": pc.stamp(), "totals": totals, "applications": output}


def application(request: Request, deployment_id: str, window: str) -> dict[str, Any]:
    seconds = observability_hub.window_seconds(window)
    since, identity = pc.window_since(seconds), pc.caller(request)
    item = oc.visible_deployment(request, deployment_id)
    with pc.batch():
        names = {task_id: str(task.get("name") or task_id) for task_id, task in oc._package_tasks(item)[1].items()}
        rows = capacity.job_rows([deployment_id], since)
        complete = len(rows) < capacity.MAX_JOB_ROWS
        tasks = [{**row, "taskName": names.get(row["taskId"], row["taskId"])} for row in observability_hub.task_breakdown(deployment_id, since)]
        activities, truncated = activity_times(deployment_id, since)
        count, spent = sum(row["count"] for row in activities), sum(row["totalMs"] for row in activities)
        if truncated:  # the list holds only the slowest ones
            count, spent = pc.activity_query("SELECT count(*), coalesce(sum(duration), 0) FROM timings WHERE deployment=? AND time>=?",
                                             [deployment_id, pc.metric_time(since)])[0]
        workers = pc.core().runtime_workers(request, deployment_id)["workers"]
        if item.get("state") != "RUNNING":  # an agent reports the end of a worker with its next message
            workers = [{**worker, "state": "STOPPING" if worker.get("state") == "RUNNING" else worker.get("state")} for worker in workers]
        return {**facts(item, identity, pc.metrics_enabled(deployment_id)), "window": window, "since": since.isoformat(), "time": pc.stamp(),
                "starters": starter_rows(item, {row["taskId"]: row for row in tasks}),
                "workers": [{key: worker.get(key) for key in WORKER_KEYS} for worker in workers],
                "totals": {**capacity.totals(rows, complete, [deployment_id], since),
                           "activities": count, "activityTimeMs": round(spent, 3)},
                "series": observability_hub.series(rows, since, seconds), "seriesTruncated": not complete, "tasks": tasks,
                "activities": [{**row, "taskName": names.get(row["taskId"], row["taskId"])} for row in activities],
                "activitiesTruncated": truncated, "runs": latest_runs(deployment_id, since, names)}


def install(app: FastAPI, core: Any) -> None:
    pc.bind(core)
    router = APIRouter(prefix="/api/monitoring", tags=["monitoring"])

    @router.get("/applications")
    def list_applications(request: Request, window: str = "24h"):
        return core.plain_json(applications(request, window))

    @router.get("/applications/{deployment_id}")
    def one_application(deployment_id: str, request: Request, window: str = "24h"):
        return core.plain_json(application(request, deployment_id, window))

    @router.get("/applications/{deployment_id}/run")
    def one_run(deployment_id: str, correlationId: str, request: Request):
        if not correlationId or len(correlationId) > 250:
            raise HTTPException(422, "correlationId is required (at most 250 characters)")
        item = oc.visible_deployment(request, deployment_id)
        events = tracking.timeline(deployment_id, correlationId)
        if not events:
            raise HTTPException(404, "No timings are stored for this run")
        names = oc._package_tasks(item)[1]
        return core.plain_json({"correlationId": correlationId, "activities": [
            {**event, "taskName": str((names.get(event["taskId"]) or {}).get("name") or event["taskId"])} for event in events]})

    app.include_router(router)
