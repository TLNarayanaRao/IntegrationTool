"""Round 32, Linux Data Plane agent: supervision while the Control Plane is down, one refused report, rotated logs."""
import errno
import http.client
import os
import runpy
import signal
import ssl
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

LINUX = Path(__file__).resolve().parents[1] / "linux"


class LinuxAgent(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        ini = self.root / "agent.ini"
        ini.write_text("[control-plane]\n[data-plane]\nid=qa\nagent_key=mina-agent_x\n", encoding="utf-8")
        with patch.dict(os.environ, {"MINA_CONFIG_FILE": str(ini), "MINA_INSTALL_ROOT": str(self.root), "MINA_AGENT_ROOT": str(self.root / "state")}):
            self.ns = runpy.run_path(str(LINUX / "remote-data-plane-agent.py"))["reconcile"].__globals__
        self.clock = 1000.0
        self.ns["_monotonic"] = lambda: self.clock
        self.wanted = {"id": "dep-1", "state": "RUNNING", "runtimeGeneration": "g1"}

    def worker(self, exited):
        process = Mock(pid=11)
        process.poll.return_value = 1 if exited else None
        self.ns["workers"]["dep-1"] = {"processes": [process], "generation": "g1", "startedAt": self.clock}

    def test_a_crashed_worker_starts_again_while_the_control_plane_is_down(self):
        started = self.ns["start"] = Mock()
        self.ns["stop_recorded_orphans"] = Mock()
        self.ns["accept_listing"]([self.wanted])
        self.worker(exited=False)
        self.ns["supervise_offline"]()
        self.assertEqual(self.ns["restart_at"], {})
        self.worker(exited=True)
        self.ns["supervise_offline"]()
        started.assert_not_called()  # back-off
        self.clock += 3
        self.ns["supervise_offline"]()
        started.assert_called_once_with(self.wanted)

    def test_a_restart_that_met_a_full_disk_is_tried_again_offline(self):
        def full(deployment):
            self.ns["workers"].pop("dep-1", None)
            raise OSError(errno.ENOSPC, "No space left on device")
        started = self.ns["start"] = Mock(side_effect=full)
        self.ns["last_listing"][:] = [self.wanted]
        self.worker(exited=True)
        self.ns["supervise_offline"]()
        self.clock += 3
        self.ns["supervise_offline"]()
        self.ns["supervise_offline"]()
        self.assertEqual(started.call_count, 2)
        started.side_effect = lambda deployment: self.worker(exited=False)
        self.ns["supervise_offline"]()
        self.ns["supervise_offline"]()
        self.assertEqual(started.call_count, 3)

    def test_a_download_that_was_cut_off_is_a_passing_problem(self):
        self.assertTrue(self.ns["is_transient"](http.client.IncompleteRead(b"x", 9)))
        self.assertTrue(self.ns["is_transient"](ssl.SSLError("record layer failure")))
        self.assertFalse(self.ns["is_transient"](ValueError("damaged package")))

    def test_an_application_that_crashes_again_and_again_offline_is_reported_later(self):
        self.ns["start"], self.ns["stop"] = (lambda deployment: self.worker(exited=True)), Mock()
        self.ns["last_listing"][:] = [self.wanted]
        self.worker(exited=True)
        for _ in range(20):
            self.ns["supervise_offline"]()
            self.clock += 40
        self.assertIn("dep-1", self.ns["gave_up"])

    def test_workers_of_an_earlier_agent_run_until_the_first_valid_listing(self):
        orphans = self.ns["stop_recorded_orphans"] = Mock()
        with self.assertRaises(ValueError):
            self.ns["accept_listing"]({"error": "proxy"})
        orphans.assert_not_called()
        self.ns["accept_listing"]([])
        self.ns["accept_listing"]([])
        orphans.assert_called_once_with()

    def test_a_refused_report_does_not_stop_the_applications_after_it(self):
        handled = []

        def report(deployment, error=None, pending=None):
            handled.append(deployment["id"])
            if deployment["id"] == "a":
                raise RuntimeError("413 too large")
        self.ns.update(report=report, ship_activity_metrics=Mock(), ship_api_usage=Mock())
        self.ns["reconcile"]([{"id": "a", "state": "DEPLOYED"}, {"id": "b", "state": "DEPLOYED"}])
        self.assertEqual(handled, ["a", "a", "b"])

    def test_the_reported_log_continues_in_the_rotated_file(self):
        log = self.ns["LOG_ROOT"] / "dep-1-1.log"
        log.with_name(log.name + ".1").write_text("".join(f"old {n}\n" for n in range(500)), encoding="utf-8")
        log.write_text("new 1\nnew 2\n", encoding="utf-8")
        self.worker(exited=False)
        sent = self.ns["json_call"] = Mock()
        self.ns["report"]({**self.wanted, "id": "dep-1"})
        lines = sent.call_args.args[2]["logs"][0]["lines"]
        self.assertEqual((len(lines), lines[-3:]), (200, ["old 499", "new 1", "new 2"]))

    def test_the_live_state_of_the_starter_tasks_is_sent(self):
        path = self.ns["new_status_file"]("dep-1-1")
        self.assertEqual(path, self.ns["STATUS_ROOT"] / "dep-1-1.json")
        self.worker(exited=False)
        sent = self.ns["json_call"] = Mock(return_value={"commands": []})
        self.ns["runtime_ops_sync"]()
        self.assertEqual(sent.call_count, 1)  # nothing written yet
        path.write_text('{"starters": {"main": {"inFlight": 1}}}', encoding="utf-8")
        self.ns["runtime_ops_sync"]()
        self.assertEqual(sent.call_args.args[1:], ("/api/data-planes/qa/agent/ops/deployments/dep-1/status",
                                                   {"instances": [{"starters": {"main": {"inFlight": 1}}}]}))
        self.assertFalse(self.ns["new_status_file"]("dep-1-1").exists())  # a new worker starts without the old state

    def test_a_stop_signal_while_workers_drain_waits_for_them(self):
        order = []

        def stop_workers(stops, force=False):
            if stops:
                order.append([stop.pid for stop in stops])
                if len(order) == 1:  # the signal arrives here
                    self.ns["stop_all"]()
                    self.ns["launch"]["exit"] = self.ns["launch"]["draining"] == 1
                    order.append("signal handled")
            return []
        self.worker(exited=False)
        self.ns["workers"]["dep-2"] = {"processes": [Mock(pid=22)], "generation": "g"}
        with patch.object(self.ns["worker_shutdown"], "stop_workers", stop_workers), self.assertRaises(SystemExit):
            self.ns["stop"]("dep-1")
        self.assertEqual(order, [[11], [22], "signal handled"])

    def test_the_agent_works_without_psutil(self):
        self.ns["psutil"] = None
        self.worker(exited=False)
        sent = self.ns["json_call"] = Mock()
        self.ns["report"](self.wanted)
        self.assertEqual(sent.call_args.args[2]["instances"][0]["state"], "RUNNING")


@unittest.skipIf(os.name == "nt", "needs Linux")
class StartControlPlane(unittest.TestCase):
    def start(self, program):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        home = root / "control-plane"
        home.mkdir()
        executable = home / "mina-control-plane"
        executable.write_text(program, encoding="utf-8")
        executable.chmod(0o755)
        ini = root / "cp.ini"
        ini.write_text(f"[setup]\ninstall_root={root}\n[control-plane]\napi_key=k\nsecret_key=s\n", encoding="utf-8")
        result = subprocess.run(["bash", str(LINUX / "start-control-plane.sh"), "start"], env={**os.environ, "MINA_ADMIN_INI": str(ini), "MINA_INSTALL_ROOT": str(root)},
                                capture_output=True, text=True, timeout=30)
        return result, root / "run" / "control-plane.pid"

    def test_a_program_that_ends_at_once_is_an_error_with_its_log(self):
        result, pid = self.start("#!/bin/sh\necho 'port 19080 is in use'\nexit 1\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("port 19080 is in use", result.stderr)
        self.assertFalse(pid.exists())

    def test_a_program_that_runs_is_started(self):
        result, pid = self.start("#!/bin/sh\nsleep 20\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        os.kill(int(pid.read_text()), signal.SIGTERM)


if __name__ == "__main__":
    unittest.main()
