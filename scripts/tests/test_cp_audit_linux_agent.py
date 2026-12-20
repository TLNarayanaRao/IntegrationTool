"""Control Plane audit (19 December 2026): Linux remote Data Plane agent protocol."""
import hashlib
import io
import os
import runpy
import subprocess
import tempfile
import time
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

AGENT = Path(__file__).resolve().parents[1] / "linux" / "remote-data-plane-agent.py"


def worker(pid=1, stuck=False):
    process = Mock(pid=pid)
    process.poll.return_value = None
    if stuck:
        process.wait.side_effect = subprocess.TimeoutExpired("worker", 1)
    return process


def package(name="application/main.py"):
    body = io.BytesIO()
    with zipfile.ZipFile(body, "w") as archive:
        archive.writestr(name, "")
    return body.getvalue()


class LinuxAgentProtocolTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        ini = root / "agent.ini"
        ini.write_text("[control-plane]\n[data-plane]\nid=qa\nagent_key=mina-agent_x\n", encoding="utf-8")
        values = {"MINA_CONFIG_FILE": str(ini), "MINA_INSTALL_ROOT": str(root), "MINA_AGENT_ROOT": str(root / "state")}
        with patch.dict(os.environ, values):
            agent = runpy.run_path(str(AGENT))
        self.ns = agent["reconcile"].__globals__
        self.reports = Mock()
        self.ns["json_call"] = self.reports
        self.signals = Mock()
        self.ns["signal_worker"] = self.signals

    def running(self, deployment_id="qa-1", generation="g1", processes=None):
        processes = processes or [worker()]
        self.ns["workers"][deployment_id] = {"processes": processes, "package": None, "generation": generation,
                                             "packageRevision": None}
        return processes

    def test_unusable_listing_never_stops_running_workers(self):
        for answer in ({}, None, "page", [{"state": "RUNNING"}], ["x"]):
            processes = self.running()
            with self.assertRaises(ValueError, msg=repr(answer)):
                self.ns["reconcile"](answer)
            self.assertIn("qa-1", self.ns["workers"], repr(answer))
            self.signals.assert_not_called()

    def test_failed_download_keeps_old_workers_and_is_not_reported_as_failed(self):
        processes = self.running()
        self.ns["call_response"] = Mock(side_effect=urllib.error.URLError("connection refused"))
        self.ns["reconcile"]([{"id": "qa-1", "state": "RUNNING", "runtimeGeneration": "g2", "packageRevision": "r2"}])
        self.signals.assert_not_called()
        self.assertIs(self.ns["workers"]["qa-1"]["processes"], processes)
        payload = self.reports.call_args.args[2]
        self.assertNotIn("state", payload)
        self.assertEqual(payload["health"]["status"], "DEGRADED")
        # An application problem (bad package) is still FAILED.
        self.assertFalse(self.ns["is_transient"](RuntimeError("Deployment package digest mismatch")))
        self.assertFalse(self.ns["is_transient"](urllib.error.HTTPError("u", 404, "gone", {}, None)))
        self.assertTrue(self.ns["is_transient"](urllib.error.HTTPError("u", 503, "busy", {}, None)))

    def test_interrupted_extraction_is_never_started(self):
        blob = package()
        fetch = Mock(return_value=(blob, {"x-mina-package-sha256": hashlib.sha256(blob).hexdigest()}))
        self.ns["call_response"] = fetch
        deployment = {"id": "qa-1", "state": "RUNNING", "environment": "qa", "runtimeGeneration": "g"}
        original = self.ns["safe_zip_extract"]

        def interrupted(_blob, destination):
            (destination / "application").mkdir(parents=True)
            (destination / "application" / "main.py").write_text("", encoding="utf-8")
            raise OSError(28, "No space left on device")

        launched = Mock(return_value=worker(7))
        with patch.object(subprocess, "Popen", launched):
            self.ns["safe_zip_extract"] = interrupted
            self.ns["reconcile"]([deployment])
            launched.assert_not_called()
            self.ns["safe_zip_extract"] = original
            self.ns["reconcile"]([deployment])
        self.assertEqual(fetch.call_count, 2, "the partially extracted package was started")
        launched.assert_called_once()
        self.assertTrue((self.ns["APP_ROOT"] / "qa-1" / "application" / "main.py").is_file())

    def test_shutdown_signals_all_workers_together_and_survives_stuck_ones(self):
        stuck, healthy = worker(1, stuck=True), worker(2)
        self.running("qa-1", processes=[stuck])
        self.running("qa-2", processes=[healthy])
        # Final review (19 December 2026): workers drain for their grace period
        # (MINA_SHUTDOWN_GRACE_SECONDS) plus a margin; shortened here.
        self.ns["workers"]["qa-1"]["grace"] = self.ns["workers"]["qa-2"]["grace"] = 0.05
        healthy.poll.side_effect = lambda: 0 if (healthy, False) in [call.args for call in self.signals.call_args_list] else None
        shutdown = self.ns["worker_shutdown"]
        started = time.monotonic()
        with patch.object(shutdown, "STOP_MARGIN_SECONDS", 0.05), patch.object(shutdown, "FORCE_WAIT_SECONDS", 0.2):
            self.ns["stop_all"]()  # must not raise for the worker that ignores SIGKILL
        self.assertLess(time.monotonic() - started, 2)
        signalled = [call.args for call in self.signals.call_args_list]
        self.assertIn((stuck, False), signalled)
        self.assertIn((healthy, False), signalled)
        self.assertIn((stuck, True), signalled)
        self.assertNotIn((healthy, True), signalled, "a worker that drained in time was killed")
        self.assertEqual(self.ns["workers"], {})


if __name__ == "__main__":
    unittest.main()
