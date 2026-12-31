"""Final Control Plane review (19 December 2026): standalone Linux Data Plane agent.

Symptom: a crashed worker was never restarted. ``reconcile`` started workers
only when none were tracked or the generation/package changed, so a worker
that exited stayed dead (reported FAILED) until an operator restarted it.
The Python agent restarts with backoff and a cap; the Linux agent now does
the same."""
import os
import runpy
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

AGENT = Path(__file__).resolve().parents[1] / "linux" / "remote-data-plane-agent.py"


def process(pid, code=None):
    value = Mock(pid=pid)
    value.poll.return_value = code
    return value


class LinuxAgentCrashRestartTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        ini = root / "agent.ini"
        ini.write_text("[control-plane]\n[data-plane]\nid=qa\nagent_key=mina-agent_x\n", encoding="utf-8")
        values = {"MINA_CONFIG_FILE": str(ini), "MINA_INSTALL_ROOT": str(root), "MINA_AGENT_ROOT": str(root / "state")}
        with patch.dict(os.environ, values):
            self.ns = runpy.run_path(str(AGENT))["reconcile"].__globals__
        self.calls = Mock(return_value={})
        self.ns["json_call"] = self.calls
        self.ns["signal_worker"] = Mock()
        self.clock = [1000.0]
        self.ns["_monotonic"] = lambda: self.clock[0]
        self.started = []

        def start(deployment):
            self.ns["workers"][deployment["id"]] = {"processes": [process(100 + len(self.started))], "package": None,
                                                    "generation": deployment.get("runtimeGeneration"),
                                                    "packageRevision": deployment.get("packageRevision"), "startedAt": self.clock[0]}
            self.started.append(deployment["id"])
        self.ns["start"] = start
        self.deployment = {"id": "qa-1", "state": "RUNNING", "runtimeGeneration": "g1", "packageRevision": "r1"}

    def crash(self):
        self.ns["workers"]["qa-1"]["processes"][0].poll.return_value = 1

    def last_report(self):
        return [call.args[2] for call in self.calls.call_args_list if call.args[1].endswith("/report")][-1]

    def test_a_crashed_worker_is_restarted_with_backoff(self):
        self.ns["reconcile"]([self.deployment])
        self.assertEqual(len(self.started), 1)
        self.crash()
        self.ns["reconcile"]([self.deployment])
        self.assertEqual(len(self.started), 1, "the first restart waits for the backoff")
        report = self.last_report()
        self.assertEqual((report["state"], report["health"]["status"]), ("RUNNING", "DEGRADED"))
        self.assertIn("restart 1 of", report["message"])
        self.clock[0] += 2.5
        self.ns["reconcile"]([self.deployment])
        self.assertEqual(len(self.started), 2, "restarted after the backoff")
        self.assertEqual(self.last_report()["state"], "RUNNING")

    def test_restarts_stop_after_the_cap_and_the_deployment_is_failed(self):
        self.ns["reconcile"]([self.deployment])
        limit = self.ns["MAX_CRASH_RESTARTS"]
        for _ in range(limit):
            self.crash()
            self.ns["reconcile"]([self.deployment])  # schedules the restart
            self.clock[0] += self.ns["MAX_RESTART_DELAY_SECONDS"] + 1
            self.ns["reconcile"]([self.deployment])  # restarts
        self.assertEqual(len(self.started), limit + 1)
        self.crash()
        self.ns["reconcile"]([self.deployment])
        report = self.last_report()
        self.assertEqual(report["state"], "FAILED")
        self.assertIn("automatic restarts stopped", report["message"])
        self.assertNotIn("qa-1", self.ns["workers"])
        # The same generation is not started again by the next poll (no hidden crash loop) ...
        self.clock[0] += 1000
        self.ns["reconcile"]([self.deployment])
        self.assertEqual(len(self.started), limit + 1)
        self.assertEqual(self.last_report()["state"], "FAILED")
        # ... but an operator start (new generation) gets a new crash budget.
        self.ns["reconcile"]([{**self.deployment, "runtimeGeneration": "g2"}])
        self.assertEqual(len(self.started), limit + 2)

    def test_a_worker_that_ran_stably_gets_a_fresh_budget(self):
        self.ns["reconcile"]([self.deployment])
        self.crash()
        self.ns["reconcile"]([self.deployment])
        self.clock[0] += 3
        self.ns["reconcile"]([self.deployment])
        self.assertEqual(self.ns["crashes"]["qa-1"], 1)
        self.clock[0] += self.ns["STABLE_WORKER_SECONDS"] + 1
        self.crash()
        self.ns["reconcile"]([self.deployment])
        self.assertEqual(self.ns["crashes"]["qa-1"], 1)

    def wait(self, during=None):
        """Seconds until the next cycle; ``during`` maps a second to something that happens then."""
        begun = self.clock[0]

        def sleep(seconds):
            self.clock[0] += seconds
            for second, action in (during or {}).items():
                if self.clock[0] - begun == second:
                    action()
        self.ns["wait_for_next_cycle"](sleep)
        return self.clock[0] - begun

    def test_the_next_cycle_starts_early_for_an_exit_and_for_its_restart(self):
        self.assertEqual(self.wait(), self.ns["INTERVAL"])
        self.ns["reconcile"]([self.deployment])
        self.assertEqual(self.wait({4: self.crash}), 4)
        self.ns["reconcile"]([self.deployment])  # schedules the restart in 2 s
        self.assertEqual(self.wait(), 2)
        # A cycle that could not act (Control Plane away) does not turn into a busy loop.
        self.assertEqual(self.wait(), self.ns["INTERVAL"])

    def test_the_next_cycle_starts_early_when_an_application_has_started(self):
        self.ns["reconcile"]([self.deployment])
        self.ns["LOG_ROOT"].mkdir(parents=True, exist_ok=True)
        marker = self.ns["LOG_ROOT"] / "qa-1-1.heartbeat"
        marker.write_text("starting")
        self.assertEqual(self.wait({3: lambda: marker.write_text("ready")}), 3)
        self.assertEqual(self.wait(), self.ns["INTERVAL"])


