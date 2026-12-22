"""Unusual behaviour: compare each application with its own normal, without thresholds to configure.

The last ``windowMinutes`` of activity runs are compared with the same time of
day on earlier days (weekdays with weekdays, weekends with weekends when there
is enough history). At least three earlier days are needed; until then the
application is reported as learning. Findings:

* ``SILENT`` - normally busy, nothing ran,
* ``DROP`` / ``SPIKE`` - far fewer or far more runs than usual,
* ``ERRORS`` - the error rate is well above the usual one,
* ``SLOW`` - runs take more than twice as long as usual.

Only running deployments that collect activity metrics are checked. An operator
can mark a finding as expected, which mutes the application for some hours.
"""
from __future__ import annotations

import threading
import time
from datetime import timedelta
from statistics import median
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from . import maintenance, notifications
from . import ops_common as oc
from . import prod_common as pc

STATE_FILE = "traffic-watch.json"
SETTINGS = {"intervalSeconds": 300.0, "windowMinutes": 30, "historyDays": 14}
MIN_DAYS = 3
MIN_RUNS = 10
_RAN = {"at": 0.0}
_LOCK = threading.Lock()
LABELS = {"SILENT": "No traffic", "DROP": "Traffic drop", "SPIKE": "Traffic spike", "ERRORS": "More errors than usual", "SLOW": "Slower than usual"}


class ExpectedRequest(BaseModel):
    hours: int = Field(default=24, ge=1, le=720)
    reason: str = Field(min_length=3, max_length=500)


