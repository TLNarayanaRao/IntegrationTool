"""Runtime operations for integration flows in production.

``install(app, core)`` is the only hook into ``main``. It registers:

* ``/api/runtime-ops/*`` - failed-job inbox and replay (dead letters),
  intake controls (pause intake, concurrency, rate limits, circuit breaker),
  schedule control (pause/resume/run-now, blackout windows), runbooks with
  safe automated actions, the capacity dashboard and the runtime command log;
* ``/api/data-planes/{plane}/agent/ops/*`` - the agent side: one ``sync``
  poll returns queued commands and the intake control documents of the
  plane; agents post command results, failed jobs and engine status;
* a worker-environment hook so ``localhost`` workers started by the Control
  Plane get the same control file, failed-job directory and status file;
* a background loop (every ``MINA_ADMIN_RUNTIME_OPS_INTERVAL_SECONDS``,
  default 5) that expires commands, runs ``localhost`` commands, syncs
  ``localhost`` workers and runs automatic runbooks. It follows
  ``MINA_ADMIN_PRODUCTION_LOOPS`` (``0`` disables it; call :func:`tick`).
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, Request
from pydantic import BaseModel, Field

from . import capacity, failed_jobs, intake_controls, runbooks, runtime_commands, schedules, store_operations
from . import ops_common as oc
from . import prod_common as pc

LOG = logging.getLogger(__name__)
SETTINGS = {"loops": True, "intervalSeconds": 5}
BREAKER_STATES = {"CLOSED", "OPEN", "HALF_OPEN"}
_LAST_LOCAL_CONTROLS: dict[str, bytes] = {}


class StatusRequest(BaseModel):
    instances: list[dict[str, Any]] = Field(default_factory=list, max_length=100)


def _number(value: Any) -> int | float | None:
    return pc.core().reported_number(value)


def clean_status(value: dict[str, Any]) -> dict[str, Any] | None:
    """Engine status documents arrive through agents (untrusted): keep typed, bounded fields only."""
    if not isinstance(value, dict):
        return None
    starters = {}
    for task_id, row in list((value.get("starters") or {}).items())[:200] if isinstance(value.get("starters"), dict) else []:
        if not isinstance(row, dict):
            continue
        starters[pc.text(task_id, 160)] = {
            "type": pc.text(row.get("type"), 40), "paused": row.get("paused") is True,
            **{key: int(_number(row.get(key)) or 0) for key in ("inFlight", "admitted", "rejected", "completed", "failed",
                                                                "consecutiveFailures", "breakerTrips")},
            "breaker": next((state for state in BREAKER_STATES if state == row.get("breaker")), "CLOSED"),  # any JSON type may arrive
            "breakerRetryInSeconds": _number(row.get("breakerRetryInSeconds")),
            **{key: pc.text(row.get(key), 64) or None for key in ("waitingFor", "lastRejected", "lastJobAt", "nextRunAt")}}
    revision = value.get("controlRevision")
    return {"instanceId": pc.text(value.get("instanceId"), 160), "pid": _number(value.get("pid")),
            "updatedAt": pc.text(value.get("updatedAt"), 64), "controlRevision": revision if isinstance(revision, int) and not isinstance(revision, bool) else None,
            "starters": starters, **store_operations.clean_status(value)}


# --------------------------------------------------------------- localhost

def local_dir(deployment_id: str) -> Path:
    return pc.core().LOGS_DIR / "runtime-ops" / pc.core().safe(deployment_id)


def write_local_controls(item: dict[str, Any]) -> Path:
    directory = local_dir(item["id"])
    path = directory / "controls.json"
    body = json.dumps(intake_controls.effective_document(item), sort_keys=True).encode("utf-8")
    if _LAST_LOCAL_CONTROLS.get(item["id"]) != body or not path.exists():
        directory.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".controls.{pc.new_id()}.tmp")
        temporary.write_bytes(body)
        temporary.replace(path)
        _LAST_LOCAL_CONTROLS[item["id"]] = body
    return path


def worker_environment(item: dict[str, Any], instance_id: str) -> dict[str, str]:
    """Environment for a localhost worker: intake controls, failed-job capture and status."""
    if not oc.is_python_runtime(item):
        return {}
    try:
        control = write_local_controls(item)
    except OSError as error:
        LOG.warning("Could not write intake controls for %s: %s", item.get("id"), error)
        return {}
    directory = local_dir(item["id"])
    return {"MINA_CONTROL_FILE": str(control.resolve()), "MINA_FAILED_JOBS_DIR": str((directory / "failed").resolve()),
            "MINA_RUNTIME_STATUS_FILE": str((directory / f"status-{pc.core().safe(instance_id)}.json").resolve())}


def sync_local() -> None:
    for item in pc.deployments():
        if pc.plane_of(item) != "localhost" or not oc.is_python_runtime(item):
            continue
        directory = local_dir(item["id"])
        try:
            if item.get("state") == "RUNNING":
                write_local_controls(item)
            failed_jobs.collect_local(item, directory / "failed")
        except OSError as error:
            LOG.warning("Local runtime sync failed for %s: %s", item["id"], error)
            continue
        current = {f"status-{pc.core().safe(str(instance.get('id')))}.json" for instance in item.get("instances") or []
                   if instance.get("state") == "RUNNING"}
        instances = []
        for path in sorted(directory.glob("status-*.json")) if directory.is_dir() else []:
            if path.name not in current:
                continue
            try:
                status = clean_status(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
            if status:
                instances.append(status)
        if instances or item.get("state") == "RUNNING":
            oc.record_status(item["id"], "localhost", instances)


def tick() -> dict[str, Any]:
    expired = runtime_commands.expire()
    started = runtime_commands.run_local_commands()
    sync_local()
    automated = runbooks.automate()
    return {"expired": expired, "localCommands": started, "runbooks": len(automated)}


async def loop() -> None:
    while True:
        await asyncio.sleep(SETTINGS["intervalSeconds"])
        try:
            await asyncio.to_thread(tick)
        except Exception:
            LOG.exception("Runtime operations loop failed")


# ------------------------------------------------------------------- install

def install(app: FastAPI, core: Any) -> None:
    pc.bind(core)
    SETTINGS["loops"] = core.env_value("MINA_ADMIN_PRODUCTION_LOOPS", "1").strip() != "0"
    SETTINGS["intervalSeconds"] = max(1, pc.env_int("MINA_ADMIN_RUNTIME_OPS_INTERVAL_SECONDS", 5, 1))
    router = APIRouter(prefix="/api/runtime-ops", tags=["runtime-ops"])
    agent_router = APIRouter(prefix="/api/data-planes/{plane_id}/agent/ops", tags=["runtime-ops-agent"])

    @router.get("/overview")
    def overview(request: Request):
        deployments = [item for item in pc.visible_deployments(request) if oc.is_python_runtime(item)]
        ids = {item["id"] for item in deployments}
        open_jobs = sum(capacity.open_failed_jobs(deployments).values())
        pending = [command for command in runtime_commands.commands() if command["deploymentId"] in ids
                   and command["status"] in {"QUEUED", "DELIVERED"}]
        paused = sum(1 for document in intake_controls.effective_documents(deployments).values()
                     for value in document["starters"].values() if value.get("paused"))
        breakers = sum(1 for item in deployments for value in oc.merged_starter_status(item["id"]).values() if value.get("breaker") == "OPEN")
        return {"time": pc.stamp(), "deployments": len(deployments), "openFailedJobs": open_jobs, "pendingCommands": len(pending),
                "pausedStarters": paused, "openBreakers": breakers,
                "reconnectingStarters": sum(len(oc.reconnecting(item)) for item in deployments),
                "runbooks": sum(1 for value in runbooks.runbooks() if runbooks.visible(request, value))}

    @router.post("/tick")
    def tick_now(request: Request):
        """Run the runtime-operations loop once now (Technology Team)."""
        pc.require_technology(request)
        return tick()

    @agent_router.get("/sync")
    def agent_sync(plane_id: str, request: Request, mode: str | None = None):
        core.require_runtime_agent(request, plane_id)
        oc.agent_seen(plane_id, mode)
        return oc.json_answer({
            "serverTime": pc.utcnow().isoformat(), "commands": runtime_commands.deliver(plane_id),
            "controls": intake_controls.plane_documents(plane_id) if mode not in {"kubernetes", "standalone"} else {}})

    @agent_router.post("/deployments/{deployment_id}/status")
    def agent_status(plane_id: str, deployment_id: str, payload: StatusRequest, request: Request):
        core.require_runtime_agent(request, plane_id)
        item = pc.deployment(deployment_id)
        if item is None or pc.plane_of(item) != plane_id:
            from fastapi import HTTPException
            raise HTTPException(404, "Deployment not found on this data plane")
        instances = [value for value in (clean_status(row) for row in payload.instances) if value]
        oc.record_status(deployment_id, plane_id, instances)
        return {"recorded": len(instances)}

    runtime_commands.register(router, agent_router)
    failed_jobs.register(router, agent_router)
    for module in (intake_controls, schedules, runbooks, capacity, store_operations):
        module.register(router)
    app.include_router(router)
    app.include_router(agent_router)
    if failed_jobs.on_command not in runtime_commands.LISTENERS:
        runtime_commands.LISTENERS.append(failed_jobs.on_command)
    hooks = getattr(core, "WORKER_ENV_HOOKS", None)
    if hooks is not None and worker_environment not in hooks:
        hooks.append(worker_environment)

    async def start() -> None:
        if SETTINGS["loops"]:
            app.state.runtime_ops_task = asyncio.create_task(loop())

    async def stop() -> None:
        task = getattr(app.state, "runtime_ops_task", None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            app.state.runtime_ops_task = None
        # Replay jobs run in LOCAL_EXECUTOR threads, which keep the process
        # alive until each job ends; stop their process trees now.
        from . import job_runner
        await asyncio.to_thread(job_runner.stop_running_jobs)

    app.router.on_startup.append(start)
    app.router.on_shutdown.append(stop)
