"""Threshold alert rules with pending periods, deduplication, escalation and silences.

Each rule watches one metric for every target in its scope (a machine, a
deployment, a tracked certificate or an SLO). A breach moves the target's
series OK -> PENDING -> FIRING after ``forSeconds``; recovery moves it back
and resolves the incident. Notifications are sent once per transition
(deduplicated), repeated every ``repeatSeconds`` while unacknowledged, and
escalated to extra channels after ``escalateAfterSeconds``. Active
maintenance windows suppress notifications for targets in their scope.
"""
from __future__ import annotations

import asyncio
import logging
import math
import threading
from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import expiry, maintenance, notifications, ops_common, slo
from . import prod_common as pc

RULES_FILE = "alert-rules.json"
STATE_FILE = "alert-state.json"
INCIDENTS_FILE = "alert-incidents.json"
INCIDENT_LIMIT = 1000
EVAL_LOCK = threading.Lock()
LOG = logging.getLogger(__name__)
LOOP = {"intervalSeconds": 30.0}

# metric -> (target kind, default operator, default threshold, unit, description)
METRICS: dict[str, tuple[str, str, float, str, str]] = {
    "agent-offline": ("plane", ">=", 90, "s", "Seconds since a remote machine's last heartbeat"),
    "cpu-percent": ("plane", ">=", 90, "%", "Machine CPU use"),
    "memory-percent": ("plane", ">=", 90, "%", "Machine memory use"),
    "disk-percent": ("plane", ">=", 90, "%", "Machine disk use"),
    "deployment-unhealthy": ("deployment", ">=", 1, "", "1 when a deployment is UNHEALTHY, UNRESPONSIVE, DEGRADED or STALE"),
    "deployment-failed": ("deployment", ">=", 1, "", "1 when a deployment is FAILED"),
    "starter-disconnected": ("deployment", ">=", 300, "s", "Seconds a starter has had no connection to its server"),
    "runtime-residue": ("residue", ">=", 1, "", "Workers still running for a stopped/undeployed deployment (runtime residue findings)"),
    "error-rate": ("deployment", ">=", 5, "%", "Failed activity events over the window"),
    "latency-p95": ("deployment", ">=", 5000, "ms", "95th percentile activity duration over the window"),
    "no-traffic": ("deployment", "<=", 0, "events", "Activity events over the window (running deployments with activity timing)"),
    "certificate-expiry": ("expiry", "<=", 30, "days", "Days until a tracked certificate or secret expires"),
    "slo-burn-rate": ("slo", ">=", 14.4, "x", "SLO error-budget burn rate over the last hour"),
}
SEVERITIES = ("info", "warning", "critical")


class RuleRequest(BaseModel):
    name: pc.Name = Field(min_length=1, max_length=160)
    metric: str
    operator: Literal[">=", ">", "<=", "<"] | None = None
    threshold: float | None = None
    windowSeconds: int = Field(default=300, ge=60, le=86_400)
    minEvents: int = Field(default=10, ge=1, le=1_000_000)
    forSeconds: int = Field(default=0, ge=0, le=86_400)
    severity: Literal["info", "warning", "critical"] = "warning"
    dataPlaneId: str | None = None
    deploymentId: str | None = None
    teamId: str | None = None
    environment: str | None = None
    channelIds: list[str] = Field(default_factory=list, max_length=20)
    repeatSeconds: int = Field(default=0, ge=0, le=7 * 86_400)
    escalateAfterSeconds: int = Field(default=0, ge=0, le=7 * 86_400)
    escalationChannelIds: list[str] = Field(default_factory=list, max_length=20)
    notifyResolved: bool = True
    enabled: bool = True


class AckRequest(BaseModel):
    comment: str = Field(default="", max_length=1000)


class AssignRequest(BaseModel):
    assignee: str = Field(default="", max_length=200)  # blank: unassign
    comment: str = Field(default="", max_length=1000)


class NoteRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class ResolveRequest(BaseModel):
    rootCause: str = Field(min_length=3, max_length=4000)
    comment: str = Field(default="", max_length=1000)


TIMELINE_LIMIT = 100  # entries per incident; the oldest are dropped
CHANGES_LOOKBACK_SECONDS = 3600
CHANGES_LIMIT = 200
# Set by people through the API; evaluate() never writes them, so the stored copy wins.
OPERATOR_FIELDS = ("acknowledgedAt", "acknowledgedBy", "acknowledgeComment", "assignee", "assignedAt", "assignedBy",
                   "timeline", "rootCause", "resolvedBy")


