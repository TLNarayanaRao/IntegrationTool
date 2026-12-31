"""Run one job of an exported Python application with ``--replay-file``.

Shared by the Control Plane (localhost commands) and the Data Plane agent, so
it imports only the standard library.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

RUNTIME_HOOK_VARIABLES = ("MINA_CONTROL_FILE", "MINA_FAILED_JOBS_DIR", "MINA_RUNTIME_STATUS_FILE", "MINA_WORKER_HEARTBEAT_FILE",
                          "MINA_STARTERS_FILE", "MINA_STARTERS_STATUS_FILE")
_LIVE_LOCK = threading.Lock()
_LIVE: set[subprocess.Popen] = set()  # jobs running in this process
_STOPPED_FOR_SHUTDOWN: set[subprocess.Popen] = set()


def run_job_process(arguments: list[str], cwd: Path, environment: dict[str, str], job: dict[str, Any],
                    timeout: int) -> tuple[str, dict[str, Any]]:
    """Run ``<engine> --replay-file`` and turn its output into (status, result).

    The job file is private to this run (0600 on POSIX) and removed afterwards.
    A replayed job is not captured as a new failed job and takes no part in
    the workers' intake controls."""
    environment = {key: value for key, value in environment.items() if key not in RUNTIME_HOOK_VARIABLES}
    directory = cwd.parent if cwd.parent.exists() else None
    handle, path = tempfile.mkstemp(prefix=".mina-job-", suffix=".json", dir=str(directory) if directory else None)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(job, stream)
        # The job leads its own process group so a timeout can stop the whole
        # tree: the runtime may start a Java bridge or SAP worker of its own.
        options: dict[str, Any] = {}
        if os.name == "nt":
            options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            options["start_new_session"] = True
        try:
            process = subprocess.Popen([*arguments, "--replay-file", path], cwd=cwd, env=environment, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options)
        except OSError as error:
            return "FAILED", {"message": f"The runtime could not be started: {error}", "exitCode": None}
        with _LIVE_LOCK:
            _LIVE.add(process)
        stopped_for_shutdown = False
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _stop_tree(process)
            return "FAILED", {"message": f"The job did not finish within {timeout} seconds and was stopped", "exitCode": None}
        except BaseException:
            _stop_tree(process)
            raise
        finally:
            with _LIVE_LOCK:
                _LIVE.discard(process)
                stopped_for_shutdown = process in _STOPPED_FOR_SHUTDOWN
                _STOPPED_FOR_SHUTDOWN.discard(process)
        if stopped_for_shutdown:
            return "UNKNOWN", {"message": "The job was stopped because its host (Control Plane or data-plane agent) shut down; "
                                          "it may or may not have completed and is not re-run.", "exitCode": process.returncode}
        return interpret(process.returncode, stdout.decode("utf-8", "backslashreplace"), stderr.decode("utf-8", "backslashreplace"),
                         keep_output=job.get("mode") == "store")
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def stop_running_jobs() -> int:
    """Kill every job this process is running, with its descendants.

    Called when the Control Plane or the agent shuts down. Job threads used to
    keep the process alive until each job ended (up to an hour), and a job's
    tree was orphaned when the host was then killed. The job's own thread
    reaps it and reports UNKNOWN."""
    from .worker_shutdown import WorkerStop

    with _LIVE_LOCK:
        processes = list(_LIVE)
        _STOPPED_FOR_SHUTDOWN.update(processes)
    for process in processes:
        WorkerStop(process, group=True, label="replay job").kill()
    return len(processes)


def _stop_tree(process: subprocess.Popen) -> None:
    """Kill the job and every descendant (worker_shutdown), then reap it.

    subprocess.run killed only the direct child; a grandchild kept running and,
    on Windows, kept the output pipe open so the timeout waited for it too."""
    from .worker_shutdown import FORCE_WAIT_SECONDS, WorkerStop

    WorkerStop(process, group=True, label="replay job").kill()
    try:
        process.communicate(timeout=FORCE_WAIT_SECONDS)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        for stream in (process.stdout, process.stderr):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass
        try:
            process.wait(timeout=FORCE_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            pass


def interpret(exit_code: int | None, stdout: str, stderr: str, keep_output: bool = False) -> tuple[str, dict[str, Any]]:
    report: dict[str, Any] = {}
    for line in reversed([line for line in stdout.split("\n") if line.strip()]):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict) and "status" in value:
            report = value
            break
    result = {"exitCode": exit_code, "jobStatus": report.get("status"), "correlationId": report.get("correlationId"),
              "runId": report.get("runId"), "durationMs": report.get("durationMs"), "fault": report.get("fault"),
              "outputPreview": json.dumps(report.get("output"), default=str)[:4000] if "output" in report else None,
              "stderrTail": "\n".join(stderr.replace("\r\n", "\n").removesuffix("\n").split("\n")[-40:])[-8000:]}
    if keep_output:  # an answer for the operator who asked (message stores, golden records), not a job result
        result["outputPreview"] = None
        if isinstance(report.get("output"), dict):
            result["output"] = report["output"]
    if exit_code == 0 and report.get("status") == "completed":
        return "SUCCEEDED", {**result, "message": "Job completed"}
    message = (report.get("fault") or {}).get("message") if isinstance(report.get("fault"), dict) else None
    return "FAILED", {**result, "message": message or f"Job failed (exit code {exit_code})"}
