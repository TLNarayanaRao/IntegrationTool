"""Run one job of an exported Python application with ``--replay-file``.

Shared by the Control Plane (localhost commands) and the Data Plane agent, so
it imports only the standard library.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

RUNTIME_HOOK_VARIABLES = ("MINA_CONTROL_FILE", "MINA_FAILED_JOBS_DIR", "MINA_RUNTIME_STATUS_FILE", "MINA_WORKER_HEARTBEAT_FILE")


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
            json.dump(job, stream, ensure_ascii=False)
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW") else 0
        try:
            completed = subprocess.run([*arguments, "--replay-file", path], cwd=cwd, env=environment, capture_output=True,
                                       timeout=timeout, creationflags=flags)
        except subprocess.TimeoutExpired:
            return "FAILED", {"message": f"The job did not finish within {timeout} seconds and was stopped", "exitCode": None}
        except OSError as error:
            return "FAILED", {"message": f"The runtime could not be started: {error}", "exitCode": None}
        return interpret(completed.returncode, completed.stdout.decode("utf-8", "replace"), completed.stderr.decode("utf-8", "replace"))
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def interpret(exit_code: int | None, stdout: str, stderr: str) -> tuple[str, dict[str, Any]]:
    report: dict[str, Any] = {}
    for line in reversed([line for line in stdout.splitlines() if line.strip()]):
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
              "stderrTail": "\n".join(stderr.splitlines()[-40:])[-8000:]}
    if exit_code == 0 and report.get("status") == "completed":
        return "SUCCEEDED", {**result, "message": "Job completed"}
    message = (report.get("fault") or {}).get("message") if isinstance(report.get("fault"), dict) else None
    return "FAILED", {**result, "message": message or f"Job failed (exit code {exit_code})"}