def add_timeline(incident: dict[str, Any], identity: dict[str, Any], kind: str, text: str) -> dict[str, Any]:
    entry = {"id": pc.new_id(), "at": pc.stamp(), "by": pc.text(identity.get("name") or "unknown", 200), "kind": kind,
             "text": pc.text(text, 4000)}
    incident["timeline"] = pc.bounded([*(incident.get("timeline") or []), entry], TIMELINE_LIMIT)
    return entry


def rules() -> list[dict[str, Any]]:
    return pc.load(RULES_FILE, [])


def compare(value: float, operator: str, threshold: float) -> bool:
    return {">=": value >= threshold, ">": value > threshold, "<=": value <= threshold, "<": value < threshold}[operator]


def cached(cache: dict[str, Any], key: str, load):
    """One load per evaluation pass. `cache.setdefault(key, load())` evaluated
    `load()` for every rule, re-reading the inventory files each time."""
    if key not in cache:
        cache[key] = load()
    return cache[key]


def targets(rule: dict[str, Any], cache: dict[str, Any]) -> list[tuple[str, str, float | None, dict[str, Any]]]:
    """(targetId, targetName, value or None, scope) for every target in the rule's scope."""
    core = pc.core()
    kind = METRICS[rule["metric"]][0]
    metric = rule["metric"]
    output = []
    if kind == "plane":
        planes = cached(cache, "planes", core.data_plane_inventory)
        for plane in planes:
            if rule.get("dataPlaneId") and plane["id"] != rule["dataPlaneId"]:
                continue
            scope = {"dataPlaneId": plane["id"]}
            if metric == "agent-offline":
                if plane["id"] == "localhost":
                    continue
                age = pc.age_seconds(plane.get("lastHeartbeat"))
                value = 10 ** 9 if age is None else age
                if plane.get("status") == "OFFLINE":
                    value = max(value, float(rule["threshold"]))
            else:
                key = {"cpu-percent": "cpuPercent", "memory-percent": "memoryPercent", "disk-percent": "diskPercent"}[metric]
                reported = ((plane.get("telemetry") or {}).get("system") or {}).get(key, plane.get(key))
                value = float(reported) if isinstance(reported, (int, float)) and not isinstance(reported, bool) else None
            output.append((plane["id"], plane.get("name") or plane["id"], value, scope))
    elif kind == "deployment":
        for item in cached(cache, "deployments", pc.deployments):
            if rule.get("deploymentId") and item["id"] != rule["deploymentId"]:
                continue
            if rule.get("dataPlaneId") and pc.plane_of(item) != rule["dataPlaneId"]:
                continue
            if rule.get("teamId") and item.get("teamId", core.TECHNOLOGY_TEAM_ID) != rule["teamId"]:
                continue
            if rule.get("environment") and item.get("environment") != rule["environment"]:
                continue
            scope = {"deploymentId": item["id"], "dataPlaneId": pc.plane_of(item)}
            value: float | None = None
            if metric == "deployment-unhealthy":
                value = 1.0 if item.get("state") == "RUNNING" and core.deployment_health(item)["status"] in core.HEALTH_ATTENTION_STATUSES else 0.0
            elif metric == "deployment-failed":
                value = 1.0 if item.get("state") == "FAILED" else 0.0
            elif metric == "starter-disconnected":
                lost = ops_common.reconnecting(item)
                running = item.get("state") == "RUNNING"
                value = float(lost[0]["seconds"]) if lost else None if running and not ops_common.status_known(item) else 0.0
            else:
                if item.get("state") != "RUNNING" or item["id"] not in cached(cache, "metricsEnabled", pc.metrics_enabled_deployments):
                    value = None
                else:
                    stats = pc.activity_window([item["id"]], pc.window_since(int(rule.get("windowSeconds") or 300)))
                    if metric == "no-traffic":
                        value = float(stats["count"])
                    elif stats["count"] >= int(rule.get("minEvents") or 1):
                        value = stats["errorRatePercent"] if metric == "error-rate" else stats["p95Ms"]
            output.append((item["id"], item.get("application") or item["id"], value, scope))
    elif kind == "expiry":
        for item in cached(cache, "expiry", expiry.inventory):
            if rule.get("dataPlaneId") and item.get("dataPlaneId") != rule["dataPlaneId"]:
                continue
            if rule.get("deploymentId") and item.get("deploymentId") != rule["deploymentId"]:
                continue
            scope = {"deploymentId": item.get("deploymentId"), "dataPlaneId": item.get("dataPlaneId")}
            output.append((item["id"], item.get("name") or item["id"], item.get("daysRemaining"), scope))
    elif kind == "residue":
        from . import runtime_residue  # imported here: runtime_residue -> change_control -> promotions -> alert_rules
        counts: dict[str, list[Any]] = {}
        for finding in cached(cache, "residue", runtime_residue.findings):
            if finding["severity"] == "info" or not finding.get("deploymentId"):
                continue
            if rule.get("deploymentId") and finding["deploymentId"] != rule["deploymentId"]:
                continue
            if rule.get("dataPlaneId") and finding.get("dataPlaneId") != rule["dataPlaneId"]:
                continue
            if rule.get("teamId") and finding.get("teamId") != rule["teamId"]:
                continue
            if rule.get("environment") and finding.get("environment") != rule["environment"]:
                continue
            entry = counts.setdefault(finding["deploymentId"], [finding.get("application") or finding["deploymentId"], 0, finding.get("dataPlaneId")])
            entry[1] += 1
        # One series per active deployment (0 when clean) so incidents resolve when the residue is gone.
        for item in cached(cache, "deployments", pc.deployments):
            if item["id"] in counts or (rule.get("deploymentId") and item["id"] != rule["deploymentId"]):
                continue
            if (rule.get("dataPlaneId") and pc.plane_of(item) != rule["dataPlaneId"]) or \
                    (rule.get("teamId") and item.get("teamId", core.TECHNOLOGY_TEAM_ID) != rule["teamId"]) or \
                    (rule.get("environment") and item.get("environment") != rule["environment"]):
                continue
            counts[item["id"]] = [item.get("application") or item["id"], 0, pc.plane_of(item)]
        for deployment_id, (name, count, plane) in counts.items():
            output.append((deployment_id, name, float(count), {"deploymentId": deployment_id, "dataPlaneId": plane}))
    elif kind == "slo":
        for definition in slo.slos():
            if rule.get("deploymentId") and definition.get("deploymentId") != rule["deploymentId"]:
                continue
            scope = {"deploymentId": definition.get("deploymentId")}
            output.append((definition["id"], definition.get("name") or definition["id"], slo.burn_rate(definition["id"]), scope))
    return output


