"""Application health scorecards.

One score (0-100) and grade (A-F) per deployment, computed from signals the
Control Plane already has, so an operator sees in one place which application
needs attention and why:

* runtime health (FAILED, UNHEALTHY, UNRESPONSIVE, STALE, DEGRADED),
* firing alert incidents for the deployment (by severity),
* SLO error budgets (BREACHED / AT_RISK),
* open failed jobs waiting for replay,
* runtime residue (workers left after a stop),
* drift between the desired and the reported state,
* tracked certificates and secrets of the deployment that expire,
* reachability and TLS certificates of the endpoints the application uses
  (the Insight hub endpoint checks),
* the activity error rate over the last hour (when activity metrics are on).

Every factor lists its penalty and a hint where to fix it. Deployments that are
not running get no score. A daily history (lowest and latest score per day,
``MINA_ADMIN_SCORECARD_HISTORY_DAYS``, default 30) is recorded on the
production runner's tick at most once per ``recordIntervalSeconds``; no thread
of its own.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from . import alert_rules, drift, expiry, failed_jobs, insight_topology, runtime_residue, slo
from . import prod_common as pc

LOG = logging.getLogger(__name__)
HISTORY_FILE = "reliability/scorecard-history.json"
SETTINGS = {"historyDays": 30, "recordIntervalSeconds": 3600}
_STATE = {"recorded": 0.0}
_LOCK = threading.Lock()
GRADES = ((90, "A"), (75, "B"), (60, "C"), (40, "D"), (0, "F"))
SCORED_STATES = {"RUNNING", "FAILED"}
HEALTH_PENALTY = {"DEGRADED": 15, "UNHEALTHY": 35, "UNRESPONSIVE": 35, "STALE": 25}
INCIDENT_PENALTY = {"critical": 20, "warning": 10, "info": 3}


def grade(score: int | None) -> str:
    if score is None:
        return "N/A"
    return next(letter for floor, letter in GRADES if score >= floor)


def _factor(area: str, penalty: int, detail: str, hint: str) -> dict[str, Any]:
    severity = "critical" if penalty >= 20 else "warning" if penalty >= 8 else "info"
    return {"area": area, "penalty": int(penalty), "severity": severity, "detail": pc.text(detail, 400), "hint": hint}


def context(deployments: list[dict[str, Any]]) -> dict[str, Any]:
    """Signals for many deployments, read once."""
    ids = {item["id"] for item in deployments}
    incidents: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for incident in pc.load(alert_rules.INCIDENTS_FILE, []):
        target = (incident.get("scope") or {}).get("deploymentId")
        if incident.get("status") == "FIRING" and target in ids:
            incidents[target].append(incident)
    objectives: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for value in slo.slos():
        if value.get("deploymentId") in ids:
            try:
                objectives[value["deploymentId"]].append(slo.evaluate(value))
            except Exception:  # a broken SLO must not hide the scorecard
                LOG.exception("SLO %s could not be evaluated", value.get("id"))
    residue: dict[str, int] = defaultdict(int)
    for finding in runtime_residue.findings():
        if finding.get("deploymentId") in ids and finding.get("severity") != "info":
            residue[finding["deploymentId"]] += 1
    expiring: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in expiry.inventory():
        if item.get("deploymentId") in ids and item.get("status") in {"EXPIRED", "EXPIRING"}:
            expiring[item["deploymentId"]].append(item)
    endpoints: dict[str, list[dict[str, Any]]] = defaultdict(list)
    try:
        owners = insight_topology.endpoint_owners(deployments)
        checks = insight_topology.load_checks()
    except Exception:
        LOG.exception("Endpoint inventory failed")
        owners, checks = {}, {}
    for identifier, endpoint in owners.items():
        last = (checks.get(identifier) or {}).get("last") or {}
        entry = {"id": identifier, "key": endpoint.get("key"), "status": last.get("status") or "UNCHECKED",
                 "tlsDays": (last.get("tls") or {}).get("daysRemaining")}
        for deployment_id in endpoint["deployments"]:
            endpoints[deployment_id].append(entry)
    metered = pc.metrics_enabled_deployments() if ids else set()
    recorded = failed_jobs.recorded(ids)
    return {"incidents": incidents, "slos": objectives, "residue": residue, "expiring": expiring, "endpoints": endpoints,
            "metered": metered, "failedJobs": recorded}


def score(item: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    core = pc.core()
    state = item.get("state")
    health = core.deployment_health(item).get("status")
    base = {"deploymentId": item["id"], "application": item.get("application"), "environment": item.get("environment"),
            "teamId": item.get("teamId", core.TECHNOLOGY_TEAM_ID), "dataPlaneId": pc.plane_of(item), "packageId": item.get("packageId"),
            "state": state, "health": health, "evaluatedAt": pc.stamp()}
    if state not in SCORED_STATES:
        return {**base, "score": None, "grade": "N/A", "factors": [], "note": f"Not scored while {state or 'UNKNOWN'}"}
    factors: list[dict[str, Any]] = []
    if state == "FAILED":
        factors.append(_factor("runtime", 40, pc.text(item.get("lastError") or "The deployment FAILED", 300), "Applications → restart or redeploy"))
    elif health in HEALTH_PENALTY:
        factors.append(_factor("runtime", HEALTH_PENALTY[health], f"Health is {health}", "Applications → Manage → Overview"))
    incidents = ctx["incidents"].get(item["id"], [])
    if incidents:
        penalty = min(40, sum(INCIDENT_PENALTY.get(str(value.get("severity")), 5) for value in incidents))
        names = ", ".join(sorted({str(value.get("ruleName") or value.get("metric")) for value in incidents}))[:300]
        factors.append(_factor("alerts", penalty, f"{len(incidents)} firing alert(s): {names}", "Production runtime → Alerts"))
    breached = [value for value in ctx["slos"].get(item["id"], []) if value.get("status") == "BREACHED"]
    at_risk = [value for value in ctx["slos"].get(item["id"], []) if value.get("status") == "AT_RISK"]
    if breached:
        factors.append(_factor("slo", min(30, 20 * len(breached)), f"SLO breached: {', '.join(str(value.get('name')) for value in breached)}",
                               "Production runtime → SLOs"))
    if at_risk:
        factors.append(_factor("slo", min(16, 8 * len(at_risk)), f"Error budget below 25 %: {', '.join(str(value.get('name')) for value in at_risk)}",
                               "Production runtime → SLOs"))
    open_jobs = (sum(1 for value in failed_jobs.jobs(item["id"]) if value.get("status") in failed_jobs.OPEN)
                 if "failedJobs" not in ctx or item["id"] in ctx["failedJobs"] else 0)
    if open_jobs:
        penalty = 15 if open_jobs >= 100 else 10 if open_jobs >= 10 else 5
        factors.append(_factor("failed-jobs", penalty, f"{open_jobs} failed job(s) waiting for replay or closure", "Runtime operations → Failed jobs"))
    if ctx["residue"].get(item["id"]):
        factors.append(_factor("residue", 10, f"{ctx['residue'][item['id']]} runtime residue finding(s)", "Delivery → Runtime residue"))
    found = drift.findings(item)
    if found:
        factors.append(_factor("drift", min(15, 5 * len(found)), "; ".join(str(value.get("detail")) for value in found)[:300],
                               "Production runtime → Drift"))
    for tracked in ctx["expiring"].get(item["id"], []):
        expired = tracked.get("status") == "EXPIRED"
        factors.append(_factor("expiry", 20 if expired else 5,
                               f"{tracked.get('name')} {'expired' if expired else 'expires in ' + str(tracked.get('daysRemaining')) + ' days'}",
                               "Production runtime → Certificates & secrets"))
    down = [value for value in ctx["endpoints"].get(item["id"], []) if value["status"] == "DOWN"]
    degraded = [value for value in ctx["endpoints"].get(item["id"], []) if value["status"] == "DEGRADED"]
    short_tls = [value for value in ctx["endpoints"].get(item["id"], []) if isinstance(value.get("tlsDays"), (int, float)) and value["tlsDays"] < 14]
    if down:
        factors.append(_factor("endpoints", min(30, 15 * len(down)), f"Unreachable: {', '.join(str(value['key']) for value in down[:5])}",
                               "Insight hub → Topology (endpoint checks)"))
    if degraded:
        factors.append(_factor("endpoints", min(10, 5 * len(degraded)), f"TLS problems: {', '.join(str(value['key']) for value in degraded[:5])}",
                               "Insight hub → Topology (endpoint checks)"))
    if short_tls:
        factors.append(_factor("endpoints", 5, f"Server certificate expires within 14 days: {', '.join(str(value['key']) for value in short_tls[:5])}",
                               "Ask the endpoint owner to renew the certificate"))
    if item["id"] in ctx["metered"]:
        window = pc.activity_window([item["id"]], pc.window_since(3600))
        rate = window.get("errorRatePercent")
        if window.get("count", 0) >= 20 and rate is not None and rate > 5:
            factors.append(_factor("errors", 20 if rate > 20 else 10, f"{rate} % of activity events failed in the last hour ({window['count']} events)",
                                   "Insight hub → Executions"))
    total = max(0, 100 - sum(value["penalty"] for value in factors))
    factors.sort(key=lambda value: -value["penalty"])
    return {**base, "score": total, "grade": grade(total), "factors": factors}


def scorecards(deployments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    with pc.batch():  # shared stores are read once, not once per SLO and deployment
        ctx = context(deployments)
        values = [score(item, ctx) for item in deployments]
    return sorted(values, key=lambda value: (value["score"] is None, value["score"] if value["score"] is not None else 0,
                                             str(value.get("application") or "")))


def summary(values: list[dict[str, Any]]) -> dict[str, Any]:
    scored = [value["score"] for value in values if value["score"] is not None]
    grades = {letter: 0 for _, letter in GRADES}
    for value in values:
        if value["grade"] in grades:
            grades[value["grade"]] += 1
    return {"deployments": len(values), "scored": len(scored), "average": round(sum(scored) / len(scored), 1) if scored else None,
            "grades": grades, "needsAttention": sum(1 for value in scored if value < 75)}


# --------------------------------------------------------------------- history

def history() -> dict[str, list[dict[str, Any]]]:
    value = pc.load(HISTORY_FILE, {})
    return value if isinstance(value, dict) else {}


def record() -> int:
    """Store today's lowest and latest score of every scored deployment."""
    with _LOCK:
        deployments = [item for item in pc.deployments() if item.get("state") in SCORED_STATES]
        values = scorecards(deployments)
        today = pc.utcnow().date().isoformat()
        cutoff = (pc.utcnow().date().toordinal() - int(SETTINGS["historyDays"]))
        stored = history()
        live = {item["id"] for item in pc.deployments()}
        stored = {key: value for key, value in stored.items() if key in live}
        for value in values:
            if value["score"] is None:
                continue
            days = [entry for entry in stored.get(value["deploymentId"], []) if isinstance(entry, dict) and _ordinal(entry.get("date")) > cutoff]
            entry = next((entry for entry in days if entry.get("date") == today), None)
            if entry is None:
                entry = {"date": today, "min": value["score"], "last": value["score"], "samples": 0}
                days.append(entry)
            entry.update(min=min(int(entry.get("min", 100)), value["score"]), last=value["score"], samples=int(entry.get("samples", 0)) + 1)
            stored[value["deploymentId"]] = days[-int(SETTINGS["historyDays"]):]
        pc.save(HISTORY_FILE, stored)
        _STATE["recorded"] = time.monotonic()
        return len(values)


