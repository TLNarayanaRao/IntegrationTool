"""Lifecycle notification events: deployments, drift, expiry and data plane agents.

Channels opt in per kind (Notification channels → Events); nothing here is
sent to a channel that does not subscribe to the kind.

* ``deployment`` – from the audit trail: deployed, started, restarted, stopped,
  killed, undeployed, redeployed, rolled back, moved and restored, and every
  failure of those actions (warning, or critical for a failed start).
* ``drift`` – a deployment gains a drift finding it did not have at the last
  check (configuration pending, instance shortfall, agent not reporting, stop
  not applied, failed), plus reconcile results (drift.py).
* ``expiry`` – a tracked certificate, secret, access token or service account
  enters its warning window (EXPIRING) or expires (EXPIRED); once per status.
* ``agent`` – a remote data plane agent goes OFFLINE, and comes back ONLINE.

``approval`` events are sent where approvals are requested (change requests,
promotions, rollout waves). The watcher runs on the production runner thread at
most every ``WATCH["intervalSeconds"]`` and remembers what it already reported
in ``event-watch.json``, so a restart does not repeat notifications.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

from . import drift, expiry, notifications
from . import prod_common as pc

STATE_FILE = "event-watch.json"
WATCH = {"intervalSeconds": 60.0}
_LOCK = threading.Lock()
_LAST = {"run": 0.0}
LOG = logging.getLogger(__name__)

# audit action -> past-tense verb for a successful action
DEPLOYMENT_ACTIONS = {
    "application.deploy": "deployed", "deployment.start": "started", "deployment.restart": "restarted",
    "deployment.stop": "stopped", "deployment.kill": "killed", "deployment.undeploy": "undeployed",
    "deployment.redeploy": "redeployed", "deployment.revert": "rolled back", "deployment.move": "moved",
    "deployment.restore": "restored", "deployment.rollout": "redeployed (rolling)",
}
# Reported only when they fail (a saved configuration is routine).
FAILURE_ONLY = {"deployment.configuration": "redeploy"}
CRITICAL_FAILURES = {"deployment.start", "deployment.restart", "deployment.rollout", "deployment.configuration"}


# ------------------------------------------------------------ deployment events

def deployment_event(event: dict[str, Any]) -> dict[str, Any] | None:
    """The notification for one core audit event, or None when it is not a deployment lifecycle event."""
    action, outcome = str(event.get("action") or ""), str(event.get("outcome") or "success")
    failed = outcome != "success"
    if action not in DEPLOYMENT_ACTIONS and not (failed and action in FAILURE_ONLY):
        return None
    deployment_id = str(event.get("target") or "")
    item = next((value for value in pc.core().read_json(pc.core().DEPLOYMENTS_FILE, []) if value.get("id") == deployment_id), {})
    name = item.get("application") or deployment_id
    verb = DEPLOYMENT_ACTIONS.get(action) or FAILURE_ONLY[action]
    if failed:
        title = f"Deployment {action.split('.', 1)[1]} failed: {name}"
        severity = "critical" if action in CRITICAL_FAILURES else "warning"
    else:
        title = f"Deployment {verb}: {name}"
        severity = "info"
    return {"kind": "deployment", "severity": severity, "title": title, "text": pc.text(event.get("detail"), 1000),
            "fields": {"Deployment": deployment_id, "Application": item.get("application"), "Environment": item.get("environment"),
                       "Machine": pc.plane_of(item) if item else None, "Version": item.get("packageId"),
                       "By": event.get("actor"), "Outcome": outcome},
            "deployment": {"id": deployment_id, "action": action, "outcome": outcome, "state": item.get("state")}}


def on_audit(event: dict[str, Any]) -> None:
    """Core audit listener (runs under STATE_LOCK). Never raises into the audited action."""
    try:
        if not str(event.get("action") or "").startswith(("deployment.", "application.deploy")):
            return
        if not notifications.subscribed("deployment"):
            return
        message = deployment_event(event)
        if message is not None:
            message["fields"] = {key: value for key, value in message["fields"].items() if value not in (None, "")}
            notifications.enqueue(None, message)
    except Exception:  # pragma: no cover - logged, never raised into the caller
        LOG.exception("Deployment notification failed")


# ------------------------------------------------------------------- watchers

def _state() -> dict[str, Any]:
    value = pc.load(STATE_FILE, {})
    for key in ("expiry", "agents", "drift"):
        if not isinstance(value.get(key), dict):
            value[key] = {}
    return value


def watch_expiry(state: dict[str, Any]) -> int:
    sent, seen = 0, {}
    for item in expiry.inventory():
        status = item.get("status")
        seen[item["id"]] = status
        if status in {"EXPIRING", "EXPIRED"} and state["expiry"].get(item["id"]) != status:
            days = item.get("daysRemaining")
            notifications.notify(
                "expiry", f"{'Expired' if status == 'EXPIRED' else 'Expiring'}: {item.get('name')}",
                severity="critical" if status == "EXPIRED" else "warning",
                text=(f"Expired {abs(days):g} day(s) ago." if status == "EXPIRED" and days is not None
                      else f"Expires in {days:g} day(s)." if days is not None else ""),
                fields={"Item": item.get("name"), "Kind": item.get("kind"), "Expires": item.get("expiresAt"),
                        "Owner": item.get("owner"), "Source": item.get("source")},
                expiry={"id": item["id"], "status": status, "daysRemaining": days})
            sent += 1
    state["expiry"] = seen
    return sent


def watch_agents(state: dict[str, Any]) -> int:
    sent, seen = 0, {}
    for plane in pc.core().data_plane_inventory():
        if plane.get("id") == "localhost":
            continue
        status, before = str(plane.get("status") or ""), state["agents"].get(plane["id"])
        seen[plane["id"]] = status
        if status == "OFFLINE" and before != "OFFLINE":
            notifications.notify("agent", f"Data plane agent offline: {plane.get('name') or plane['id']}", severity="warning",
                                 text=f"No heartbeat since {plane.get('lastHeartbeat') or 'registration'}.",
                                 fields={"Machine": plane["id"], "Last heartbeat": plane.get("lastHeartbeat")},
                                 agent={"dataPlaneId": plane["id"], "status": status})
            sent += 1
        elif before == "OFFLINE" and status == "ONLINE":
            notifications.notify("agent", f"Data plane agent back online: {plane.get('name') or plane['id']}", severity="info",
                                 fields={"Machine": plane["id"], "Last heartbeat": plane.get("lastHeartbeat")},
                                 agent={"dataPlaneId": plane["id"], "status": status})
            sent += 1
    state["agents"] = seen
    return sent


def watch_drift(state: dict[str, Any]) -> int:
    sent, seen = 0, {}
    for item in pc.deployments():
        found = drift.findings(item)
        kinds = sorted({finding["kind"] for finding in found})
        if kinds:
            seen[item["id"]] = kinds
        new = [finding for finding in found if finding["kind"] not in set(state["drift"].get(item["id"]) or [])]
        if new:
            notifications.notify(
                "drift", f"Drift on {item.get('application') or item['id']}: {', '.join(sorted({value['kind'] for value in new}))}",
                severity="critical" if any(value["kind"] == "failed" for value in new) else "warning",
                text="\n".join(f"{value['kind']}: {value['detail']}" for value in new),
                fields={"Deployment": item["id"], "Environment": item.get("environment"), "Machine": pc.plane_of(item),
                        "Reconcile": ", ".join(sorted({str(value.get('reconcile')) for value in new if value.get("reconcile")}))},
                drift={"deploymentId": item["id"], "findings": [value["kind"] for value in new]})
            sent += 1
    state["drift"] = seen
    return sent


def tick(force: bool = False) -> dict[str, int] | None:
    """Run the watchers once (at most every WATCH seconds unless ``force``)."""
    if not force and time.monotonic() - _LAST["run"] < WATCH["intervalSeconds"]:
        return None
    if not _LOCK.acquire(blocking=False):
        return None
    try:
        _LAST["run"] = time.monotonic()
        state = _state()
        summary = {"expiry": 0, "agent": 0, "drift": 0}
        for kind, watcher in (("expiry", watch_expiry), ("agent", watch_agents), ("drift", watch_drift)):
            # Nobody subscribes: forget the state, so a new subscriber hears about what is wrong now.
            if not notifications.subscribed(kind):
                state[{"agent": "agents"}.get(kind, kind)] = {}
                continue
            try:
                summary[kind] = watcher(state)
            except Exception:
                LOG.exception("%s watcher failed", kind)
        with pc.core().STATE_LOCK:
            pc.save(STATE_FILE, {**state, "checkedAt": pc.stamp()})
        return summary
    finally:
        _LOCK.release()
