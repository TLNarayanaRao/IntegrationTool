"""Service level objectives per deployment (optionally per flow/Task).

A *job* is one execution of a Task, identified by its correlation id in the
activity-timing store (activity events without a correlation id count as one
job each). A job is *good* when no activity failed and, if a latency
threshold is set, its summed activity time is within the threshold.

For each window the report gives job totals, success rate, latency
percentiles (job level), the error budget consumed, the burn rate, and the
share of sampled time the deployment was HEALTHY (availability).
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import prod_common as pc

SLO_FILE = "slos.json"
WINDOWS = (("1h", timedelta(hours=1)), ("6h", timedelta(hours=6)), ("24h", timedelta(days=1)),
           ("7d", timedelta(days=7)), ("30d", timedelta(days=30)))
MAX_JOBS = 200_000


class SloUpdate(BaseModel):
    name: pc.Name = Field(min_length=1, max_length=160)
    taskId: str | None = Field(default=None, max_length=250)
    objectivePercent: float = Field(default=99.0, ge=50, le=99.999)
    latencyThresholdMs: float | None = Field(default=None, gt=0, le=86_400_000)
    windowDays: int = Field(default=30, ge=1, le=90)


class SloRequest(SloUpdate):
    deploymentId: str = Field(min_length=1, max_length=160)


def job_source(deployment_id: str, since, until=None, task: str | None = None) -> tuple[str, list]:
    clause, values = "deployment=? AND time>=?", [deployment_id, pc.metric_time(since)]
    if until is not None:
        clause += " AND time<?"; values.append(pc.metric_time(until))
    if task:
        clause += " AND task=?"; values.append(task)
    return (f"SELECT coalesce(sum(duration), 0) AS value, max(failed) AS failed FROM timings WHERE {clause} "
            f"GROUP BY task, CASE WHEN correlation='' THEN 'row:' || id ELSE correlation END"), values


def jobs(deployment_id: str, since, until=None, task: str | None = None) -> tuple[list[tuple[float, int]], bool]:
    sql, values = job_source(deployment_id, since, until, task)
    rows = pc.activity_query(f"{sql} LIMIT {MAX_JOBS}", values)
    return [(float(row[0] or 0), int(row[1] or 0)) for row in rows], len(rows) >= MAX_JOBS


def job_statistics(deployment_id: str, since, task: str | None, threshold: float | None,
                   percentiles: bool = True) -> dict[str, Any]:
    """Exact job totals and percentiles, aggregated in SQLite.

    Loading at most MAX_JOBS jobs in arbitrary order made busy windows report
    a partial job count, success rate and burn rate."""
    sql, values = job_source(deployment_id, since, task=task)
    # A validated float literal: a bound parameter here would precede the
    # subquery's parameters in SQLite's positional order.
    bad_clause = "failed > 0" + (f" OR value > {float(threshold)!r}" if threshold else "")
    totals = pc.activity_query(f"SELECT count(*), coalesce(sum(CASE WHEN {bad_clause} THEN 1 ELSE 0 END), 0) FROM ({sql})", values)
    total, bad = (int(totals[0][0]), int(totals[0][1])) if totals else (0, 0)
    if not percentiles:
        return {"total": total, "bad": bad}
    p50, p95, p99 = pc.ranked_values(f"SELECT value FROM ({sql})", values, total, (.5, .95, .99))
    return {"total": total, "bad": bad, "p50Ms": p50, "p95Ms": p95, "p99Ms": p99}


def availability(deployment_id: str, since, until=None) -> dict[str, Any]:
    """Share of observed time between ``since`` and ``until`` (default now) in HEALTHY, from the Control Plane's health sampler transitions."""
    core = pc.core()
    store = pc.once("deployment-health-store", lambda: core.read_json(core.deployment_health_store(), {}))
    history = (store.get(deployment_id) or {}).get("history") or []
    points = sorted(((pc.parse_time(event.get("observedAt")), event.get("status")) for event in history
                     if pc.parse_time(event.get("observedAt"))), key=lambda value: value[0])
    if not points:
        return {"availabilityPercent": None, "observedSeconds": 0}
    current = min(until, pc.utcnow()) if until else pc.utcnow()
    healthy, observed = 0.0, 0.0
    for index, (moment, status) in enumerate(points):
        end = min(points[index + 1][0], current) if index + 1 < len(points) else current
        start = max(moment, since)
        if end <= start:
            continue
        span = (end - start).total_seconds()
        if status == "DISABLED":
            continue
        observed += span
        if status == "HEALTHY":
            healthy += span
    return {"availabilityPercent": round(healthy * 100 / observed, 3) if observed else None, "observedSeconds": int(observed)}