def _ordinal(value: Any) -> int:
    try:
        from datetime import date
        return date.fromisoformat(str(value)).toordinal()
    except ValueError:
        return 0


def maybe_record() -> None:
    """production.TICK_HOOKS entry: record at most once per interval."""
    if _STATE["recorded"] and time.monotonic() - _STATE["recorded"] < float(SETTINGS["recordIntervalSeconds"]):
        return
    record()


# ------------------------------------------------------------------------- API

def register(router: APIRouter) -> None:
    @router.get("/scorecards")
    def list_scorecards(request: Request, environment: str | None = None, teamId: str | None = None, grade: str | None = None):
        deployments = pc.core().visible_assets(request, pc.deployments(), teamId)
        if environment:
            deployments = [item for item in deployments if item.get("environment") == environment]
        values = scorecards(deployments)
        if grade:
            values = [value for value in values if value["grade"] == grade.upper()]
        return pc.core().plain_json({"evaluatedAt": pc.stamp(), "summary": summary(values), "scorecards": values})

    @router.get("/scorecards/{deployment_id}")
    def one_scorecard(deployment_id: str, request: Request):
        item = pc.deployment(deployment_id)
        if item is None or item.get("state") == "UNDEPLOYED":
            raise HTTPException(404, "Deployment not found")
        pc.core().require_asset(request, item)
        value = scorecards([item])[0]
        return {**value, "history": history().get(deployment_id, [])}