def severity_event(rule: dict[str, Any], incident: dict[str, Any], phase: str) -> dict[str, Any]:
    unit = METRICS[rule["metric"]][3]
    verb = {"firing": "FIRING", "repeat": "STILL FIRING", "escalation": "ESCALATED", "resolved": "RESOLVED"}[phase]
    return {"kind": "alert", "severity": "info" if phase == "resolved" else rule.get("severity", "warning"),
            "title": f"{verb}: {rule['name']} — {incident['targetName']}",
            "text": f"{incident['resolution']}." if phase == "resolved" and incident.get("resolution") and not incident.get("resolvedBy")
                    else f"{rule['metric']} is {incident.get('lastValue')}{unit} ({rule['operator']} {rule['threshold']}{unit}).",
            "fields": {"Rule": rule["name"], "Target": incident["targetName"], "Incident": incident["id"], "Started": incident["startedAt"],
                       **({"Resolved": incident.get("resolvedAt")} if phase == "resolved" else {})},
            "alert": {"ruleId": rule["id"], "metric": rule["metric"], "phase": phase, "targetId": incident["targetId"],
                      "severity": rule.get("severity", "warning"),
                      "value": incident.get("lastValue"), "threshold": rule["threshold"]}}


def send(rule: dict[str, Any], incident: dict[str, Any], phase: str, channel_ids: list[str], scope: dict[str, Any]) -> None:
    window = maintenance.suppressing(deployment_id=scope.get("deploymentId"), plane_id=scope.get("dataPlaneId"))
    record = {"at": pc.stamp(), "phase": phase, "channels": list(channel_ids)}
    if window is not None:
        record.update(suppressed=True, maintenanceWindowId=window.get("id"))
        incident["silenced"] = True
        if phase in {"firing", "escalation"}:
            incident["unsent"] = phase  # sent when the window ends and the problem is still there
    else:
        incident.pop("unsent", None)
        if channel_ids:
            record["deliveryIds"] = notifications.enqueue(channel_ids, severity_event(rule, incident, phase))
    incident.setdefault("notifications", []).append(record)
    incident["notifications"] = pc.bounded(incident["notifications"], 50)


