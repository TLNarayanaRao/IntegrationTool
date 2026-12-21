"""Delivery & runtime hygiene for the MINA Control Plane.

``install(app, core)`` is the only hook into ``main`` (like production.py). It
registers:

* ``/api/releases`` - the CI/CD release API (releases.py),
* ``/api/delivery/metrics`` - DORA delivery metrics (delivery_metrics.py),
* ``/api/delivery/package-retention`` - package repository clean-up (package_retention.py),
* ``/api/delivery/runtime-residue`` - workers left running after stop/undeploy (runtime_residue.py),
* ``/api/metrics/prometheus`` - Prometheus text export (prometheus_export.py),

the agent-report hook that feeds the runtime-residue check, and the release
sync on the production runner's tick. It starts no thread or task of its own:
releases advance on the production runner and when they are read.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, FastAPI, Request

from . import delivery_metrics, package_retention, production, prometheus_export, releases, runtime_residue
from . import prod_common as pc


def overview(request: Request) -> dict[str, Any]:
    identity = pc.caller(request)
    technology = pc.is_technology(identity)
    visible = [value for value in releases.releases() if technology or value.get("teamId") == identity.get("teamId")]
    residue = runtime_residue.visible_findings(identity)
    return {"time": pc.stamp(),
            "releases": {"open": sum(value.get("status") in releases.OPEN for value in visible),
                         "pendingApproval": sum(value.get("status") == "PENDING_APPROVAL" for value in visible),
                         "failedRecently": sum(value.get("status") == "FAILED" for value in visible[-20:])},
            "runtimeResidue": {"findings": len(residue), "critical": sum(value["severity"] == "critical" for value in residue)}}


def install(app: FastAPI, core: Any) -> None:
    pc.bind(core)
    try:
        runtime_residue.SETTINGS["graceSeconds"] = max(10, int(core.env_value("MINA_ADMIN_RESIDUE_GRACE_SECONDS", "120") or 120))
    except ValueError:
        runtime_residue.SETTINGS["graceSeconds"] = 120
    if runtime_residue.on_report not in core.AGENT_REPORT_HOOKS:
        core.AGENT_REPORT_HOOKS.append(runtime_residue.on_report)
    if releases.sync not in production.TICK_HOOKS:
        production.TICK_HOOKS.append(releases.sync)
    router = APIRouter(prefix="/api/delivery", tags=["delivery"])

    @router.get("/overview")
    def delivery_overview(request: Request):
        return overview(request)

    for module in (delivery_metrics, package_retention, runtime_residue):
        module.register(router)
    app.include_router(router)
    releases.register(app)
    prometheus_export.register(app)
