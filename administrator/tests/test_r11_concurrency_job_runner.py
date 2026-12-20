"""R11 concurrency: a job_runner timeout stops the whole process tree.

The runtime of a replayed job can start children of its own (a Java bridge, a
SAP worker). A timeout used to kill only the direct child: the grandchild kept
running, and on Windows subprocess.run then waited for the grandchild to close
the inherited output pipe, so the "timeout" lasted as long as the grandchild."""
from __future__ import annotations

import os
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

from administrator.app import job_runner

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

GRANDCHILD_SECONDS = 20


def _alive(pid: int) -> bool:
    if psutil is not None:
        try:
            process = psutil.Process(pid)
            return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
        except psutil.Error:
            return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class JobRunnerTimeoutTreeTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="r11-job-runner-"))
        self.pid_file = self.folder / "grandchild.pid"
        self.grandchild_pid = None

    def tearDown(self):
        if self.grandchild_pid and _alive(self.grandchild_pid) and psutil is not None:
            try:
                psutil.Process(self.grandchild_pid).kill()
            except psutil.Error:
                pass
        import shutil
        shutil.rmtree(self.folder, ignore_errors=True)

    def test_timeout_kills_grandchildren_and_returns_promptly(self):
        script = self.folder / "engine.py"
        script.write_text(textwrap.dedent(f"""
            import subprocess, sys, time
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep({GRANDCHILD_SECONDS})"])
            open({str(self.pid_file)!r}, "w").write(str(child.pid))
            time.sleep({GRANDCHILD_SECONDS})
        """), encoding="utf-8")
        cwd = self.folder / "work"
        cwd.mkdir()
        started = time.monotonic()
        status, result = job_runner.run_job_process([sys.executable, str(script)], cwd, dict(os.environ), {"input": 1}, timeout=2)
        elapsed = time.monotonic() - started
        self.assertEqual(status, "FAILED")
        self.assertIn("did not finish within 2 seconds", result["message"])
        self.assertLess(elapsed, 10, f"timeout took {elapsed:.1f} s")
        self.grandchild_pid = int(self.pid_file.read_text())
        deadline = time.monotonic() + 5
        while _alive(self.grandchild_pid) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(_alive(self.grandchild_pid), "the grandchild survived the job timeout")
        self.assertEqual(list(cwd.parent.glob(".mina-job-*.json")), [])

    def test_host_shutdown_stops_running_jobs_and_reports_unknown(self):
        import threading
        script = self.folder / "engine.py"
        script.write_text(textwrap.dedent(f"""
            import subprocess, sys, time
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep({GRANDCHILD_SECONDS})"])
            open({str(self.pid_file)!r}, "w").write(str(child.pid))
            time.sleep({GRANDCHILD_SECONDS})
        """), encoding="utf-8")
        cwd = self.folder / "work3"
        cwd.mkdir()
        outcome = []
        worker = threading.Thread(target=lambda: outcome.append(job_runner.run_job_process(
            [sys.executable, str(script)], cwd, dict(os.environ), {}, timeout=60)), daemon=True)
        worker.start()
        deadline = time.monotonic() + 10
        while not self.pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.2)
        self.grandchild_pid = int(self.pid_file.read_text())
        started = time.monotonic()
        self.assertEqual(job_runner.stop_running_jobs(), 1)
        worker.join(10)
        self.assertFalse(worker.is_alive(), "the job thread kept the host alive after shutdown")
        self.assertLess(time.monotonic() - started, 10)
        status, result = outcome[0]
        self.assertEqual(status, "UNKNOWN")
        self.assertIn("shut down", result["message"])
        deadline = time.monotonic() + 5
        while _alive(self.grandchild_pid) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(_alive(self.grandchild_pid))
        self.assertEqual(job_runner._LIVE, set())
        self.assertEqual(job_runner._STOPPED_FOR_SHUTDOWN, set())

    def test_normal_job_still_reports_output(self):
        script = self.folder / "ok.py"
        script.write_text('import json; print(json.dumps({"status": "completed", "output": {"a": 1}}))', encoding="utf-8")
        cwd = self.folder / "work2"
        cwd.mkdir()
        status, result = job_runner.run_job_process([sys.executable, str(script)], cwd, dict(os.environ), {}, timeout=20)
        self.assertEqual(status, "SUCCEEDED", result)
        self.assertEqual(result["outputPreview"], '{"a": 1}')


if __name__ == "__main__":
    unittest.main()