def told_channels(incident: dict[str, Any]) -> list[str]:
    """Every channel that was told about this incident."""
    return list(dict.fromkeys(channel for record in incident.get("notifications") or [] if not record.get("suppressed")
                              for channel in record.get("channels") or []))


def close_without_target(incident: dict[str, Any], rule: dict[str, Any] | None, resolution: str) -> None:
    """The rule or its target is gone: whoever was told about the problem is told that it ended,
    so that an incident service does not keep it open for ever."""
    incident.update(status="RESOLVED", resolvedAt=pc.stamp(), resolution=resolution)
    rule = rule or {"id": incident["ruleId"], "name": incident.get("ruleName"), "metric": incident.get("metric"), "threshold": incident.get("threshold"),
                    "operator": incident.get("operator"), "severity": incident.get("severity", "warning")}
    channels = told_channels(incident)
    if channels and rule.get("notifyResolved", True) and rule.get("metric") in METRICS:
        send(rule, incident, "resolved", channels, incident.get("scope") or {})


def evaluate() -> dict[str, Any]:
    """Evaluate every enabled rule once and apply state transitions."""
    with EVAL_LOCK:
        cache: dict[str, Any] = {}
        definitions = [rule for rule in rules() if rule.get("enabled", True) and rule.get("metric") in METRICS]
        with pc.core().STATE_LOCK:
            states = pc.load(STATE_FILE, {})
            incidents = pc.load(INCIDENTS_FILE, [])
        by_id = {incident["id"]: incident for incident in incidents}
        current = pc.utcnow()
        seen, summary = set(), {"rules": len(definitions), "firing": 0, "pending": 0, "transitions": []}
        for rule in definitions:
            try:
                observed = targets(rule, cache)
            except Exception as error:
                LOG.exception("Alert rule %s failed", rule.get("id"))
                summary["transitions"].append({"ruleId": rule["id"], "error": type(error).__name__})
                continue
            for target_id, target_name, value, scope in observed:
                key = f"{rule['id']}|{target_id}"
                seen.add(key)
                series = states.get(key) or {"ruleId": rule["id"], "targetId": target_id, "state": "OK"}
                series.update(targetName=target_name, value=value, evaluatedAt=pc.stamp(), scope=scope)
                incident = by_id.get(series.get("incidentId") or "")
                if series["state"] == "FIRING" and incident is not None and incident.get("status") != "FIRING":
                    # Resolved by an operator: a breach that continues opens a new incident.
                    series.update(state="OK", since=None, incidentId=None)
                    incident = None
                breach = value is not None and compare(float(value), rule["operator"], float(rule["threshold"]))
                if value is None and series["state"] != "FIRING":
                    series["state"] = "NO_DATA"
                elif value is None and rule["metric"] == "starter-disconnected":
                    pass  # no report for a while (such as a restart of the Control Plane) is not a connection that came back
                elif breach:
                    if series["state"] in {"OK", "NO_DATA"}:
                        series.update(state="PENDING", since=current.isoformat())
                    if series["state"] == "PENDING" and (current - (pc.parse_time(series.get("since")) or current)).total_seconds() >= int(rule.get("forSeconds") or 0):
                        incident = {"id": pc.new_id(), "ruleId": rule["id"], "ruleName": rule["name"], "metric": rule["metric"],
                                    "severity": rule.get("severity", "warning"), "targetId": target_id, "targetName": target_name,
                                    "scope": scope, "status": "FIRING", "startedAt": pc.stamp(), "firingSince": current.isoformat(),
                                    "peakValue": value, "lastValue": value, "threshold": rule["threshold"], "operator": rule["operator"],
                                    "teamId": rule.get("teamId")}
                        incidents.append(incident)
                        by_id[incident["id"]] = incident
                        series.update(state="FIRING", incidentId=incident["id"], lastNotifiedAt=current.isoformat())
                        send(rule, incident, "firing", rule.get("channelIds") or [], scope)
                        summary["transitions"].append({"ruleId": rule["id"], "targetId": target_id, "to": "FIRING"})
                    elif series["state"] == "FIRING" and incident is not None:
                        incident["lastValue"] = value
                        try:
                            worse = compare(float(value), rule["operator"], float(incident.get("peakValue")))
                        except (TypeError, ValueError):
                            worse = True
                        if worse:
                            incident["peakValue"] = value
                        firing_for = (current - (pc.parse_time(incident.get("firingSince")) or current)).total_seconds()
                        quiet = (current - (pc.parse_time(series.get("lastNotifiedAt")) or current)).total_seconds()
                        if not incident.get("acknowledgedAt"):
                            if incident.get("unsent") and maintenance.suppressing(
                                    deployment_id=scope.get("deploymentId"), plane_id=scope.get("dataPlaneId")) is None:
                                channels = (rule.get("escalationChannelIds") or []) if incident["unsent"] == "escalation" else []
                                send(rule, incident, incident["unsent"], channels + (rule.get("channelIds") or []), scope)
                                series["lastNotifiedAt"] = current.isoformat()
                            elif rule.get("channelIds") and incident.get("notifications") and not any(
                                    record.get("channels") for record in incident["notifications"]):
                                send(rule, incident, "firing", rule["channelIds"], scope)  # the rule got its first channel meanwhile
                                series["lastNotifiedAt"] = current.isoformat()
                            elif int(rule.get("escalateAfterSeconds") or 0) and not incident.get("escalated") and firing_for >= int(rule["escalateAfterSeconds"]):
                                incident["escalated"] = True
                                send(rule, incident, "escalation", (rule.get("escalationChannelIds") or []) + (rule.get("channelIds") or []), scope)
                                series["lastNotifiedAt"] = current.isoformat()
                            elif int(rule.get("repeatSeconds") or 0) and quiet >= int(rule["repeatSeconds"]):
                                send(rule, incident, "repeat", rule.get("channelIds") or [], scope)
                                series["lastNotifiedAt"] = current.isoformat()
                else:
                    if series["state"] == "FIRING" and incident is not None:
                        resolve(rule, incident, value, scope)
                        summary["transitions"].append({"ruleId": rule["id"], "targetId": target_id, "to": "RESOLVED"})
                    series.update(state="OK" if value is not None else "NO_DATA", since=None, incidentId=None)
                states[key] = series
                summary["firing"] += series["state"] == "FIRING"
                summary["pending"] += series["state"] == "PENDING"
        stored_rules = {rule["id"]: rule for rule in rules()}
        active_rules = {rule["id"] for rule in definitions}
        for key in [key for key in states if key not in seen]:
            series = states.pop(key)
            incident = by_id.get(series.get("incidentId") or "")
            if incident is not None and incident.get("status") == "FIRING":
                close_without_target(incident, stored_rules.get(series["ruleId"]),
                                     "Target removed" if series["ruleId"] in active_rules and series["ruleId"] in stored_rules else "Rule disabled or deleted")
        with pc.core().STATE_LOCK:
            pc.save(STATE_FILE, states)
            stored = {incident["id"]: incident for incident in pc.load(INCIDENTS_FILE, [])}
            for incident in incidents:
                previous = stored.get(incident["id"])
                if not previous:
                    continue
                # Acknowledgements, assignment, notes and manual resolutions made while this pass ran.
                incident.update({key: previous[key] for key in OPERATOR_FIELDS if key in previous})
                if previous.get("resolvedBy") and previous.get("status") == "RESOLVED" and incident.get("status") == "FIRING":
                    incident.update({key: previous.get(key) for key in ("status", "resolvedAt", "resolution")})
            if len(incidents) > INCIDENT_LIMIT:  # keep every firing incident, drop the oldest resolved ones
                firing = [value for value in incidents if value.get("status") == "FIRING"]
                resolved = [value for value in incidents if value.get("status") != "FIRING"]
                room = max(0, INCIDENT_LIMIT - len(firing))
                incidents = (resolved[len(resolved) - room:] if room else []) + firing
            pc.save(INCIDENTS_FILE, incidents)
        summary["evaluatedAt"] = pc.stamp()
        return summary


