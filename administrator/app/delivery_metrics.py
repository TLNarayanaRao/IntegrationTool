"""Delivery performance (DORA) metrics from the Control Plane's own records.

Per environment, over a window of days:

* **Deployment frequency** - version changes of deployments (first deployments,
  upgrades, promotions and rollouts) from the deployment revision history.
* **Lead time for changes** - from the commit time a CI release supplied
  (``source.committedAt``), otherwise from the package upload, to the change.
* **Change failure rate** - changes that were rolled back (a revert, or a
  change back to the previous version) or whose staged rollout failed.
* **Time to restore** - from a failed change to its rollback, and the mean
  time to resolve alert incidents.

Each metric is rated Elite / High / Medium / Low with the DORA thresholds.
Rollback detection is a heuristic over retained revisions (the newest 10,000).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from . import alert_rules, rollouts
from . import prod_common as pc

FAILED_ROLLOUTS = {"FAILED", "ROLLED_BACK", "ROLLBACK_FAILED"}
BAND_ORDER = ["elite", "high", "medium", "low"]


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    value = ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2
    return round(value, 2)


def _p90(values: list[float]) -> float | None:
    return pc.percentile(sorted(values), 0.9) if values else None


def change_events() -> list[dict[str, Any]]:
    """Every version change of every deployment in the retained revision history, oldest first."""
    core = pc.core()
    revisions = [value for value in core.read_json(core.REVISIONS_FILE, []) if value.get("assetType") == "deployment"]
    revisions.sort(key=lambda value: pc.parse_time(value.get("time")) or pc.utcnow())
    current = {item["id"]: item for item in core.read_json(core.DEPLOYMENTS_FILE, []) if item.get("id")}
    stacks: dict[str, list[str]] = defaultdict(list)
    last_event: dict[str, dict[str, Any]] = {}
    after_revert: set[str] = set()
    events: list[dict[str, Any]] = []
    for revision in revisions:
        deployment_id = str(revision.get("assetId") or "")
        moment = pc.parse_time(revision.get("time"))
        if not deployment_id or moment is None:
            continue
        snapshot = revision.get("snapshot") or {}
        action = revision.get("action")
        if action == "deployment.revert":
            previous = last_event.get(deployment_id)
            if previous is not None and not previous["failed"]:
                previous.update(failed=True, restoredAt=moment, failure="reverted")
            after_revert.add(deployment_id)
            continue
        package_id = snapshot.get("packageId")
        if action not in {"application.deploy", "deployment.configuration", "deployment.restore"} or not package_id:
            continue
        stack = stacks[deployment_id]
        if deployment_id in after_revert:
            after_revert.discard(deployment_id)
            if not stack or stack[-1] != package_id:
                stack.append(package_id)
            continue
        if stack and stack[-1] == package_id:
            continue  # configuration change without a new version
        if len(stack) >= 2 and stack[-2] == package_id:
            previous = last_event.get(deployment_id)
            if previous is not None and not previous["failed"]:
                previous.update(failed=True, restoredAt=moment, failure="rolled back")
            stack.append(package_id)
            continue  # a rollback restores service; it is not a new change
        stack.append(package_id)
        item = current.get(deployment_id) or {}
        event = {"time": moment, "deploymentId": deployment_id, "packageId": package_id,
                 "environment": snapshot.get("environment") or item.get("environment") or "unknown",
                 "teamId": revision.get("teamId") or item.get("teamId") or pc.core().TECHNOLOGY_TEAM_ID,
                 "application": item.get("applicationName") or item.get("application") or deployment_id,
                 "first": action == "application.deploy", "failed": False, "restoredAt": None, "failure": None}
        events.append(event)
        last_event[deployment_id] = event
    _mark_failed_rollouts(events)
    return events


def _mark_failed_rollouts(events: list[dict[str, Any]]) -> None:
    by_deployment: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        by_deployment[event["deploymentId"]].append(event)
    for rollout in rollouts.rollouts():
        if rollout.get("status") not in FAILED_ROLLOUTS:
            continue
        opened = pc.parse_time(rollout.get("createdAt"))
        closed = pc.parse_time(rollout.get("finishedAt") or rollout.get("updatedAt")) or pc.utcnow()
        if opened is None:
            continue
        for deployment_id, entry in (rollout.get("deployments") or {}).items():
            if entry.get("status") not in {"UPGRADED", "FAILED", "ROLLED_BACK", "ROLLBACK_FAILED", "ROLLBACK_SKIPPED"}:
                continue
            for event in by_deployment.get(deployment_id, []):
                if event["packageId"] == rollout.get("targetPackageId") and opened - timedelta(minutes=1) <= event["time"] <= closed + timedelta(minutes=1):
                    if not event["failed"]:
                        restored = pc.parse_time(entry.get("rolledBackAt")) if entry.get("status") == "ROLLED_BACK" else None
                        event.update(failed=True, restoredAt=restored, failure=f"rollout {rollout.get('status')}")


def _starts(team_id: str) -> dict[str, Any]:
    """Earliest known start of each package version: CI commit time, else upload time."""
    core = pc.core()
    output = {}
    for package in core.package_inventory():
        if package.get("teamId", core.TECHNOLOGY_TEAM_ID) == team_id or team_id == "*":
            moment = pc.parse_time(package.get("receivedAt"))
            if moment:
                output[(package.get("teamId", core.TECHNOLOGY_TEAM_ID), package.get("packageId"))] = moment
    try:
        from . import releases
        for release in releases.releases():
            committed = pc.parse_time((release.get("source") or {}).get("committedAt"))
            key = (release.get("teamId"), release.get("packageId"))
            if committed and (key not in output or committed < output[key]):
                output[key] = committed
    except Exception:  # pragma: no cover - releases not installed
        pass
    return output


def band(metric: str, value: float | None) -> str | None:
    if value is None:
        return None
    limits = {"deploymentFrequency": None, "leadTimeHours": (24, 168, 720), "changeFailureRatePercent": (5, 10, 15),
              "timeToRestoreHours": (1, 24, 168)}[metric]
    if limits is None:  # deployments per day: >=1/day elite, >=1/week high, >=1/month medium
        return "elite" if value >= 1 else "high" if value >= 1 / 7 else "medium" if value >= 1 / 30 else "low"
    elite, high, medium = limits
    return "elite" if value < elite or (metric == "changeFailureRatePercent" and value <= elite) else \
        "high" if value <= high else "medium" if value <= medium else "low"


def summarize(events: list[dict[str, Any]], days: int, starts: dict[Any, Any]) -> dict[str, Any]:
    count = len(events)
    leads = []
    for event in events:
        start = starts.get((event["teamId"], event["packageId"]))
        if start is not None and event["time"] >= start:
            leads.append((event["time"] - start).total_seconds() / 3600)
    failed = [event for event in events if event["failed"]]
    restores = [(event["restoredAt"] - event["time"]).total_seconds() / 3600 for event in failed
                if event.get("restoredAt") and event["restoredAt"] >= event["time"]]
    per_day = count / max(1, days)
    output = {"deployments": count, "firstDeployments": sum(1 for event in events if event["first"]),
              "perDay": round(per_day, 3), "perWeek": round(per_day * 7, 2),
              "leadTimeHours": {"median": _median(leads), "p90": _p90(leads), "samples": len(leads)},
              "changeFailureRatePercent": round(len(failed) * 100 / count, 2) if count else None,
              "failedChanges": len(failed),
              "timeToRestoreHours": {"median": _median(restores), "samples": len(restores)}}
    output["bands"] = {"deploymentFrequency": band("deploymentFrequency", per_day) if count else "low",
                       "leadTimeHours": band("leadTimeHours", output["leadTimeHours"]["median"]),
                       "changeFailureRatePercent": band("changeFailureRatePercent", output["changeFailureRatePercent"]),
                       "timeToRestoreHours": band("timeToRestoreHours", output["timeToRestoreHours"]["median"])}
    rated = [value for value in output["bands"].values() if value]
    output["bands"]["overall"] = max(rated, key=BAND_ORDER.index) if rated else None
    return output


def incident_summary(identity: dict[str, Any], since, team_id: str | None) -> dict[str, Any]:
    core = pc.core()
    owners = {item["id"]: item.get("teamId", core.TECHNOLOGY_TEAM_ID) for item in core.read_json(core.DEPLOYMENTS_FILE, []) if item.get("id")}
    wanted = team_id if team_id else (None if pc.is_technology(identity) else identity.get("teamId"))
    values = []
    for incident in pc.load(alert_rules.INCIDENTS_FILE, []):
        owner = incident.get("teamId") or owners.get((incident.get("scope") or {}).get("deploymentId") or "")
        if wanted and owner != wanted:
            continue
        if not wanted and not pc.is_technology(identity):
            continue
        values.append(incident)
    resolved = []
    for incident in values:
        opened, closed = pc.parse_time(incident.get("startedAt")), pc.parse_time(incident.get("resolvedAt"))
        if opened and closed and closed >= since and closed >= opened:
            resolved.append((closed - opened).total_seconds() / 60)
    return {"resolved": len(resolved), "open": sum(1 for value in values if value.get("status") == "FIRING"),
            "meanMinutesToResolve": round(sum(resolved) / len(resolved), 1) if resolved else None,
            "medianMinutesToResolve": _median(resolved)}


def report(identity: dict[str, Any], days: int = 30, environment: str | None = None, team_id: str | None = None,
           application: str | None = None) -> dict[str, Any]:
    days = max(1, min(int(days), 365))
    if team_id and not pc.is_technology(identity) and team_id != identity.get("teamId"):
        raise HTTPException(403, "A delivery team can read only its own delivery metrics")
    scope_team = team_id or (None if pc.is_technology(identity) else identity.get("teamId"))
    since = pc.utcnow() - timedelta(days=days)
    events = [event for event in change_events() if event["time"] >= since
              and (not scope_team or event["teamId"] == scope_team)
              and (not environment or event["environment"] == environment)
              and (not application or event["application"] == application)]
    starts = _starts(scope_team or "*")
    environments = defaultdict(list)
    for event in events:
        environments[event["environment"]].append(event)
    weeks = []
    for index in range(min(52, (days + 6) // 7)):
        end = pc.utcnow() - timedelta(days=7 * index)
        begin = end - timedelta(days=7)
        bucket = [event for event in events if begin <= event["time"] < end]
        weeks.append({"weekStart": begin.date().isoformat(), "deployments": len(bucket), "failed": sum(1 for event in bucket if event["failed"])})
    recent = [{"time": pc.stamp(event["time"]), "deploymentId": event["deploymentId"], "application": event["application"],
               "environment": event["environment"], "packageId": event["packageId"], "first": event["first"],
               "failed": event["failed"], "failure": event["failure"],
               "restoredAt": pc.stamp(event["restoredAt"]) if event.get("restoredAt") else None}
              for event in reversed(events[-100:])]
    return {"days": days, "since": pc.stamp(since), "teamId": scope_team, "environment": environment,
            "overall": summarize(events, days, starts),
            "environments": {name: summarize(values, days, starts) for name, values in sorted(environments.items())},
            "weekly": list(reversed(weeks)), "recent": recent,
            "incidents": incident_summary(identity, since, scope_team),
            "method": "Version changes from the deployment revision history; lead time from the CI commit time "
                      "(release source.committedAt) or the package upload; failures are rollbacks, reverts and failed rollouts."}


def register(router: APIRouter) -> None:
    @router.get("/metrics")
    def delivery_metrics(request: Request, days: int = 30, environment: str | None = None, teamId: str | None = None,
                         application: str | None = None):
        return report(pc.caller(request), days, environment, teamId, application)
