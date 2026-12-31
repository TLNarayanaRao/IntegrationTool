"""Production runtime for the MINA Control Plane.

``install(app, core)`` is the only hook into ``main``: it binds the core module,
registers the ``/api/production/*`` routes, the change-freeze middleware, the
audit-ledger listener and the background workers (rollout runner, alert
evaluator, scheduled backups). Set MINA_ADMIN_PRODUCTION_LOOPS=0 to disable
the background workers (the API still works; ticks can be driven on demand).
"""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, FastAPI, Request

from . import (alert_rules, audit_ledger, cp_backup, drift, expiry, lifecycle_events, maintenance, notifications,
               prod_common as pc, promotions, rollouts, slo, tracking)

SETTINGS = {"loops": True}
# Extra work for the production runner after rollouts and promotions advance
# (e.g. releases.sync from delivery.py). Each hook runs in the runner's thread.
TICK_HOOKS: list = []


def overview(request: Request) -> dict[str, Any]:
    identity = pc.caller(request)
    technology = pc.is_technology(identity)
    visible_rollouts = [value for value in rollouts.rollouts() if pc.reads_team(identity, value.get("teamId"))]
    visible_promotions = [value for value in promotions.promotions() if pc.reads_team(identity, value.get("teamId"))]
    output: dict[str, Any] = {
        "time": pc.stamp(),
        "rollouts": {"active": sum(value.get("status") in rollouts.ACTIVE for value in visible_rollouts),
                     "waitingApproval": sum(value.get("status") == "WAITING_APPROVAL" for value in visible_rollouts),
                     "failedRecently": sum(value.get("status") in {"FAILED", "ROLLED_BACK", "ROLLBACK_FAILED"} for value in visible_rollouts[-20:])},
        "promotions": {"pendingApproval": sum(value.get("status") == "PENDING_APPROVAL" for value in visible_promotions),
                       "executing": sum(value.get("status") == "EXECUTING" for value in visible_promotions)},
        "maintenance": {"active": len(maintenance.active_windows()),
                        "freezeActive": any(window.get("freezeChanges") for window in maintenance.active_windows())},
        "drift": len(drift.report(request)),
    }
    if technology:
        incidents = pc.load(alert_rules.INCIDENTS_FILE, [])
        output["alerts"] = {"firing": sum(value.get("status") == "FIRING" for value in incidents),
                            "unacknowledged": sum(value.get("status") == "FIRING" and not value.get("acknowledgedAt") for value in incidents),
                            "rules": len(alert_rules.rules())}
        output["expiry"] = {"expiring": sum(item["status"] == "EXPIRING" for item in expiry.inventory()),
                            "expired": sum(item["status"] == "EXPIRED" for item in expiry.inventory())}
        output["notificationChannels"] = len(notifications.channels())
        output["notificationsWaiting"] = notifications.waiting_count()
    return output


def runner_tick() -> None:
    rollouts.tick()
    promotions.sync()
    run_tick_hooks()
    lifecycle_events.tick()  # throttled; drift, expiry and agent notifications


def run_tick_hooks() -> None:
    for hook in list(TICK_HOOKS):
        try:
            hook()
        except Exception:
            rollouts.LOG.exception("Production runner hook failed")


async def runner_loop() -> None:
    while True:
        await asyncio.sleep(rollouts.LOOP["intervalSeconds"])
        try:
            await asyncio.to_thread(runner_tick)
        except Exception:
            rollouts.LOG.exception("Production runner failed")


def install(app: FastAPI, core: Any) -> None:
    pc.bind(core)
    SETTINGS["loops"] = core.env_value("MINA_ADMIN_PRODUCTION_LOOPS", "1").strip() != "0"
    router = APIRouter(prefix="/api/production", tags=["production"])

    @router.get("/overview")
    def production_overview(request: Request):
        return overview(request)

    @router.post("/runner/tick")
    def tick_now(request: Request):
        """Advance rollouts and promotions immediately (Technology Team)."""
        pc.require_technology(request)
        steps = rollouts.tick()
        promotions.sync()
        run_tick_hooks()
        return {"steps": steps}

    @router.post("/event-watch/tick")
    def event_watch_now(request: Request):
        """Check drift, expiry and agents now and notify subscribed channels (Technology Team)."""
        pc.require_technology(request)
        return lifecycle_events.tick(force=True) or {"skipped": True}

    for module in (audit_ledger, notifications, maintenance, expiry, alert_rules, slo, tracking, rollouts, promotions, drift, cp_backup):
        module.register(router)
    app.include_router(router)
    app.middleware("http")(maintenance.freeze_middleware)
    if audit_ledger.on_audit not in core.AUDIT_LISTENERS:
        core.AUDIT_LISTENERS.append(audit_ledger.on_audit)
    if lifecycle_events.on_audit not in core.AUDIT_LISTENERS:
        core.AUDIT_LISTENERS.append(lifecycle_events.on_audit)

    async def start() -> None:
        if not SETTINGS["loops"]:
            return
        await asyncio.to_thread(notifications.start)
        app.state.production_tasks = [asyncio.create_task(runner_loop()), asyncio.create_task(alert_rules.loop()),
                                      asyncio.create_task(cp_backup.loop())]

    async def stop() -> None:
        tasks = getattr(app.state, "production_tasks", [])
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        app.state.production_tasks = []
        await asyncio.to_thread(notifications.stop)
        await asyncio.to_thread(notifications.drain, 5.0)

    app.router.on_startup.append(start)
    app.router.on_shutdown.append(stop)
