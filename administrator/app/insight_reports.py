"""Usage and SLA reports (on demand and scheduled).

A report covers a time range and every deployment visible to its requester:
jobs, failed jobs, success rate, job latency p50/p95/p99 (from the
Activity-timing store; a job is the activities sharing a correlation id),
availability (share of sampled time HEALTHY), open failed jobs, and each SLO
defined for the deployment with its objective and whether the success rate in
the range met it.

Schedules (daily or weekly, at an hour in UTC) generate the CSV into the
Control Plane state folder (kept: ``MAX_STORED`` reports, newest first) and can
send a short summary, never the rows, to notification channels (Technology
Team). A schedule runs with the visibility of the operator who created it.
"""
from __future__ import annotations

import csv
import io
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import capacity, failed_jobs, notifications, slo
from . import prod_common as pc

SCHEDULES_FILE = "insight/report-schedules.json"
INDEX_FILE = "insight/reports.json"
REPORT_DIR = "insight/reports"
MAX_SCHEDULES = 100
MAX_STORED = 200
MAX_RANGE_DAYS = 92
COLUMNS = ("Application", "Environment", "Deployment ID", "Team", "Data plane", "State", "Jobs", "Failed jobs", "Success %",
           "p50 ms", "p95 ms", "p99 ms", "Jobs per hour", "Availability %", "Open failed jobs", "Activity timing",
           "SLOs", "SLO result")
MAX_ATTEMPTS = 3  # of one scheduled report that the end of the Control Plane interrupts every time
_RUN_LOCK = threading.Lock()


class ScheduleRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    frequency: str = Field(default="daily", pattern="^(daily|weekly)$")
    hourUtc: int = Field(default=6, ge=0, le=23)
    weekday: int = Field(default=0, ge=0, le=6)  # 0 = Monday
    periodDays: int | None = Field(default=None, ge=1, le=31)
    deploymentIds: list[str] = Field(default_factory=list, max_length=500)
    channelIds: list[str] = Field(default_factory=list, max_length=20)
    enabled: bool = True


# ------------------------------------------------------------------ building

def slo_counts(deployment_id: str, since: datetime, until: datetime, task: str | None, threshold: Any) -> tuple[int, int]:
    """(jobs, bad jobs) in [since, until) with the SLO's own definition of a bad job."""
    sql, values = slo.job_source(deployment_id, since, until, task)
    bad_clause = "failed > 0"
    if isinstance(threshold, (int, float)) and not isinstance(threshold, bool) and threshold > 0:
        bad_clause += f" OR value > {float(threshold)!r}"
    rows = pc.activity_query(f"SELECT count(*), coalesce(sum(CASE WHEN {bad_clause} THEN 1 ELSE 0 END), 0) FROM ({sql})", values)
    return (int(rows[0][0]), int(rows[0][1])) if rows else (0, 0)


def build(deployments: list[dict[str, Any]], since: datetime, until: datetime) -> dict[str, Any]:
    with pc.batch():  # the health store is read once, not once per deployment
        return _build(deployments, since, until)