def allowed_ratio(slo: dict[str, Any]) -> float:
    return max(1e-9, 1 - float(slo["objectivePercent"]) / 100)


def evaluate_all(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``evaluate`` of many SLOs that reads the shared stores once, not once per SLO."""
    with pc.batch():
        return [evaluate(value) for value in values]


def evaluate(slo: dict[str, Any]) -> dict[str, Any]:
    with pc.batch():
        return _evaluate(slo)


def _evaluate(slo: dict[str, Any]) -> dict[str, Any]:
    allowed_bad_ratio = allowed_ratio(slo)
    threshold = slo.get("latencyThresholdMs")
    output = []
    days = int(slo.get("windowDays") or 30)
    spans = [(label, span) for label, span in WINDOWS if span <= timedelta(days=days) or label == "1h"]
    if not any(span == timedelta(days=days) for _, span in spans):
        # The error budget belongs to the SLO's own window (e.g. 3 or 14 days),
        # not to the longest standard window that happens to fit inside it.
        spans.append((f"{days}d", timedelta(days=days)))
    for label, span in spans:
        since = pc.utcnow() - span
        stats = job_statistics(slo["deploymentId"], since, slo.get("taskId"), threshold)
        total, bad = stats["total"], stats["bad"]
        success = round((total - bad) * 100 / total, 3) if total else None
        output.append({"window": label, "jobs": total, "goodJobs": total - bad, "badJobs": bad, "successPercent": success,
                       "p50Ms": stats["p50Ms"], "p95Ms": stats["p95Ms"], "p99Ms": stats["p99Ms"],
                       "burnRate": round((bad / total) / allowed_bad_ratio, 3) if total else None,
                       "truncated": False, **availability(slo["deploymentId"], since)})
    budget_label = next(label for label, span in spans if span == timedelta(days=days))
    budget_window = next((item for item in output if item["window"] == budget_label), None)
    budget = None
    if budget_window and budget_window["jobs"]:
        allowed = budget_window["jobs"] * allowed_bad_ratio
        consumed = budget_window["badJobs"] / allowed * 100 if allowed else 0
        budget = {"window": budget_window["window"], "allowedBadJobs": round(allowed, 3), "badJobs": budget_window["badJobs"],
                  "consumedPercent": round(consumed, 2), "remainingPercent": round(100 - consumed, 2)}
    status = "NO_DATA"
    if budget:
        status = "BREACHED" if budget["remainingPercent"] <= 0 else "AT_RISK" if budget["remainingPercent"] < 25 else "MET"
    item = pc.deployment_index().get(slo["deploymentId"]) or {}
    return {**slo, "application": item.get("application"), "environment": item.get("environment"),
            "metricsEnabled": slo["deploymentId"] in pc.once("metrics-enabled", pc.metrics_enabled_deployments), "windows": output, "errorBudget": budget,
            "status": status, "evaluatedAt": pc.stamp()}


def slos() -> list[dict[str, Any]]:
    return pc.load(SLO_FILE, [])


def burn_rate(slo_id: str, window: str = "1h") -> float | None:
    slo = next((value for value in slos() if value.get("id") == slo_id), None)
    if slo is None:
        return None
    if window == "1h":  # every SLO has this window: alert rules read it without computing the others
        stats = job_statistics(slo["deploymentId"], pc.utcnow() - dict(WINDOWS)["1h"], slo.get("taskId"),
                               slo.get("latencyThresholdMs"), percentiles=False)
        return round((stats["bad"] / stats["total"]) / allowed_ratio(slo), 3) if stats["total"] else None
    return next((item["burnRate"] for item in evaluate(slo)["windows"] if item["window"] == window), None)


def register(router: APIRouter) -> None:
    def visible(request: Request) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
        identity = pc.caller(request)
        return identity, {item["id"]: item for item in pc.core().visible_assets(request, pc.core().read_json(pc.core().DEPLOYMENTS_FILE, []))}

    @router.get("/slos")
    def list_slos(request: Request):
        _, allowed = visible(request)
        return evaluate_all([slo for slo in slos() if slo.get("deploymentId") in allowed])

    @router.post("/slos")
    def create_slo(payload: SloRequest, request: Request):
        identity, allowed = visible(request)
        item = allowed.get(payload.deploymentId)
        if item is None:
            raise HTTPException(404, "Deployment not found")
        if not pc.can_write(identity, item):
            raise HTTPException(403, "Application Viewer access is read-only")
        value = {"id": pc.new_id(), **payload.model_dump(), "teamId": item.get("teamId", pc.core().TECHNOLOGY_TEAM_ID),
                 "createdBy": identity.get("name"), "createdAt": pc.stamp()}
        with pc.core().STATE_LOCK:
            values = slos()
            if len(values) >= 1000:
                raise HTTPException(409, "At most 1000 SLOs can be defined")
            values.append(value)
            pc.save(SLO_FILE, values)
        pc.audit("slo.create", value["id"], f"{value['name']} {value['objectivePercent']}% on {payload.deploymentId}",
                 identity=identity, team_id=value["teamId"])
        return evaluate(value)

    @router.get("/slos/{slo_id}")
    def get_slo(slo_id: str, request: Request):
        _, allowed = visible(request)
        slo = next((value for value in slos() if value.get("id") == slo_id and value.get("deploymentId") in allowed), None)
        if slo is None:
            raise HTTPException(404, "SLO not found")
        return evaluate(slo)

    @router.put("/slos/{slo_id}")
    def update_slo(slo_id: str, payload: SloUpdate, request: Request):
        """Change the target of an SLO. Its id stays, so alert rules on its burn rate keep working."""
        identity, allowed = visible(request)
        with pc.core().STATE_LOCK:
            values = slos()
            slo = next((value for value in values if value.get("id") == slo_id and value.get("deploymentId") in allowed), None)
            if slo is None:
                raise HTTPException(404, "SLO not found")
            if not pc.can_write(identity, allowed[slo["deploymentId"]]):
                raise HTTPException(403, "Application Viewer access is read-only")
            before = slo["objectivePercent"]
            slo.update(payload.model_dump(), updatedBy=identity.get("name"), updatedAt=pc.stamp())
            pc.save(SLO_FILE, values)
        pc.audit("slo.update", slo_id, f"{slo['name']} {before}% -> {slo['objectivePercent']}%, latency {slo['latencyThresholdMs'] or '-'} ms, "
                 f"{slo['windowDays']} days", identity=identity, team_id=slo.get("teamId"))
        return evaluate(slo)

    @router.delete("/slos/{slo_id}")
    def delete_slo(slo_id: str, request: Request):
        identity, allowed = visible(request)
        with pc.core().STATE_LOCK:
            values = slos()
            slo = next((value for value in values if value.get("id") == slo_id and value.get("deploymentId") in allowed), None)
            if slo is None:
                raise HTTPException(404, "SLO not found")
            if not pc.can_write(identity, allowed[slo["deploymentId"]]):
                raise HTTPException(403, "Application Viewer access is read-only")
            pc.save(SLO_FILE, [value for value in values if value.get("id") != slo_id])
        pc.audit("slo.delete", slo_id, slo.get("name", ""), identity=identity, team_id=slo.get("teamId"))
        return {"deleted": True, "id": slo_id}