def resolve(rule: dict[str, Any], incident: dict[str, Any], value: Any, scope: dict[str, Any]) -> None:
    incident.update(status="RESOLVED", resolvedAt=pc.stamp(), lastValue=value)
    if rule.get("notifyResolved", True):
        send(rule, incident, "resolved", rule.get("channelIds") or [], scope)


def incident_deployments(incident: dict[str, Any]) -> list[dict[str, Any]]:
    """Deployments an incident affects: its deployment, or every deployment on its machine."""
    scope = incident.get("scope") or {}
    every = pc.core().read_json(pc.core().DEPLOYMENTS_FILE, [])
    if scope.get("deploymentId"):
        return [item for item in every if item.get("id") == scope["deploymentId"]]
    if scope.get("dataPlaneId"):
        return [item for item in every if pc.plane_of(item) == scope["dataPlaneId"] and item.get("state") != "UNDEPLOYED"]
    return []


def what_changed(incident: dict[str, Any], lookback_seconds: int = CHANGES_LOOKBACK_SECONDS) -> dict[str, Any]:
    """Audit events and deployment revisions for the affected deployments (and machine) in the hour before firing."""
    core = pc.core()
    fired = pc.parse_time(incident.get("firingSince")) or pc.parse_time(incident.get("startedAt")) or pc.utcnow()
    since = fired - timedelta(seconds=max(60, int(lookback_seconds)))
    deployments = incident_deployments(incident)
    names = {item["id"]: item.get("application") or item["id"] for item in deployments}
    plane = (incident.get("scope") or {}).get("dataPlaneId")
    targets = set(names) | ({plane} if plane else set())

    def inside(value: Any) -> bool:
        moment = pc.parse_time(value)
        return moment is not None and since <= moment <= fired

    changes = []
    for event in core.read_json(core.AUDIT_FILE, []):
        if event.get("target") in targets and inside(event.get("time")):
            changes.append({"source": "audit", "time": event.get("time"), "action": event.get("action"), "target": event.get("target"),
                            "application": names.get(event.get("target")), "actor": event.get("actor"),
                            "outcome": event.get("outcome"), "detail": pc.text(event.get("detail"), 500)})
    for revision in core.read_json(core.REVISIONS_FILE, []):
        if revision.get("assetType") == "deployment" and revision.get("assetId") in names and inside(revision.get("time")):
            snapshot = revision.get("snapshot") or {}
            changes.append({"source": "revision", "time": revision.get("time"), "action": revision.get("action"),
                            "target": revision.get("assetId"), "application": names.get(revision.get("assetId")),
                            "actor": revision.get("actor"), "revision": revision.get("revision"),
                            "detail": pc.text(revision.get("detail") or ", ".join(f"{key}={snapshot[key]}" for key in
                                                                                  ("packageId", "environment", "instances", "state")
                                                                                  if snapshot.get(key) is not None), 500)})
    changes.sort(key=lambda value: pc.parse_time(value.get("time")) or fired, reverse=True)
    return {"incidentId": incident.get("id"), "since": since.isoformat(), "until": fired.isoformat(),
            "deployments": [{"id": key, "application": value} for key, value in names.items()], "dataPlaneId": plane,
            "changes": changes[:CHANGES_LIMIT], "truncated": len(changes) > CHANGES_LIMIT}