def _build(deployments: list[dict[str, Any]], since: datetime, until: datetime) -> dict[str, Any]:
    if until <= since:
        raise HTTPException(422, "until must be after since")
    if until - since > timedelta(days=MAX_RANGE_DAYS):
        raise HTTPException(422, f"A report covers at most {MAX_RANGE_DAYS} days")
    rows = capacity.job_rows([item["id"] for item in deployments], since, until)
    complete = len(rows) < capacity.MAX_JOB_ROWS
    by_deployment: dict[str, list[tuple]] = {}
    for row in rows:
        by_deployment.setdefault(row[0], []).append(row)
    open_failed = capacity.open_failed_jobs(deployments)
    enabled = pc.metrics_enabled_deployments() if deployments else set()
    objectives: dict[str, list[dict[str, Any]]] = {}
    for value in slo.slos():
        objectives.setdefault(value.get("deploymentId"), []).append(value)
    hours = max((until - since).total_seconds() / 3600, 1 / 60)
    output = []
    totals = {"jobs": 0, "failed": 0}
    job_totals = capacity.totals_by_deployment(by_deployment, complete, [item["id"] for item in deployments], since, until)
    for item in sorted(deployments, key=lambda value: (str(value.get("application")), str(value.get("environment")))):
        summary = job_totals[item["id"]]
        success = round((summary["jobs"] - summary["failed"]) * 100 / summary["jobs"], 3) if summary["jobs"] else None
        availability = slo.availability(item["id"], since, until).get("availabilityPercent")
        slo_rows = []
        for value in objectives.get(item["id"], []):
            total, bad = slo_counts(item["id"], since, until, value.get("taskId"), value.get("latencyThresholdMs"))
            achieved = round((total - bad) * 100 / total, 3) if total else None
            slo_rows.append({"name": value.get("name"), "objectivePercent": value.get("objectivePercent"),
                             "achievedPercent": achieved, "met": None if achieved is None else achieved >= float(value.get("objectivePercent") or 0)})
        totals["jobs"] += summary["jobs"]
        totals["failed"] += summary["failed"]
        output.append({"deploymentId": item["id"], "application": item.get("application"), "environment": item.get("environment"),
                       "teamId": item.get("teamId", pc.core().TECHNOLOGY_TEAM_ID), "dataPlaneId": pc.plane_of(item),
                       "state": item.get("state"), "jobs": summary["jobs"], "failed": summary["failed"], "successPercent": success,
                       "p50Ms": summary["p50Ms"], "p95Ms": summary["p95Ms"], "p99Ms": summary["p99Ms"],
                       "jobsPerHour": round(summary["jobs"] / hours, 3), "availabilityPercent": availability,
                       "openFailedJobs": open_failed.get(item["id"], 0), "metricsEnabled": item["id"] in enabled,
                       "slos": slo_rows, "truncated": summary["truncated"]})
    breached = sum(1 for row in output for value in row["slos"] if value["met"] is False)
    return {"since": since.isoformat(), "until": until.isoformat(), "generatedAt": pc.utcnow().isoformat(), "deployments": output,
            "totals": {**totals, "successPercent": round((totals["jobs"] - totals["failed"]) * 100 / totals["jobs"], 3) if totals["jobs"] else None,
                       "deployments": len(output), "slosBreached": breached}}