def samples(deployment_id: str, now) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Runs, failures and mean duration now, and in the same window of each earlier day that has history."""
    span, parts, values = timedelta(minutes=SETTINGS["windowMinutes"]), [], []
    for day in range(int(SETTINGS["historyDays"]) + 1):
        end = now - timedelta(days=day)
        parts.append(f"SELECT {day} AS day, count(*), coalesce(sum(failed), 0), avg(duration) FROM timings WHERE deployment=? AND time>=? AND time<?")
        values += [deployment_id, pc.metric_time(end - span), pc.metric_time(end)]
    rows = {int(row[0]): row for row in pc.activity_query(" UNION ALL ".join(parts), values)}
    first = pc.activity_query("SELECT min(time) FROM timings WHERE deployment=?", [deployment_id])
    began = pc.parse_time(first[0][0]) if first else None

    def sample(day: int) -> dict[str, Any]:
        _, count, failed, duration = rows.get(day) or (day, 0, 0, None)
        return {"day": day, "runs": int(count), "failed": int(failed), "averageMs": round(float(duration), 1) if duration is not None else None}
    # A day before collection started is missing data, not a quiet day.
    history = [day for day in range(1, int(SETTINGS["historyDays"]) + 1) if began and now - timedelta(days=day) - span >= began]
    weekend = now.weekday() >= 5
    alike = [day for day in history if ((now - timedelta(days=day)).weekday() >= 5) == weekend]
    return sample(0), [sample(day) for day in (alike if len(alike) >= MIN_DAYS else history)]


def judge(current: dict[str, Any], history: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    """(the usual values, findings); (None, []) while there is too little history."""
    if len(history) < MIN_DAYS:
        return None, []
    counts = [value["runs"] for value in history]
    usual = median(counts)
    spread = 1.4826 * median(abs(value - usual) for value in counts)  # robust standard deviation: one odd day does not widen it
    active = [value for value in history if value["runs"]]
    usual_errors = median(value["failed"] * 100 / value["runs"] for value in active) if active else 0.0
    durations = [value["averageMs"] for value in active if value["averageMs"] is not None]
    usual_duration = median(durations) if durations else None
    normal = {"runs": round(usual, 1), "errorRatePercent": round(usual_errors, 2),
              "averageMs": round(usual_duration, 1) if usual_duration is not None else None, "days": len(history)}
    runs, found = current["runs"], []

    def add(kind: str, severity: str, detail: str) -> None:
        found.append({"kind": kind, "label": LABELS[kind], "severity": severity, "detail": detail})
    minutes = SETTINGS["windowMinutes"]
    # What already happened on an earlier day is part of the pattern, so only values outside that range count.
    if usual >= MIN_RUNS and runs == 0 and min(counts) > 0:
        add("SILENT", "critical", f"Nothing ran in the last {minutes} minutes; usually {usual:g} runs at this time")
    elif usual >= MIN_RUNS and runs < min(counts) and runs < usual * .4 and runs < usual - 3 * spread:
        add("DROP", "warning", f"{runs} runs in the last {minutes} minutes; usually {usual:g}")
    elif runs > max(counts) and runs >= max(MIN_RUNS * 2, usual * 2.5) and runs > usual + 3 * spread:
        add("SPIKE", "warning", f"{runs} runs in the last {minutes} minutes; usually {usual:g}")
    if runs >= MIN_RUNS and active:
        rate = current["failed"] * 100 / runs
        if current["failed"] >= 5 and rate >= usual_errors + 10:
            add("ERRORS", "critical" if rate >= 50 else "warning", f"{rate:.1f}% of runs failed; usually {usual_errors:.1f}%")
        if usual_duration and current["averageMs"] and current["averageMs"] > usual_duration * 2 and current["averageMs"] - usual_duration > 50:
            add("SLOW", "warning", f"Runs take {current['averageMs']:g} ms on average; usually {usual_duration:g} ms")
    return normal, found


def _state() -> dict[str, Any]:
    value = pc.load(STATE_FILE, {})
    return {"checkedAt": value.get("checkedAt"), "deployments": dict(value.get("deployments") or {}), "muted": dict(value.get("muted") or {})}


def evaluate() -> int:
    """Check every running deployment; notify each finding once when it starts. Returns the number of open findings."""
    with _LOCK:
        now, previous, output, started = pc.utcnow(), _state()["deployments"], {}, []
        collecting = pc.metrics_enabled_deployments()
        for item in pc.deployments():
            if item.get("state") != "RUNNING" or item["id"] not in collecting:
                continue
            current, history = samples(item["id"], now)
            normal, found = judge(current, history)
            before = {value["kind"]: value.get("since") for value in (previous.get(item["id"]) or {}).get("findings") or []}
            for value in found:
                value["since"] = before.get(value["kind"]) or pc.stamp(now)
                if value["kind"] not in before:
                    started.append((item, value))
            output[item["id"]] = {"current": current, "normal": normal, "historyDays": len(history), "findings": found}
        with oc.lock():
            muted = {key: value for key, value in _state()["muted"].items() if (pc.parse_time(value.get("until")) or now) > now}
            pc.save(STATE_FILE, {"checkedAt": pc.stamp(now), "deployments": output, "muted": muted})
        for item, value in started:
            if item["id"] in muted or maintenance.suppressing(deployment_id=item["id"], plane_id=pc.plane_of(item)):
                continue
            notifications.notify("anomaly", f"{value['label']}: {item.get('application') or item['id']}", severity=value["severity"],
                                 text=value["detail"], fields={"Application": item.get("application"), "Environment": item.get("environment"),
                                                               "Deployment": item["id"], "Finding": value["kind"]})
        return sum(len(value["findings"]) for value in output.values())


def maybe_evaluate() -> None:
    if time.monotonic() - _RAN["at"] < SETTINGS["intervalSeconds"] and _RAN["at"]:
        return
    _RAN["at"] = time.monotonic()
    evaluate()


def report(request: Request) -> dict[str, Any]:
    state, rows, not_collecting = _state(), [], []
    for item in pc.visible_deployments(request):
        entry = state["deployments"].get(item["id"])
        brief = {"deploymentId": item["id"], "application": item.get("application"), "environment": item.get("environment")}
        if entry is None:
            if item.get("state") == "RUNNING":
                not_collecting.append(brief)
            continue
        muted = state["muted"].get(item["id"])
        if muted and (pc.parse_time(muted.get("until")) or pc.utcnow()) <= pc.utcnow():
            muted = None
        rows.append({**brief, **entry, "muted": muted,
                     "status": "LEARNING" if entry["normal"] is None else "MUTED" if muted and entry["findings"]
                     else "UNUSUAL" if entry["findings"] else "NORMAL"})
    order = {"UNUSUAL": 0, "MUTED": 1, "LEARNING": 2, "NORMAL": 3}
    rows.sort(key=lambda value: (order[value["status"]], str(value["application"]).lower()))
    return {"checkedAt": state["checkedAt"], "windowMinutes": SETTINGS["windowMinutes"], "minimumDays": MIN_DAYS,
            "applications": rows, "notCollecting": not_collecting}


def register(router: APIRouter) -> None:
    @router.get("/unusual")
    def unusual(request: Request):
        return report(request)

    @router.post("/unusual/{deployment_id}/expected")
    def expected(deployment_id: str, payload: ExpectedRequest, request: Request):
        item, identity = oc.writable_deployment(request, deployment_id)
        value = {"until": pc.stamp(pc.utcnow() + timedelta(hours=payload.hours)), "reason": oc.require_reason(payload.reason),
                 "by": pc.actor(identity)["name"]}
        with oc.lock():
            state = _state()
            state["muted"][deployment_id] = value
            pc.save(STATE_FILE, state)
        pc.audit("unusual.expected", deployment_id, f"until {value['until']}: {value['reason']}", identity=identity, team_id=item.get("teamId"))
        return value

    @router.delete("/unusual/{deployment_id}/expected")
    def watch_again(deployment_id: str, request: Request):
        item, identity = oc.writable_deployment(request, deployment_id)
        with oc.lock():
            state = _state()
            state["muted"].pop(deployment_id, None)
            pc.save(STATE_FILE, state)
        pc.audit("unusual.watch", deployment_id, "", identity=identity, team_id=item.get("teamId"))
        return {"muted": False}
