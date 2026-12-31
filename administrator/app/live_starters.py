"""Start and stop Starter Tasks without restarting the workers of an application.

Used by the Control Plane for its own workers and by both data-plane agents. Every worker gets two files
beside its log: ``<instance>.starters`` says which Starter Tasks must run, and the worker answers in
``<instance>.starters-status`` (backend/app/live_starters.py). A worker without an answer file is an older
export or is still starting: the caller restarts it, as before.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

CONTROL_SUFFIX, STATUS_SUFFIX = ".starters", ".starters-status"
ANSWER_MARGIN_SECONDS = 15  # added to the time that running jobs get to finish


def _read(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _write(path: Path, value: dict[str, Any]) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value), encoding="utf-8")
    for attempt in range(20):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:  # Windows: the worker is reading the file
            if attempt == 19:
                raise
            time.sleep(0.02)


def enabled_of(states: dict[str, Any] | None) -> list[str]:
    return [task_id for task_id, state in (states or {}).items() if state != "STOPPED"]


def prepare(log: Path, enabled: list[str]) -> dict[str, str]:
    """Environment of a worker that is about to start; forgets the answer of the worker before it."""
    control, status = log.with_suffix(CONTROL_SUFFIX), log.with_suffix(STATUS_SUFFIX)
    try:
        status.unlink(missing_ok=True)
        _write(control, {"revision": uuid4().hex, "enabled": enabled})
    except OSError:
        return {}  # the worker then follows MINA_ENABLED_STARTERS only
    return {"MINA_STARTERS_FILE": str(control.resolve()), "MINA_STARTERS_STATUS_FILE": str(status.resolve())}


def supported(logs: list[Path]) -> bool:
    return bool(logs) and all(_read(log.with_suffix(STATUS_SUFFIX)) is not None for log in logs)


def reconcile(logs: list[Path], enabled: list[str], grace: float | None = None) -> str:
    """Ask the workers for exactly these Starter Tasks: ``done``, ``waiting``, or ``restart`` when they cannot do it."""
    if not supported(logs):
        return "restart"
    waiting = False
    for log in logs:
        path = log.with_suffix(CONTROL_SUFFIX)
        control = _read(path) or {}
        if sorted(control.get("enabled") or []) != sorted(enabled):
            control = {"revision": uuid4().hex, "enabled": enabled, "requestedAt": time.time()}
            try:
                _write(path, control)
            except OSError:
                return "restart"
        if (_read(log.with_suffix(STATUS_SUFFIX)) or {}).get("revision") != control.get("revision"):
            age = time.time() - float(control.get("requestedAt") or 0)
            if not 0 <= age <= (30 if grace is None else grace) + ANSWER_MARGIN_SECONDS:
                return "restart"
            waiting = True
    return "waiting" if waiting else "done"


def errors(logs: list[Path]) -> dict[str, str]:
    """Starter Tasks that a worker could not start, with the reason."""
    output: dict[str, str] = {}
    for log in logs:
        found = (_read(log.with_suffix(STATUS_SUFFIX)) or {}).get("errors")
        for task_id, message in (found.items() if isinstance(found, dict) else ()):
            output.setdefault(str(task_id)[:160], str(message)[:1000])
    return output


def with_errors(health: dict[str, Any], logs: list[Path]) -> dict[str, Any]:
    """The health of workers that run, but could not start one of their Starter Tasks."""
    problems = errors(logs) if health.get("status") == "HEALTHY" else {}
    if not problems:
        return health
    return {**health, "status": "DEGRADED", "message": "; ".join(f"Starter Task {task_id} could not start: {text}" for task_id, text in problems.items())[:2000]}


def switch(logs: list[Path], enabled: list[str], grace: float | None = None, wait: float | None = None) -> str:
    """``reconcile`` until the workers answered, for at most ``wait`` seconds when given."""
    end = None if wait is None else time.monotonic() + wait
    while (state := reconcile(logs, enabled, grace)) == "waiting" and (end is None or time.monotonic() < end):
        time.sleep(0.1)
    return state


def base_generation(item: dict[str, Any]) -> Any:
    """The generation of the last change that needs new workers.

    Every change has a new ``runtimeGeneration``, which is all that older agents look at. ``liveGeneration``
    tells newer agents that only the choice of Starter Tasks changed since ``base``."""
    live = item.get("liveGeneration")
    current = item.get("runtimeGeneration")
    return live.get("base") if isinstance(live, dict) and live.get("current") == current else current


def next_generation(item: dict[str, Any]) -> None:
    """Record a change of the Starter Tasks of a remote deployment."""
    base = base_generation(item)
    item["runtimeGeneration"] = uuid4().hex
    if item.get("configurationPending"):
        item.pop("liveGeneration", None)  # the saved configuration needs new workers
    else:
        item["liveGeneration"] = {"base": base, "current": item["runtimeGeneration"]}
