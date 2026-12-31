"""Runtime command channel between the Control Plane and Data Plane agents.

Operators (and runbooks) queue commands for a deployment; the agent of the
deployment's Data Plane collects them on its next poll
(``GET /api/data-planes/{plane}/agent/ops/sync``), runs them and posts the
result. Deployments on the Control Plane's own ``localhost`` plane are run by
the Control Plane itself.

Delivery semantics:

* **Queued while offline.** A command waits for the agent until
  ``expiresAt`` (default 15 minutes, at most 24 hours) and then fails
  clearly as ``EXPIRED``; nothing runs late by surprise.
* **At most once.** A delivered command is re-sent on every poll until its
  result arrives (a lost response is not a lost command). The agent journals
  every command id on disk *before* running it and never runs an id twice;
  a re-sent finished command only re-posts its stored result.
* **Lease.** A delivered command without a result after its lease
  (timeout + 2 minutes) becomes ``UNKNOWN``: the job may or may not have run,
  so it is never re-run automatically. While the agent keeps polling (and is
  sent the command again) the lease is renewed: the agent runs at most a few
  jobs at a time, so a delivered command can wait there before it starts.
  Renewal is capped (``MAX_DELIVERY_BATCH`` timeouts after delivery). A real
  result that arrives after the lease ended still replaces ``UNKNOWN``.
* **Undeployed or moved.** Queued commands of a deployment that was undeployed
  or moved to another machine are cancelled instead of delivered.

Command inputs (job payloads) are encrypted at rest with the Control Plane
key and only sent to the owning agent.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import job_runner
from . import ops_common as oc
from . import prod_common as pc

COMMANDS_FILE = "commands.json"
TYPES = {"run-job"}
FINAL = {"SUCCEEDED", "FAILED", "EXPIRED", "CANCELLED", "UNKNOWN"}
MAX_COMMANDS = 5000
KEEP_FINISHED_DAYS = 14
DEFAULT_EXPIRY_SECONDS = 15 * 60
MAX_EXPIRY_SECONDS = 24 * 3600
DEFAULT_TIMEOUT_SECONDS = 300
MAX_TIMEOUT_SECONDS = 3600
LEASE_GRACE_SECONDS = 120
MAX_DELIVERY_BATCH = 10
LISTENERS: list[Callable[[dict[str, Any]], None]] = []
LOCAL_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="mina-local-command")
_LOCAL_RUNNING: set[str] = set()
_LOCAL_LOCK = threading.Lock()


class ResultRequest(BaseModel):
    status: str
    exitCode: int | None = None
    report: dict[str, Any] = Field(default_factory=dict)
    stderrTail: str = Field(default="", max_length=20000)
    message: str = Field(default="", max_length=2000)


def commands() -> list[dict[str, Any]]:
    return oc.load(COMMANDS_FILE, [])


def public(command: dict[str, Any]) -> dict[str, Any]:
    """API view: never the sealed input."""
    return {key: value for key, value in command.items() if key != "sealedInput"}


def enqueue(item: dict[str, Any], spec: dict[str, Any], job_input: Any, *, identity: dict[str, Any], reason: str,
            origin: dict[str, Any], expires_in: int | None = None, timeout: int | None = None) -> dict[str, Any]:
    """Queue a ``run-job`` command for a deployment. Caller has checked permissions."""
    if not oc.is_python_runtime(item):
        raise HTTPException(409, "Runtime commands need a Python archive deployment (application/main.py)")
    if item.get("state") == "UNDEPLOYED":
        raise HTTPException(409, "The deployment is undeployed")
    expiry = max(30, min(MAX_EXPIRY_SECONDS, int(expires_in or DEFAULT_EXPIRY_SECONDS)))
    timeout = max(5, min(MAX_TIMEOUT_SECONDS, int(timeout or DEFAULT_TIMEOUT_SECONDS)))
    now = pc.utcnow()
    command = {"id": pc.new_id(), "type": "run-job", "deploymentId": item["id"], "dataPlaneId": pc.plane_of(item),
               "teamId": item.get("teamId") or pc.core().TECHNOLOGY_TEAM_ID, "application": item.get("application"),
               "status": "QUEUED", "createdAt": now.isoformat(), "createdBy": pc.actor(identity), "reason": reason,
               "origin": origin, "expiresAt": (now + timedelta(seconds=expiry)).isoformat(), "timeoutSeconds": timeout,
               "spec": {**{key: spec.get(key) for key in ("taskId", "entryActivityId", "mode", "inputEncoding")},
                        **({"inputTypes": spec["inputTypes"]} if spec.get("inputTypes") else {})},
               "sealedInput": oc.seal(job_input), "attempts": 0}
    with oc.lock():
        values = prune(commands())
        if sum(1 for value in values if value["status"] in {"QUEUED", "DELIVERED"} and value["deploymentId"] == item["id"]) >= 500:
            raise HTTPException(429, "500 commands are already pending for this deployment; wait for the agent to work through them")
        values.append(command)
        oc.save(COMMANDS_FILE, values)
    return command


def prune(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cutoff = pc.utcnow() - timedelta(days=KEEP_FINISHED_DAYS)
    kept = [value for value in values if value.get("status") not in FINAL
            or (pc.parse_time(value.get("completedAt") or value.get("createdAt")) or cutoff) > cutoff]
    if len(kept) > MAX_COMMANDS:
        finished = [value for value in kept if value.get("status") in FINAL]
        drop = {value["id"] for value in finished[:len(kept) - MAX_COMMANDS]}
        kept = [value for value in kept if value["id"] not in drop]
    return kept


def _notify(command: dict[str, Any]) -> None:
    for listener in list(LISTENERS):
        try:
            listener(command)
        except Exception:  # a listener must never break delivery
            import logging
            logging.getLogger(__name__).exception("Runtime command listener failed")


def finish(command_id: str, status: str, result: dict[str, Any], *, plane_id: str | None = None,
           allow_unknown: bool = False) -> dict[str, Any]:
    """Record a result once. Repeated results for a finished command are ignored (idempotent)."""
    output = result.get("output")
    result = {key: value for key, value in result.items() if key != "output"}  # content is never written to the command file
    if status not in {"SUCCEEDED", "FAILED"} and not (allow_unknown and status == "UNKNOWN"):
        raise HTTPException(422, "status must be SUCCEEDED or FAILED")
    with oc.lock():
        values = commands()
        command = next((value for value in values if value.get("id") == command_id), None)
        if command is None or (plane_id is not None and command.get("dataPlaneId") != plane_id):
            raise HTTPException(404, "Command not found")
        late = (command["status"] == "UNKNOWN" and command.get("leaseExpired") and plane_id is not None
                and status in {"SUCCEEDED", "FAILED"})
        if command["status"] in FINAL and not late:
            return public(command)
        if late:  # the agent was cut off longer than the lease; its real outcome wins
            command.pop("leaseExpired", None)
            result = {**result, "lateResult": True}
        command.update(status=status, completedAt=pc.utcnow().isoformat(), result=result)
        command.pop("sealedInput", None)  # the job input is not kept after the command finished
        if isinstance(output, dict) and (command.get("origin") or {}).get("kind") in {"store", "store-read"}:
            from . import store_operations
            store_operations.keep_result(command_id, output)  # before the command shows as finished
        oc.save(COMMANDS_FILE, values)
    _notify(command)
    return public(command)


def expire() -> int:
    """Expire undelivered commands and mark lapsed leases UNKNOWN."""
    changed: list[dict[str, Any]] = []
    now = pc.utcnow()
    with oc.lock():
        values = commands()
        for command in values:
            if command["status"] == "QUEUED" and (pc.parse_time(command.get("expiresAt")) or now) <= now:
                command.update(status="EXPIRED", completedAt=now.isoformat(), result={
                    "message": "The data plane agent did not collect the command before it expired "
                               "(agent offline, or an agent version without runtime operations)."})
            elif command["status"] == "DELIVERED" and (pc.parse_time(command.get("leaseUntil")) or now) <= now:
                command.update(status="UNKNOWN", completedAt=now.isoformat(), leaseExpired=True, result={
                    "message": "No result was reported before the lease ended; the job may or may not have run. "
                               "It is not re-run automatically."})
            else:
                continue
            command.pop("sealedInput", None)
            changed.append(command)
        if changed:
            oc.save(COMMANDS_FILE, prune(values))
    for command in changed:
        _notify(command)
    return len(changed)


def deliver(plane_id: str) -> list[dict[str, Any]]:
    """Commands for an agent: newly queued ones become DELIVERED; delivered ones are re-sent until a result arrives."""
    expire()
    now = pc.utcnow()
    output, cancelled = [], []
    with oc.lock():
        values = commands()
        changed = False
        active = None
        for command in values:
            if command.get("dataPlaneId") != plane_id or command["status"] not in {"QUEUED", "DELIVERED"}:
                continue
            if len(output) >= MAX_DELIVERY_BATCH:
                break
            if command["status"] == "QUEUED":
                if active is None:
                    active = {item["id"]: pc.plane_of(item) for item in pc.deployments()}
                if active.get(command["deploymentId"]) != plane_id:  # undeployed (or removed) or moved since it was queued
                    command.update(status="CANCELLED", completedAt=now.isoformat(), result={"message": (
                        "The deployment was moved to another machine before the command was collected. Send it again"
                        if command["deploymentId"] in active else
                        "The deployment was undeployed before the agent collected the command")})
                    command.pop("sealedInput", None)
                    cancelled.append(command)
                    changed = True
                    continue
                command.update(status="DELIVERED", deliveredAt=now.isoformat(), attempts=int(command.get("attempts") or 0) + 1,
                               leaseUntil=(now + timedelta(seconds=command["timeoutSeconds"] + LEASE_GRACE_SECONDS)).isoformat())
                changed = True
            else:
                changed = _renew_lease(command, now) or changed
            output.append({"id": command["id"], "type": command["type"], "deploymentId": command["deploymentId"],
                           "timeoutSeconds": command["timeoutSeconds"],
                           "job": {**command["spec"], "input": oc.unseal(command.get("sealedInput"))}})
        if changed:
            oc.save(COMMANDS_FILE, values)
    for command in cancelled:
        _notify(command)
    return output


def _renew_lease(command: dict[str, Any], now) -> bool:
    """Keep the lease of a re-sent command alive while its agent polls (bounded).

    Written only when less than half the grace period is left, so a polling
    agent does not rewrite the command file on every poll."""
    lease = pc.parse_time(command.get("leaseUntil"))
    delivered = pc.parse_time(command.get("deliveredAt"))
    if lease is None or delivered is None or (lease - now).total_seconds() > LEASE_GRACE_SECONDS / 2:
        return False
    cap = delivered + timedelta(seconds=int(command["timeoutSeconds"]) * MAX_DELIVERY_BATCH + LEASE_GRACE_SECONDS)
    renewed = min(now + timedelta(seconds=LEASE_GRACE_SECONDS), cap)
    if renewed <= lease:
        return False
    command["leaseUntil"] = renewed.isoformat()
    return True


def cancel(command_id: str, request: Request) -> dict[str, Any]:
    with oc.lock():
        values = commands()
        command = next((value for value in values if value.get("id") == command_id), None)
        if command is None or command["deploymentId"] not in oc.visible_ids(request):
            raise HTTPException(404, "Command not found")
        item, identity = oc.writable_deployment(request, command["deploymentId"])
        if command["status"] != "QUEUED":
            raise HTTPException(409, f"Only queued commands can be cancelled; this one is {command['status']}")
        command.update(status="CANCELLED", completedAt=pc.utcnow().isoformat(), result={"message": f"Cancelled by {identity.get('name')}"})
        command.pop("sealedInput", None)
        oc.save(COMMANDS_FILE, values)
    pc.audit("runtime.command.cancel", command["deploymentId"], f"{command_id} {command.get('origin', {}).get('kind', '')}",
             identity=identity, team_id=item.get("teamId"))
    _notify(command)
    return public(command)


# ---------------------------------------------------------- local execution

def local_environment(item: dict[str, Any]) -> dict[str, str]:
    """The worker environment of a localhost deployment (secrets, profile, lookups), without intake hooks."""
    core = pc.core()
    environment = core.worker_environment()
    environment["PYTHONUNBUFFERED"] = "1"
    environment.update(core.worker_secret_values(item))
    environment.update({"MINA_DEPLOYMENT_ID": item["id"], "MINA_INSTANCE_ID": f"{item['id'][:8]}-replay",
                        "MINA_ENVIRONMENT": item["environment"],
                        "MINA_APPLICATION_DIR": str(core.deployment_package_path(item) / "application")})
    environment.update(core.application_environment({key: environment[key] for key in
                                                     ("MINA_DEPLOYMENT_ID", "MINA_INSTANCE_ID", "MINA_ENVIRONMENT", "MINA_APPLICATION_DIR")}))
    if core.lookup_names(item):
        path = core.lookup_path(item)
        if path.exists():
            environment["MINA_LOOKUP_FILE"] = str(path.resolve())
    for key in ("MINA_CONTROL_FILE", "MINA_FAILED_JOBS_DIR", "MINA_RUNTIME_STATUS_FILE", "MINA_WORKER_HEARTBEAT_FILE",
                "MINA_STARTERS_FILE", "MINA_STARTERS_STATUS_FILE"):
        environment.pop(key, None)
    return environment


def _mark_started(command_id: str) -> dict[str, Any] | None:
    """Journal the start of a local command; None when it already started once (at most once)."""
    with oc.lock():
        values = commands()
        command = next((value for value in values if value.get("id") == command_id), None)
        if command is None or command["status"] != "DELIVERED" or command.get("startedAt"):
            return None
        command["startedAt"] = pc.utcnow().isoformat()
        oc.save(COMMANDS_FILE, values)
        return dict(command)


def _run_local(command_id: str) -> None:
    try:
        command = _mark_started(command_id)
        if command is None:
            return
        item = pc.deployment(command["deploymentId"])
        if item is None:
            finish(command_id, "FAILED", {"message": "The deployment no longer exists"})
            return
        core = pc.core()
        try:
            arguments = core.runtime_arguments(item, f"{item['id'][:8]}-replay")
        except HTTPException as error:
            finish(command_id, "FAILED", {"message": str(error.detail)})
            return
        job = {**command["spec"], "input": oc.unseal(command.get("sealedInput"))}
        status, result = job_runner.run_job_process(list(arguments), core.deployment_package_path(item), local_environment(item), job,
                                         int(command["timeoutSeconds"]))
        # UNKNOWN: the job was stopped because the Control Plane shut down.
        finish(command_id, status, result, allow_unknown=status == "UNKNOWN")
    except Exception as error:  # never leave a local command DELIVERED forever
        try:
            finish(command_id, "FAILED", {"message": f"Local execution failed: {error}"})
        except HTTPException:
            pass
    finally:
        with _LOCAL_LOCK:
            _LOCAL_RUNNING.discard(command_id)


def run_local_commands(wait: bool = False) -> int:
    """Run queued commands of the localhost plane in a small thread pool."""
    started = []
    delivered = deliver("localhost")
    journal = {value["id"]: value for value in commands() if value.get("dataPlaneId") == "localhost"}
    for command in delivered:
        with _LOCAL_LOCK:
            if command["id"] in _LOCAL_RUNNING:
                continue
            if journal.get(command["id"], {}).get("startedAt"):
                interrupted = True
            else:
                interrupted = False
                _LOCAL_RUNNING.add(command["id"])
        if interrupted:  # started before a Control Plane restart: outcome unknown, never re-run
            finish(command["id"], "UNKNOWN", {"message": "The Control Plane restarted while this job ran; "
                                                         "it may or may not have completed and is not re-run."},
                   allow_unknown=True)
            continue
        started.append(LOCAL_EXECUTOR.submit(_run_local, command["id"]))
    if wait:
        for future in started:
            future.result()
    return len(started)


# -------------------------------------------------------------------- routes

def register(router: APIRouter, agent_router: APIRouter) -> None:
    @router.get("/commands")
    def list_commands(request: Request, deploymentId: str | None = None, status: str | None = None, limit: int = 100):
        visible = oc.visible_ids(request)
        values = [public(value) for value in reversed(commands()) if value["deploymentId"] in visible
                  and (value.get("origin") or {}).get("kind") != "store-read"
                  and (not deploymentId or value["deploymentId"] == deploymentId)
                  and (not status or value["status"] == status.upper())]
        return values[:max(1, min(limit, 500))]

    @router.post("/commands/{command_id}/cancel")
    def cancel_command(command_id: str, request: Request):
        return cancel(command_id, request)

    @agent_router.post("/commands/{command_id}/result")
    def command_result(plane_id: str, command_id: str, payload: ResultRequest, request: Request):
        pc.core().require_runtime_agent(request, plane_id)
        result = {key: value for key, value in (payload.report or {}).items()
                  if key in {"jobStatus", "correlationId", "runId", "durationMs", "fault", "outputPreview", "exitCode", "output"}}
        result = {**{key: pc.text(value, 4000) if isinstance(value, str) else value for key, value in result.items()},
                  "exitCode": payload.exitCode, "stderrTail": payload.stderrTail[-8000:],
                  "message": pc.text(payload.message, 2000) or ("Job completed" if payload.status == "SUCCEEDED" else "Job failed")}
        if isinstance(result.get("fault"), dict):
            result["fault"] = {pc.text(key, 80): pc.text(value, 2000) for key, value in list(result["fault"].items())[:12]}
        elif result.get("fault") is not None:
            result["fault"] = {"message": pc.text(result["fault"], 2000)}
        # UNKNOWN: the agent restarted while the job ran, so it cannot say whether the job completed.
        return finish(command_id, payload.status, result, plane_id=plane_id, allow_unknown=True)
