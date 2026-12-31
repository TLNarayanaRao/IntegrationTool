"""Prometheus / OpenMetrics-compatible text export of Control Plane state.

``GET /api/metrics/prometheus`` returns the Prometheus text exposition format
(0.0.4) so Prometheus, Grafana Agent, the OpenTelemetry collector or
Datadog can scrape the Control Plane. Authenticate the scraper with a
read-only service account sent in the ``X-Control-Plane-Key`` header (in
Prometheus: ``http_headers`` in the scrape config). A delivery-team credential
sees only its team's deployments, releases and promotions; machine, alert,
credential-expiry and HTTP metrics are for the Technology Team only.
No secret or credential value is ever exported.
"""
from __future__ import annotations

import time
from collections import Counter
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse

from . import alert_rules, expiry, notifications, ops_common, promotions, rollouts
from . import prod_common as pc

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


def escape(value: Any) -> str:
    return str(value if value is not None else "").replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


class Exposition:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.declared: set[str] = set()

    def metric(self, name: str, kind: str, help_text: str, value: float, labels: dict[str, Any] | None = None) -> None:
        if name not in self.declared:
            self.declared.add(name)
            self.lines.append(f"# HELP {name} {help_text}")
            self.lines.append(f"# TYPE {name} {kind}")
        label_text = ""
        if labels:
            label_text = "{" + ",".join(f'{key}="{escape(labels[key])}"' for key in sorted(labels)) + "}"
        number = float(value)
        rendered = str(int(number)) if number.is_integer() else repr(number)
        self.lines.append(f"{name}{label_text} {rendered}")

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


def render(identity: dict[str, Any]) -> str:
    core = pc.core()
    technology = pc.is_technology(identity)
    team = identity.get("teamId")
    out = Exposition()
    out.metric("mina_control_plane_info", "gauge", "Control Plane build information.", 1, {"version": getattr(core, "ADMIN_VERSION", "")})
    out.metric("mina_control_plane_uptime_seconds", "gauge", "Seconds since the Control Plane process started.",
               round(time.time() - float(getattr(core, "STARTED_AT", time.time())), 1))
    deployments = [item for item in pc.deployments() if technology or item.get("teamId", core.TECHNOLOGY_TEAM_ID) == team]
    states = Counter((item.get("environment") or "unknown", item.get("state") or "UNKNOWN") for item in deployments)
    for (environment, state), count in sorted(states.items()):
        out.metric("mina_deployments", "gauge", "Deployments by environment and state.", count, {"environment": environment, "state": state})
    for item in sorted(deployments, key=lambda value: str(value.get("id"))):
        labels = {"deployment_id": item.get("id"), "application": item.get("application"), "environment": item.get("environment"),
                  "data_plane": pc.plane_of(item), "team": item.get("teamId", core.TECHNOLOGY_TEAM_ID), "package": item.get("packageId")}
        running = item.get("state") == "RUNNING"
        health = core.deployment_health(item).get("status") if running else "PENDING"
        out.metric("mina_deployment_running", "gauge", "1 when the deployment's desired state is RUNNING.", 1 if running else 0, labels)
        out.metric("mina_deployment_healthy", "gauge", "1 when a RUNNING deployment reports HEALTHY.", 1 if health == "HEALTHY" else 0, labels)
        out.metric("mina_deployment_desired_instances", "gauge", "Configured worker instances.", int(item.get("desiredInstances") or 1), labels)
        live = sum(1 for worker in item.get("instances") or [] if isinstance(worker, dict) and worker.get("state") == "RUNNING")
        out.metric("mina_deployment_reported_instances", "gauge", "Worker instances recorded as RUNNING.", live, labels)
    out.metric("mina_starters_reconnecting", "gauge", "Starter Tasks of running deployments without a connection to their server.",
               sum(len(ops_common.reconnecting(item)) for item in deployments))
    rollout_states = Counter(value.get("status") for value in rollouts.rollouts() if technology or value.get("teamId") == team)
    for status in sorted(rollouts.ACTIVE | rollouts.TERMINAL):
        out.metric("mina_rollouts", "gauge", "Staged rollouts by status (retained history).", rollout_states.get(status, 0), {"status": status})
    promotion_states = Counter(value.get("status") for value in promotions.promotions() if technology or value.get("teamId") == team)
    for status, count in sorted(promotion_states.items()):
        out.metric("mina_promotions", "gauge", "Promotions by status (retained history).", count, {"status": status})
    try:
        from . import releases
        release_states = Counter(value.get("status") for value in releases.releases() if technology or value.get("teamId") == team)
        for status in sorted(releases.OPEN | releases.TERMINAL):
            out.metric("mina_releases", "gauge", "CI releases by status (retained history).", release_states.get(status, 0), {"status": status})
    except Exception:  # pragma: no cover - releases not installed
        pass
    try:
        from . import runtime_residue
        residue = Counter(value["severity"] for value in runtime_residue.visible_findings(identity))
        for severity in ("critical", "warning", "info"):
            out.metric("mina_runtime_residue_findings", "gauge", "Workers or records left behind after stop/undeploy.",
                       residue.get(severity, 0), {"severity": severity})
    except Exception:  # pragma: no cover
        pass
    if technology:
        for plane in core.data_plane_inventory():
            labels = {"data_plane": plane.get("id"), "type": plane.get("type"), "region": plane.get("region")}
            out.metric("mina_data_plane_online", "gauge", "1 when the machine's agent heartbeat is current.",
                       1 if plane.get("status") == "ONLINE" or plane.get("id") == "localhost" else 0, labels)
            out.metric("mina_data_plane_free_slots", "gauge", "Unreserved worker slots.", int(plane.get("freeSlots") or 0), labels)
        incidents = [value for value in pc.load(alert_rules.INCIDENTS_FILE, []) if value.get("status") == "FIRING"]
        severities = Counter(value.get("severity") or "warning" for value in incidents)
        for severity in alert_rules.SEVERITIES:
            out.metric("mina_alert_incidents_firing", "gauge", "Firing alert incidents by severity.", severities.get(severity, 0), {"severity": severity})
        tracked = Counter(item.get("status") for item in expiry.inventory())
        for status in ("OK", "EXPIRING", "EXPIRED"):
            out.metric("mina_tracked_credentials", "gauge", "Tracked certificates and secrets by expiry status.", tracked.get(status, 0), {"status": status})
        out.metric("mina_notifications_waiting", "gauge", "Notifications kept until their channel answers again.", notifications.waiting_count())
        with core.METRICS_LOCK:
            total, errors = int(core.REQUEST_METRICS.get("total") or 0), int(core.REQUEST_METRICS.get("errors") or 0)
        out.metric("mina_http_requests_total", "counter", "API requests served since start.", total)
        out.metric("mina_http_request_errors_total", "counter", "API requests answered with HTTP 4xx/5xx since start.", errors)
    return out.text()


def register(app: Any) -> None:
    router = APIRouter(prefix="/api/metrics", tags=["metrics"])

    @router.get("/prometheus", response_class=PlainTextResponse)
    def prometheus(request: Request):
        return PlainTextResponse(render(pc.caller(request)), media_type=CONTENT_TYPE, headers={"Cache-Control": "no-store"})

    app.include_router(router)