def _cell(value: Any) -> Any:
    if isinstance(value, str) and (value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n"))):
        return "'" + value  # spreadsheet formula injection
    return "" if value is None else value


def to_csv(report: dict[str, Any]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow((f"MINA usage and SLA report {report['since']} to {report['until']}",))
    writer.writerow(COLUMNS)
    for row in report["deployments"]:
        slos = "; ".join(f"{value['name']} {value['objectivePercent']}%" for value in row["slos"])
        result = "; ".join("no data" if value["met"] is None else ("met" if value["met"] else "breached") for value in row["slos"])
        writer.writerow([_cell(value) for value in (row["application"], row["environment"], row["deploymentId"], row["teamId"],
                                                    row["dataPlaneId"], row["state"], row["jobs"], row["failed"], row["successPercent"],
                                                    row["p50Ms"], row["p95Ms"], row["p99Ms"], row["jobsPerHour"],
                                                    row["availabilityPercent"], row["openFailedJobs"],
                                                    "on" if row["metricsEnabled"] else "off", slos, result)])
    totals = report["totals"]
    writer.writerow(("Total", "", "", "", "", "", totals["jobs"], totals["failed"], _cell(totals["successPercent"])))
    return buffer.getvalue()


# ------------------------------------------------------------------ schedules

def schedules() -> list[dict[str, Any]]:
    return pc.load(SCHEDULES_FILE, [])


def stored_reports() -> list[dict[str, Any]]:
    return pc.load(INDEX_FILE, [])


def next_run(schedule: dict[str, Any], after: datetime) -> datetime:
    candidate = after.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0, hour=int(schedule["hourUtc"]))
    if candidate <= after:
        candidate += timedelta(days=1)
    if schedule.get("frequency") == "weekly":
        while candidate.weekday() != int(schedule.get("weekday") or 0):
            candidate += timedelta(days=1)
    return candidate


def period_days(schedule: dict[str, Any]) -> int:
    return int(schedule.get("periodDays") or (7 if schedule.get("frequency") == "weekly" else 1))


def visible_for(schedule: dict[str, Any]) -> list[dict[str, Any]]:
    """Deployments the schedule's owner may see (team scope stored with the schedule)."""
    team = schedule.get("teamId")
    values = [item for item in pc.deployments() if schedule.get("technology") or item.get("teamId", pc.core().TECHNOLOGY_TEAM_ID) == team]
    wanted = set(schedule.get("deploymentIds") or [])
    return [item for item in values if not wanted or item["id"] in wanted]


def generate(schedule: dict[str, Any], *, now: datetime | None = None, trigger: str = "schedule", by: str = "scheduler") -> dict[str, Any]:
    now = now or pc.utcnow()
    until = now.replace(minute=0, second=0, microsecond=0)
    since = until - timedelta(days=period_days(schedule))
    report = build(visible_for(schedule), since, until)
    identifier = pc.new_id()
    text = to_csv(report)
    path = pc.data_path(f"{REPORT_DIR}/{identifier}.csv")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    entry = {"id": identifier, "scheduleId": schedule.get("id"), "name": schedule.get("name"), "teamId": schedule.get("teamId"),
             "technology": bool(schedule.get("technology")), "since": report["since"], "until": report["until"],
             "generatedAt": report["generatedAt"], "scheduledFor": now.isoformat() if trigger == "schedule" else None, "trigger": trigger, "by": by, "totals": report["totals"], "bytes": len(text.encode())}
    with pc.core().STATE_LOCK:
        values = stored_reports() + [entry]
        dropped = values[:-MAX_STORED] if len(values) > MAX_STORED else []
        pc.save(INDEX_FILE, values[-MAX_STORED:])
    for old in dropped:
        pc.data_path(f"{REPORT_DIR}/{old['id']}.csv").unlink(missing_ok=True)
    # The schedule names its channels, so they get the report whatever kinds they
    # subscribe to (force); a channel an operator disabled still gets nothing.
    targets = notifications.enabled_ids(list(schedule.get("channelIds") or []))
    if targets:
        totals = report["totals"]
        notifications.enqueue(targets, {
            "kind": "report", "severity": "warning" if totals["slosBreached"] else "info",
            "title": f"MINA report: {schedule.get('name')}",
            "text": f"Usage and SLA report for {report['since'][:16]} to {report['until'][:16]} UTC is ready in the Control Plane (Insight hub, Reports).",
            "fields": {"Deployments": totals["deployments"], "Jobs": totals["jobs"], "Failed jobs": totals["failed"],
                       "Success %": totals["successPercent"] if totals["successPercent"] is not None else "no data",
                       "SLOs breached": totals["slosBreached"]}}, force=True)
    pc.audit("insight.report.generate", schedule.get("id") or identifier, f"{schedule.get('name')} ({trigger}) {report['since']} – {report['until']}",
             identity={"name": by, "teamId": schedule.get("teamId")}, team_id=schedule.get("teamId"))
    return entry


def _interrupted(value: dict[str, Any]) -> datetime | None:
    """The run a stopped or killed Control Plane left unfinished; None when there is none to repeat."""
    running = value.pop("running", None)  # set only while tick() holds _RUN_LOCK, so nobody works on it now
    started = pc.parse_time(running.get("at")) if isinstance(running, dict) else None
    if started is None or any(entry.get("scheduleId") == value.get("id") and entry.get("scheduledFor") == running["at"]
                              for entry in stored_reports()):
        return None
    attempts = int(running.get("attempts") or 1)
    if attempts >= MAX_ATTEMPTS:
        value.update(lastStatus="FAILED", lastError=f"The Control Plane stopped {attempts} times while it made this report")
        return None
    value["running"] = {"at": running["at"], "attempts": attempts + 1}
    return started


def tick(now: datetime | None = None) -> int:
    """Generate every due scheduled report once; returns the number generated.

    A run is noted before it starts. One that a stop of the Control Plane interrupted
    is made again, for its original period, instead of being left out."""
    now = now or pc.utcnow()
    if not _RUN_LOCK.acquire(blocking=False):
        return 0
    try:
        due, changed = [], False
        with pc.core().STATE_LOCK:
            values = schedules()
            for value in values:
                if not value.get("enabled", True):
                    changed = value.pop("running", None) is not None or changed
                    continue
                if "running" in value:
                    changed = True
                    interrupted = _interrupted(value)
                    if interrupted is not None:
                        due.append((dict(value), interrupted))
                        continue
                scheduled = pc.parse_time(value.get("nextRunAt"))
                if scheduled is None or scheduled <= now:
                    value["nextRunAt"] = next_run(value, now).isoformat()
                    changed = True
                    if scheduled is not None:
                        value["running"] = {"at": now.isoformat(), "attempts": 1}
                        due.append((dict(value), now))
            if changed:
                pc.save(SCHEDULES_FILE, values)
        for value, moment in due:
            try:
                entry = generate(value, now=moment)
                status, error = "GENERATED", None
            except Exception as failure:  # a broken report must not stop the others
                entry, status, error = None, "FAILED", pc.text(str(failure), 300)
            with pc.core().STATE_LOCK:
                values = schedules()
                for stored in values:
                    if stored.get("id") == value.get("id"):
                        stored.pop("running", None)
                        stored.update(lastRunAt=now.isoformat(), lastStatus=status, lastError=error,
                                      lastReportId=entry["id"] if entry else stored.get("lastReportId"))
                pc.save(SCHEDULES_FILE, values)
        return len(due)
    finally:
        _RUN_LOCK.release()
