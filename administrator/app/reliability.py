"""Reliability for the MINA Control Plane.

``install(app, core)`` is the only hook into ``main`` (like delivery.py). It
registers ``/api/reliability/*``:

* ``/scorecards`` - application health scorecards (scorecards.py),
* ``/dependencies`` and ``/impact`` - dependency map and change impact /
  blast radius (impact_analysis.py),
* ``/oncall/*`` - on-call schedules, escalation policies and pages (oncall.py),
* ``/status-pages/*`` - status pages per environment with notices and uptime,
  plus the shared read-only links ``/status/<token>`` (status_pages.py),

and three hooks on the production runner's tick (scorecard history, on-call
escalation, status-page uptime sampling). It starts no thread or task of its
own, so stopping the production runner stops all of it.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, FastAPI, Request

from . import impact_analysis, oncall, production, scorecards, status_pages
from . import prod_common as pc

TICK_HOOKS = (scorecards.maybe_record, oncall.maybe_escalate, status_pages.maybe_sample)


def _number(core: Any, name: str, default: float, minimum: float) -> float:
    try:
        return max(minimum, float(core.env_value(name, str(default)) or default))
    except ValueError:
        return default


def configure(core: Any) -> None:
    scorecards.SETTINGS["historyDays"] = int(_number(core, "MINA_ADMIN_SCORECARD_HISTORY_DAYS", 30, 1))
    oncall.SETTINGS["intervalSeconds"] = _number(core, "MINA_ADMIN_ONCALL_INTERVAL_SECONDS", 15, 5)
    status_pages.SETTINGS["sampleSeconds"] = _number(core, "MINA_ADMIN_STATUS_PAGE_SAMPLE_SECONDS", 60, 10)
    status_pages.SETTINGS["public"] = core.env_value("MINA_ADMIN_STATUS_PAGES_PUBLIC", "1").strip() != "0"


def overview(request: Request) -> dict[str, Any]:
    identity = pc.caller(request)
    deployments = pc.visible_deployments(request)
    cards = scorecards.scorecards(deployments)
    visible_pages = [page for page in status_pages.pages() if pc.is_technology(identity) or page.get("teamId") == identity.get("teamId")]
    everything = pc.deployments()
    page_states = [status_pages.evaluate(page, everything)["status"] for page in visible_pages]
    schedules = [value for value in oncall.schedules() if pc.is_technology(identity)
                 or value.get("teamId") in {identity.get("teamId"), pc.core().TECHNOLOGY_TEAM_ID}]
    recent = [value for value in oncall.pages() if pc.is_technology(identity) or value.get("teamId") == identity.get("teamId")]
    day_ago = pc.window_since(86400)
    return {"time": pc.stamp(), "scorecards": scorecards.summary(cards),
            "statusPages": {"count": len(visible_pages), "notOperational": sum(1 for value in page_states if value not in {"operational", "unknown"})},
            "onCall": {"schedules": len(schedules), "nowOnCall": [{"schedule": value["name"], "name": (oncall.on_call(value) or {}).get("name")}
                                                                  for value in schedules][:20],
                       "pagesLast24h": sum(1 for value in recent if (pc.parse_time(value.get("at")) or day_ago) > day_ago)}}


def install(app: FastAPI, core: Any) -> None:
    pc.bind(core)
    configure(core)
    for hook in TICK_HOOKS:
        if hook not in production.TICK_HOOKS:
            production.TICK_HOOKS.append(hook)
    router = APIRouter(prefix="/api/reliability", tags=["reliability"])

    @router.get("/overview")
    def reliability_overview(request: Request):
        return overview(request)

    @router.post("/tick")
    def tick(request: Request):
        """Run the scorecard, escalation and uptime work now (Technology Team)."""
        pc.require_technology(request)
        return {"scorecards": scorecards.record(), "escalation": oncall.escalate(), "statusSamples": status_pages.sample()}

    scorecards.register(router)
    impact_analysis.register(router)
    oncall.register(router)
    status_pages.register(router, app)
    app.include_router(router)
