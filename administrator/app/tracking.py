"""Message and transaction tracking across machines.

Searches the activity-timing store that local workers and remote agents feed
(enable "Activity timing" on a deployment first). Jobs are grouped by
deployment, Task and correlation id; the timeline returns every recorded
activity of one job in order.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from . import prod_common as pc

MAX_RESULTS = 500


def like_prefix(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def search(deployments: dict[str, dict[str, Any]], *, correlation: str | None, task: str | None, status: str | None,
           since, until, limit: int) -> list[dict[str, Any]]:
    if not deployments:
        return []
    marks = ",".join("?" for _ in deployments)
    clause, values = f"deployment IN ({marks}) AND correlation<>''", list(deployments)
    if correlation:
        clause += " AND correlation LIKE ? ESCAPE '\\'"; values.append(like_prefix(correlation))
    if task:
        clause += " AND task=?"; values.append(task)
    if since:
        clause += " AND time>=?"; values.append(pc.metric_time(since))
    if until:
        clause += " AND time<?"; values.append(pc.metric_time(until))
    having = {"failed": "HAVING max(failed)=1", "succeeded": "HAVING max(failed)=0"}.get(status or "", "")
    rows = pc.activity_query(
        f"SELECT deployment, task, correlation, min(time), max(time), count(*), max(failed), sum(duration), "
        f"group_concat(DISTINCT instance) FROM timings WHERE {clause} GROUP BY deployment, task, correlation {having} "
        f"ORDER BY max(time) DESC LIMIT {int(limit)}", values)
    output = []
    for deployment_id, task_id, correlation_id, first, last, count, failed, duration, instances in rows:
        item = deployments.get(deployment_id, {})
        output.append({"deploymentId": deployment_id, "application": item.get("application"), "environment": item.get("environment"),
                       "dataPlaneId": pc.plane_of(item), "teamId": item.get("teamId"), "taskId": task_id,
                       "correlationId": correlation_id, "firstActivityAt": first, "lastActivityAt": last,
                       "activityCount": count, "status": "FAILED" if failed else "SUCCEEDED",
                       "activityTimeMs": round(float(duration or 0), 3),
                       "instances": sorted(set((instances or "").split(",")) - {""})[:20]})
    return output


def timeline(deployment_id: str, correlation_id: str) -> list[dict[str, Any]]:
    rows = pc.activity_query(
        "SELECT time, instance, task, activity, name, type, operation, failed, duration FROM timings "
        "WHERE deployment=? AND correlation=? ORDER BY time, id LIMIT 5000", [deployment_id, correlation_id])
    keys = ("time", "instance", "taskId", "activityId", "activityName", "activityType", "operation", "failed", "durationMs")
    return [{**dict(zip(keys, row)), "failed": bool(row[7])} for row in rows]


def register(router: APIRouter) -> None:
    @router.get("/tracking/search")
    def tracking_search(request: Request, correlationId: str | None = None, deploymentId: str | None = None,
                        dataPlaneId: str | None = None, taskId: str | None = None, status: str | None = None,
                        since: str | None = None, until: str | None = None, limit: int = 100):
        pc.caller(request)
        if status not in (None, "", "failed", "succeeded"):
            raise HTTPException(422, "status must be failed or succeeded")
        if correlationId is not None and len(correlationId) > 250:
            raise HTTPException(422, "correlationId is too long")
        visible = {item["id"]: item for item in pc.core().visible_assets(request, pc.core().read_json(pc.core().DEPLOYMENTS_FILE, []))
                   if (not deploymentId or item["id"] == deploymentId) and (not dataPlaneId or pc.plane_of(item) == dataPlaneId)}
        results = search(visible, correlation=(correlationId or "").strip() or None, task=taskId, status=status or None,
                         since=pc.require_time(since, "since") if since else None,
                         until=pc.require_time(until, "until") if until else None,
                         limit=min(max(limit, 1), MAX_RESULTS))
        return {"results": results, "count": len(results),
                "trackedDeployments": len(set(visible) & pc.metrics_enabled_deployments()),
                "visibleDeployments": len(visible)}

    @router.get("/tracking/{deployment_id}/jobs/{correlation_id}")
    def tracking_timeline(deployment_id: str, correlation_id: str, request: Request):
        item = pc.deployment(deployment_id)
        if item is None:
            raise HTTPException(404, "Deployment not found")
        pc.core().require_asset(request, item)
        events = timeline(deployment_id, correlation_id)
        if not events:
            raise HTTPException(404, "No tracked activities for this correlation id")
        return {"deploymentId": deployment_id, "application": item.get("application"), "correlationId": correlation_id,
                "status": "FAILED" if any(event["failed"] for event in events) else "SUCCEEDED",
                "activityTimeMs": round(sum(float(event["durationMs"] or 0) for event in events), 3),
                "activities": events}
