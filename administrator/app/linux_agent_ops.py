"""Runtime operations of the standalone Linux agent (``scripts/linux/remote-data-plane-agent.py``).

The same protocol as ``administrator/agent/runtime_ops.py`` with only the standard library and one
thread per job. Each cycle of the agent

1. writes the intake controls (pause, limits, circuit breaker) that the workers read without a restart,
2. uploads the failed jobs that the workers stored, and deletes the files the Control Plane accepted,
3. runs commands (replay, run now) with ``--replay-file``, at most ``MAX_PARALLEL`` at a time.

A command is written to a journal before it starts and never runs twice: when it is delivered again
only its stored result is sent, and one that ran when the agent stopped is reported ``UNKNOWN``.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
from pathlib import Path
from typing import Any, Callable

from .job_runner import run_job_process, stop_running_jobs

MAX_PARALLEL = 4
MAX_JOURNAL = 1000
UPLOAD_BATCH = 50
UPLOAD_BYTES = 8 * 1024 * 1024  # of failed-job files in one request; a proxy may refuse a larger body
RESTARTED = "The data-plane agent restarted while this job ran; it may or may not have completed and is not re-run."


def write_private(path: Path, body: bytes) -> None:
    """Replace ``path`` in one step; nobody else can read it."""
    if path.exists() and path.read_bytes() == body:
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as stream:
        stream.write(body)
    os.replace(temporary, path)


class LinuxAgentOps:
    def __init__(self, root: Path, plane: str, call: Callable[..., Any],
                 job_command: Callable[[dict[str, Any]], tuple[list[str], Path, dict[str, str]]]):
        """``call(method, path, body=None)`` asks the Control Plane; ``job_command(deployment)`` returns the
        arguments, folder and environment of the application, or raises ValueError when it cannot run a job."""
        self.root, self.base = root, f"/api/data-planes/{plane}/agent/ops"
        self.call, self.job_command = call, job_command
        self.supported = True  # False after the Control Plane answered 404 (older version)
        self.running: dict[str, threading.Thread] = {}
        self._lock = threading.Lock()  # of the journal

    # ---------------------------------------------------------------- files
    def folder(self, deployment_id: str) -> Path:
        return self.root / deployment_id

    def worker_variables(self, deployment_id: str) -> dict[str, str]:
        folder = self.folder(deployment_id)
        try:  # the inputs of failed jobs are business data
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError as error:
            self._note(f"could not prepare {folder}: {error}")
        return {"MINA_CONTROL_FILE": str(folder / "controls.json"), "MINA_FAILED_JOBS_DIR": str(folder / "failed")}

    def journal(self) -> dict[str, Any]:
        try:
            value = json.loads((self.root / "journal.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def _record(self, command_id: str, entry: dict[str, Any]) -> None:
        with self._lock:
            value = {**self.journal(), command_id: {**entry, "at": time.time()}}
            if len(value) > MAX_JOURNAL:
                value = dict(sorted(value.items(), key=lambda pair: pair[1].get("at", 0))[-MAX_JOURNAL:])
            write_private(self.root / "journal.json", json.dumps(value).encode("utf-8"))

    @staticmethod
    def _note(text: str) -> None:
        print(f"Runtime operations: {text}", file=sys.stderr, flush=True)

    # ----------------------------------------------------------------- sync
    def sync(self, deployments: list[dict[str, Any]], active: list[str]) -> None:
        """``deployments`` are assigned to this agent, ``active`` are the ids of those with workers."""
        if not self.supported:
            return
        try:
            document = self.call("GET", f"{self.base}/sync?mode=local")
        except urllib.error.HTTPError as error:
            if error.code == 404:
                self.supported = False
                return
            raise
        if not isinstance(document, dict):
            return
        assigned = {item["id"]: item for item in deployments}
        for deployment_id, controls in (document.get("controls") or {}).items():
            if deployment_id in assigned:
                self._alone(f"intake controls of {deployment_id}", write_private, self.folder(deployment_id) / "controls.json",
                            json.dumps(controls, sort_keys=True).encode("utf-8"))
        for deployment_id in active:
            self._alone(f"failed jobs of {deployment_id}", self._upload_failed_jobs, deployment_id)
        for command in document.get("commands") or []:
            if isinstance(command, dict) and isinstance(command.get("id"), str) and command["id"]:
                self._alone(f"command {command['id']}", self._handle, command, assigned.get(command.get("deploymentId")))

    def _alone(self, label: str, work: Callable[..., None], *arguments: Any) -> None:
        """A problem of one application or command does not stop the others. A lost connection ends the cycle."""
        try:
            work(*arguments)
        except (urllib.error.HTTPError, ValueError, KeyError) as error:
            self._note(f"{label} could not be exchanged: {type(error).__name__}: {error}")
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            raise
        except OSError as error:
            self._note(f"{label}: {error}")

    def _upload_failed_jobs(self, deployment_id: str) -> None:
        batch: list[tuple[Path, dict[str, Any]]] = []
        size = 0
        for path in sorted((self.folder(deployment_id) / "failed").glob("*.json"))[:UPLOAD_BATCH * 4]:
            try:
                length = path.stat().st_size
                # NaN and Infinity cannot be sent; one such record must not stop the others.
                job = json.loads(path.read_text(encoding="utf-8"), parse_constant=str)
            except FileNotFoundError:
                continue
            except ValueError:
                job = None
            if not isinstance(job, dict):  # cut off by a crash of the worker
                path.unlink()
                continue
            if batch and (len(batch) >= UPLOAD_BATCH or size + length > UPLOAD_BYTES):
                self._send_failed_jobs(deployment_id, batch)
                batch, size = [], 0
            batch.append((path, job))
            size += length
        if batch:
            self._send_failed_jobs(deployment_id, batch)

    def _send_failed_jobs(self, deployment_id: str, batch: list[tuple[Path, dict[str, Any]]]) -> None:
        answer = self.call("POST", f"{self.base}/deployments/{deployment_id}/failed-jobs", {"jobs": [job for _, job in batch]})
        accepted = set(answer.get("accepted") or [])
        for path, job in batch:
            if job.get("id") in accepted:
                path.unlink(missing_ok=True)

    # ------------------------------------------------------------- commands
    def _send_result(self, command_id: str, status: str, result: dict[str, Any]) -> None:
        self.call("POST", f"{self.base}/commands/{command_id}/result", {
            "status": status, "exitCode": result.get("exitCode"), "message": str(result.get("message") or "")[:2000],
            "stderrTail": str(result.get("stderrTail") or "")[-8000:],
            "report": {key: result.get(key) for key in ("jobStatus", "correlationId", "runId", "durationMs", "fault", "outputPreview", "output")
                       if key != "output" or result.get("output") is not None}})

    def _finish(self, command_id: str, status: str, result: dict[str, Any]) -> None:
        # Message content goes to the operator who asked for it; it is not kept in the journal.
        self._record(command_id, {"state": "done", "status": status, "result": {key: value for key, value in result.items() if key != "output"}})
        self._send_result(command_id, status, result)

    def _handle(self, command: dict[str, Any], deployment: dict[str, Any] | None) -> None:
        command_id = command["id"]
        if command_id in self.running:
            return
        entry = self.journal().get(command_id)
        if entry is not None:
            if entry.get("state") == "done":
                self._send_result(command_id, entry["status"], entry.get("result") or {})
            else:
                self._finish(command_id, "UNKNOWN", {"message": RESTARTED})
            return
        try:
            if command.get("type") != "run-job":
                raise ValueError(f"Unsupported runtime command {command.get('type')!r}; upgrade the data-plane agent")
            if deployment is None:
                raise ValueError("The deployment is not assigned to this data plane")
            prepared = self.job_command(deployment)
        except ValueError as problem:
            self._finish(command_id, "FAILED", {"message": str(problem)})
            return
        if len(self.running) >= MAX_PARALLEL:
            return  # delivered again with the next cycle
        self._record(command_id, {"state": "running"})  # before the job starts: at most once
        thread = self.running[command_id] = threading.Thread(target=self._run, args=(command, prepared), daemon=True)
        thread.start()

    def _run(self, command: dict[str, Any], prepared: tuple[list[str], Path, dict[str, str]]) -> None:
        command_id = command["id"]
        try:
            try:
                timeout = max(5, min(3600, int(command.get("timeoutSeconds") or 300)))
                status, result = run_job_process(*prepared, command.get("job") or {}, timeout)
            except Exception as error:  # report it; never leave the command running
                status, result = "FAILED", {"message": f"The agent could not run the job: {error}"}
            self._finish(command_id, status, result)
        except Exception as error:
            self._note(f"the result of command {command_id} is sent with the next cycle: {type(error).__name__}: {error}")
        finally:
            self.running.pop(command_id, None)

    def shutdown(self, seconds: float = 5.0) -> None:
        """Stop running jobs with their processes and give them a moment to report UNKNOWN."""
        threads = list(self.running.values())
        if not threads:
            return
        stop_running_jobs()
        end = time.monotonic() + seconds
        for thread in threads:
            thread.join(max(0.0, end - time.monotonic()))