def firing_for_deployments(deployment_ids: list[str]) -> list[dict[str, Any]]:
    wanted = set(deployment_ids)
    return [incident for incident in pc.load(INCIDENTS_FILE, []) if incident.get("status") == "FIRING"
            and ((incident.get("scope") or {}).get("deploymentId") in wanted)]


async def loop() -> None:
    while True:
        await asyncio.sleep(LOOP["intervalSeconds"])
        try:
            await asyncio.to_thread(evaluate)
        except Exception:
            LOG.exception("Alert rule evaluation failed")


def validated(payload: RuleRequest) -> dict[str, Any]:
    if payload.metric not in METRICS:
        raise HTTPException(422, f"Unsupported metric. Choose one of: {', '.join(METRICS)}")
    kind, operator, threshold, _, _ = METRICS[payload.metric]
    if payload.threshold is not None and not math.isfinite(payload.threshold):
        raise HTTPException(422, "threshold must be a finite number")
    known = {value["id"] for value in notifications.channels()}
    unknown = [value for value in payload.channelIds + payload.escalationChannelIds if value not in known]
    if unknown:
        raise HTTPException(404, f"Unknown notification channels: {', '.join(unknown[:5])}")
    if payload.dataPlaneId and not any(plane["id"] == payload.dataPlaneId for plane in pc.core().data_plane_inventory()):
        raise HTTPException(404, "Data plane not found")
    if payload.deploymentId and pc.deployment(payload.deploymentId) is None:
        raise HTTPException(404, "Deployment not found")
    value = payload.model_dump()
    value.update(operator=payload.operator or operator, threshold=float(threshold if payload.threshold is None else payload.threshold),
                 targetKind=kind)
    return value