class LinuxAgentRuntimeOpsTests(unittest.TestCase):
    """Replay, run now and intake controls; the details are in administrator/tests/test_r33_linux_agent_ops.py."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        ini = root / "agent.ini"
        ini.write_text("[control-plane]\n[data-plane]\nid=qa\nagent_key=mina-agent_x\n", encoding="utf-8")
        values = {"MINA_CONFIG_FILE": str(ini), "MINA_INSTALL_ROOT": str(root), "MINA_AGENT_ROOT": str(root / "state")}
        with patch.dict(os.environ, values):
            self.ns = runpy.run_path(str(AGENT))["reconcile"].__globals__

    def test_a_job_gets_the_environment_of_the_application(self):
        package = self.ns["APP_ROOT"] / "dep-1" / "application"
        deployment = {"id": "dep-1", "environment": "qa", "secrets": {"MINA_PROP_db.password": "x"}}
        with self.assertRaisesRegex(ValueError, "exported as a Python package"):
            self.ns["job_command"](deployment)
        package.mkdir(parents=True)
        (package / "main.py").write_text("", encoding="utf-8")
        with patch.dict(os.environ, {"MINA_AGENT_KEY": "secret"}):
            command, folder, variables = self.ns["job_command"](deployment)
        self.assertEqual((command[-2:], folder), (["--environment", "qa"], package.parent))
        self.assertEqual([variables[key] for key in ("MINA_DEPLOYMENT_ID", "MINA_ENVIRONMENT", "MINA_PROP_db.password", "MINA_INSTANCE_ID")],
                         ["dep-1", "qa", "x", "dep-1-job"])
        self.assertNotIn("MINA_AGENT_KEY", variables)

    def test_a_command_that_cannot_run_is_answered_at_once(self):
        calls = []

        def answer(method, path, body=None):
            calls.append((method, path, body))
            return {"commands": [{"id": "c1", "type": "run-job"}], "controls": {}} if method == "GET" else {}
        self.ns["json_call"] = answer
        self.ns["runtime_ops_sync"]()
        self.assertEqual(calls[0][:2], ("GET", "/api/data-planes/qa/agent/ops/sync?mode=local"))
        self.assertEqual(calls[1][:2], ("POST", "/api/data-planes/qa/agent/ops/commands/c1/result"))
        self.assertEqual(calls[1][2]["status"], "FAILED")
        self.assertIn("not assigned", calls[1][2]["message"])

    def test_an_older_control_plane_without_runtime_operations_is_left_alone(self):
        import urllib.error
        self.ns["json_call"] = Mock(side_effect=urllib.error.HTTPError("u", 404, "missing", {}, None))
        self.ns["runtime_ops_sync"]()
        self.ns["runtime_ops_sync"]()
        self.assertEqual(self.ns["json_call"].call_count, 1, "not asked again after a 404")


class LinuxAgentGracefulStopTests(unittest.TestCase):
    """Symptom: workers drain for MINA_SHUTDOWN_GRACE_SECONDS (default 30) on SIGTERM, but
    the agent sent SIGKILL after 8 s, and stopped deployments one after the other."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        ini = root / "agent.ini"
        ini.write_text("[control-plane]\n[data-plane]\nid=qa\nagent_key=mina-agent_x\n", encoding="utf-8")
        values = {"MINA_CONFIG_FILE": str(ini), "MINA_INSTALL_ROOT": str(root), "MINA_AGENT_ROOT": str(root / "state")}
        with patch.dict(os.environ, values):
            self.ns = runpy.run_path(str(AGENT))["reconcile"].__globals__
        self.ns["json_call"] = Mock(return_value={})
        self.signals = []
        self.ns["signal_worker"] = lambda worker, force=False: self.signals.append((worker.pid, force, time.monotonic()))
        shutdown = self.ns["worker_shutdown"]
        for name, value in (("STOP_MARGIN_SECONDS", 0.1), ("FORCE_WAIT_SECONDS", 0.3)):
            patcher = patch.object(shutdown, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def draining(self, pid, seconds):
        """A worker that exits ``seconds`` after its SIGTERM."""
        worker = Mock(pid=pid)
        worker.poll.side_effect = lambda: 0 if any(
            signalled == pid and not force and time.monotonic() - at >= seconds
            for signalled, force, at in self.signals) else None
        return worker

    def run_with(self, deployment_id, workers, grace):
        self.ns["workers"][deployment_id] = {"processes": workers, "package": None, "generation": "g",
                                             "packageRevision": None, "grace": grace}

    def test_the_worker_gets_its_grace_period_before_sigkill(self):
        self.run_with("qa-1", [self.draining(1, 0.6)], grace=5)
        self.ns["stop"]("qa-1")
        self.assertEqual([(pid, force) for pid, force, _ in self.signals], [(1, False)], "killed before it drained")

    def test_a_hung_worker_is_killed_after_grace_and_margin(self):
        hung = Mock(pid=1)
        hung.poll.return_value = None
        self.run_with("qa-1", [hung], grace=0.3)
        started = time.monotonic()
        self.ns["stop"]("qa-1")
        kills = [at for pid, force, at in self.signals if force]
        self.assertEqual(len(kills), 1)
        self.assertGreaterEqual(kills[0] - started, 0.35)
        self.assertLess(time.monotonic() - started, 3)

    def test_stopped_deployments_drain_in_parallel(self):
        self.run_with("qa-1", [self.draining(1, 0.6)], grace=5)
        self.run_with("qa-2", [self.draining(2, 0.6)], grace=5)
        started = time.monotonic()
        self.ns["reconcile"]([{"id": "qa-1", "state": "STOPPED"}, {"id": "qa-2", "state": "STOPPED"}])
        self.assertLess(time.monotonic() - started, 1.1, "deployments were stopped one after the other")
        self.assertEqual(sorted((pid, force) for pid, force, _ in self.signals), [(1, False), (2, False)])

    def test_the_grace_period_comes_from_the_worker_environment(self):
        application = self.ns["APP_ROOT"] / "qa-1" / "application"
        application.mkdir(parents=True)
        (application / "project.json").write_text("{}", encoding="utf-8")
        deployment = {"id": "qa-1", "state": "RUNNING", "environment": "qa", "runtimeGeneration": "g",
                      "secrets": {"MINA_SHUTDOWN_GRACE_SECONDS": "45"}}
        with patch("subprocess.Popen", return_value=Mock(pid=7)):
            self.ns["_start_instances"](deployment)
        self.assertEqual(self.ns["workers"]["qa-1"]["grace"], 45)


if __name__ == "__main__":
    unittest.main()