def register(router: APIRouter) -> None:
    @router.get("/alert-metrics")
    def list_metrics(request: Request):
        pc.require_technology(request)
        return [{"metric": name, "targetKind": kind, "operator": operator, "threshold": threshold, "unit": unit, "description": text}
                for name, (kind, operator, threshold, unit, text) in METRICS.items()]

    @router.get("/alert-rules")
    def list_rules(request: Request):
        pc.require_technology(request)
        states = pc.load(STATE_FILE, {})
        output = []
        for rule in rules():
            series = [value for value in states.values() if value.get("ruleId") == rule["id"]]
            output.append({**rule, "series": len(series), "firing": sum(value.get("state") == "FIRING" for value in series),
                           "pending": sum(value.get("state") == "PENDING" for value in series)})
        return output

    @router.post("/alert-rules")
    def create_rule(payload: RuleRequest, request: Request):
        identity = pc.require_technology(request)
        item = {"id": pc.new_id(), **validated(payload), "createdBy": identity.get("name"), "createdAt": pc.stamp()}
        with pc.core().STATE_LOCK:
            values = rules()
            if len(values) >= 500:
                raise HTTPException(409, "At most 500 alert rules can be defined")
            values.append(item)
            pc.save(RULES_FILE, values)
        pc.audit("alert-rule.create", item["id"], f"{item['name']}: {item['metric']} {item['operator']} {item['threshold']}", identity=identity)
        return item

    @router.post("/alert-rules/preview")
    def preview_rule(payload: RuleRequest, request: Request):
        """What a rule would find now, before it is saved: nothing is stored and nobody is notified."""
        pc.require_technology(request)
        rule = {"id": "preview", **validated(payload)}
        with pc.batch():
            observed = targets(rule, {})
        rows = [{"targetId": target_id, "name": name, "value": value,
                 "breach": value is not None and compare(float(value), rule["operator"], float(rule["threshold"]))}
                for target_id, name, value, _ in observed]
        rows.sort(key=lambda row: (not row["breach"], row["value"] is None, str(row["name"]).casefold()))
        return {"operator": rule["operator"], "threshold": rule["threshold"], "unit": METRICS[rule["metric"]][3], "targets": len(rows),
                "breaches": sum(row["breach"] for row in rows), "noData": sum(row["value"] is None for row in rows), "items": rows[:100]}

    @router.put("/alert-rules/{rule_id}")
    def update_rule(rule_id: str, payload: RuleRequest, request: Request):
        identity = pc.require_technology(request)
        with pc.core().STATE_LOCK:
            values = rules()
            item = next((value for value in values if value.get("id") == rule_id), None)
            if item is None:
                raise HTTPException(404, "Alert rule not found")
            item.update(validated(payload), updatedAt=pc.stamp(), updatedBy=identity.get("name"))
            pc.save(RULES_FILE, values)
        pc.audit("alert-rule.update", rule_id, f"{item['name']}: {item['metric']} {item['operator']} {item['threshold']}", identity=identity)
        return item

    @router.delete("/alert-rules/{rule_id}")
    def delete_rule(rule_id: str, request: Request):
        identity = pc.require_technology(request)
        with pc.core().STATE_LOCK:
            values = rules()
            remaining = [value for value in values if value.get("id") != rule_id]
            if len(remaining) == len(values):
                raise HTTPException(404, "Alert rule not found")
            pc.save(RULES_FILE, remaining)
        pc.audit("alert-rule.delete", rule_id, identity=identity)
        return {"deleted": True, "id": rule_id}

    @router.post("/alert-rules/evaluate")
    def evaluate_now(request: Request):
        pc.require_technology(request)
        return evaluate()

    @router.get("/alert-incidents")
    def list_incidents(request: Request, status: str | None = None, limit: int = 200):
        pc.require_technology(request)
        values = [value for value in pc.load(INCIDENTS_FILE, []) if not status or value.get("status") == status.upper()]
        return list(reversed(values))[:min(max(limit, 1), INCIDENT_LIMIT)]

    @router.post("/alert-incidents/{incident_id}/acknowledge")
    def acknowledge(incident_id: str, request: Request, payload: AckRequest | None = None):
        identity = pc.require_technology(request)
        payload = payload or AckRequest()
        with pc.core().STATE_LOCK:
            values = pc.load(INCIDENTS_FILE, [])
            incident = next((value for value in values if value.get("id") == incident_id), None)
            if incident is None:
                raise HTTPException(404, "Incident not found")
            if incident.get("status") != "FIRING":
                raise HTTPException(409, "Only firing incidents can be acknowledged")
            incident.update(acknowledgedAt=pc.stamp(), acknowledgedBy=identity.get("name"), acknowledgeComment=payload.comment)
            add_timeline(incident, identity, "acknowledge", payload.comment or "Acknowledged")
            pc.save(INCIDENTS_FILE, values)
        pc.audit("alert-incident.acknowledge", incident_id, payload.comment, identity=identity)
        return incident

    def change_incident(incident_id: str, mutate) -> dict[str, Any]:
        with pc.core().STATE_LOCK:
            values = pc.load(INCIDENTS_FILE, [])
            incident = next((value for value in values if value.get("id") == incident_id), None)
            if incident is None:
                raise HTTPException(404, "Incident not found")
            mutate(incident)
            pc.save(INCIDENTS_FILE, values)
            return incident

    @router.get("/alert-incidents/{incident_id}")
    def get_incident(incident_id: str, request: Request):
        pc.require_technology(request)
        incident = next((value for value in pc.load(INCIDENTS_FILE, []) if value.get("id") == incident_id), None)
        if incident is None:
            raise HTTPException(404, "Incident not found")
        return incident

    @router.get("/alert-incidents/{incident_id}/changes")
    def incident_changes(incident_id: str, request: Request, lookbackMinutes: int = 60):
        """What changed: audit events and revisions of the affected deployments before the incident fired."""
        pc.require_technology(request)
        incident = next((value for value in pc.load(INCIDENTS_FILE, []) if value.get("id") == incident_id), None)
        if incident is None:
            raise HTTPException(404, "Incident not found")
        return what_changed(incident, max(1, min(lookbackMinutes, 24 * 60)) * 60)

    @router.post("/alert-incidents/{incident_id}/assign")
    def assign(incident_id: str, payload: AssignRequest, request: Request):
        identity = pc.require_technology(request)
        assignee = pc.text(payload.assignee, 200)

        def apply(incident: dict[str, Any]) -> None:
            if incident.get("status") != "FIRING":
                raise HTTPException(409, "Only firing incidents can be assigned")
            if assignee:
                incident.update(assignee=assignee, assignedAt=pc.stamp(), assignedBy=identity.get("name"))
            else:
                for key in ("assignee", "assignedAt", "assignedBy"):
                    incident.pop(key, None)
            add_timeline(incident, identity, "assign", (f"Assigned to {assignee}" if assignee else "Unassigned")
                         + (f": {payload.comment}" if payload.comment else ""))

        incident = change_incident(incident_id, apply)
        pc.audit("alert-incident.assign", incident_id, assignee or "unassigned", identity=identity)
        return incident

    @router.post("/alert-incidents/{incident_id}/notes")
    def add_note(incident_id: str, payload: NoteRequest, request: Request):
        """Append a note to the incident timeline (firing or resolved; notes are never edited)."""
        identity = pc.require_technology(request)
        if not payload.text.strip():
            raise HTTPException(422, "A note needs text")
        incident = change_incident(incident_id, lambda value: add_timeline(value, identity, "note", payload.text))
        pc.audit("alert-incident.note", incident_id, pc.text(payload.text, 200), identity=identity)
        return incident

    @router.post("/alert-incidents/{incident_id}/resolve")
    def resolve_manually(incident_id: str, payload: ResolveRequest, request: Request):
        """Resolve a firing incident with its root cause. A breach that continues opens a new incident."""
        identity = pc.require_technology(request)
        root_cause = payload.rootCause.strip()
        if len(root_cause) < 3:
            raise HTTPException(422, "Describe the root cause")

        def apply(incident: dict[str, Any]) -> None:
            if incident.get("status") != "FIRING":
                raise HTTPException(409, "Only firing incidents can be resolved")
            incident.update(status="RESOLVED", resolvedAt=pc.stamp(), resolvedBy=identity.get("name"),
                            resolution="Resolved manually", rootCause=root_cause)
            add_timeline(incident, identity, "resolve", f"Root cause: {root_cause}" + (f" — {payload.comment}" if payload.comment else ""))

        incident = change_incident(incident_id, apply)
        with pc.core().STATE_LOCK:
            states = pc.load(STATE_FILE, {})
            for series in states.values():
                if series.get("incidentId") == incident_id:
                    series.update(state="OK", since=None, incidentId=None)
            pc.save(STATE_FILE, states)
        rule = next((value for value in rules() if value.get("id") == incident.get("ruleId")), None)
        if rule is not None and rule.get("notifyResolved", True) and rule.get("metric") in METRICS:
            try:  # closes the PagerDuty/Opsgenie incident the trigger opened
                send(rule, incident, "resolved", rule.get("channelIds") or [], incident.get("scope") or {})
                change_incident(incident_id, lambda value: value.update(notifications=incident.get("notifications")))
            except Exception:
                LOG.exception("Resolve notification failed for incident %s", incident_id)
        pc.audit("alert-incident.resolve", incident_id, root_cause, identity=identity)
        return incident
