"""Linux Data Plane agent: workers of a killed agent are stopped by the next one (round 16).

Workers run in their own sessions (start_new_session), so they outlive an agent
that is killed (SIGKILL, OOM) or crashes. The restarted agent did not know them
and started a second set beside them: duplicate consumers, a busy HTTP port, a
second SAP Program ID registration. The agent now records worker pids with the
process start time and stops recorded orphans when it starts.
"""
import json
import os
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

AGENT = Path(__file__).resolve().parents[1] / "linux" / "remote-data-plane-agent.py"


class LinuxAgentOrphanedWorkers(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        ini = root / "agent.ini"
        ini.write_text("[control-plane]\n[data-plane]\nid=qa\nagent_key=mina-agent_x\n", encoding="utf-8")
        self.values = {"MINA_CONFIG_FILE": str(ini), "MINA_INSTALL_ROOT": str(root), "MINA_AGENT_ROOT": str(root / "state")}
        self.alive = {}  # pid -> start time of the fake running processes
        self.signalled = []

    def agent(self):
        """A fresh agent process (module namespace) over the same state directory."""
        with patch.dict(os.environ, self.values):
            ns = runpy.run_path(str(AGENT))["reconcile"].__globals__
        ns["_process_start"] = lambda pid: self.alive.get(pid)

        def signal_worker(worker, force=False):
            self.signalled.append((worker.pid, force))
            self.alive.pop(worker.pid, None)  # the worker exits on SIGTERM
            return True
        ns["signal_worker"] = signal_worker
        ns["json_call"] = Mock()
        return ns

    def start_worker(self, ns, deployment_id, pid, start):
        self.alive[pid] = start
        ns["package_update"] = Mock(return_value=None)
        process = Mock(pid=pid)
        process.poll.side_effect = lambda: None if pid in self.alive else 0
        with patch("subprocess.Popen", Mock(return_value=process)):
            ns["start"]({"id": deployment_id, "desiredInstances": 1, "environment": "qa"})

    def recorded(self, ns):
        return json.loads(ns["WORKERS_FILE"].read_text(encoding="utf-8"))

    def test_a_restarted_agent_stops_the_workers_of_the_killed_one(self):
        first = self.agent()
        self.start_worker(first, "qa-dep-1", 4321, 777)
        self.assertEqual(self.recorded(first), {"qa-dep-1": [{"pid": 4321, "start": 777, "grace": 30.0}]})
        # The first agent is killed: nothing stops its worker. The next agent:
        second = self.agent()
        self.assertEqual(second["workers"], {})
        self.assertEqual(second["stop_recorded_orphans"](), 1)
        self.assertEqual(self.signalled, [(4321, False)])
        self.assertNotIn(4321, self.alive)
        self.assertEqual(self.recorded(second), {})

    def test_a_reused_pid_is_never_signalled(self):
        first = self.agent()
        self.start_worker(first, "qa-dep-1", 4321, 777)
        self.alive[4321] = 999  # the worker exited and the pid now belongs to another process
        second = self.agent()
        self.assertEqual(second["stop_recorded_orphans"](), 0)
        self.assertEqual(self.signalled, [])

    def test_stopping_a_deployment_removes_it_from_the_record(self):
        ns = self.agent()
        self.start_worker(ns, "qa-dep-1", 4321, 777)
        self.start_worker(ns, "qa-dep-2", 4322, 778)
        self.assertEqual(set(self.recorded(ns)), {"qa-dep-1", "qa-dep-2"})
        ns["stop"]("qa-dep-1")
        self.assertEqual(set(self.recorded(ns)), {"qa-dep-2"})
        self.assertIn((4321, False), self.signalled)

    def test_proc_start_time_is_read_from_proc_stat(self):
        with patch.dict(os.environ, self.values):
            read_start = runpy.run_path(str(AGENT))["_process_start"]
        # Field 22 (starttime); the command name may itself contain ") ".
        stat = "4321 (python3 (x) y) S 1 4321 4321 0 -1 4194560 1 0 0 0 0 0 0 0 20 0 1 0 123456 1000 1"
        with patch("pathlib.Path.read_text", return_value=stat):
            self.assertEqual(read_start(4321), 123456)
        self.assertIsNone(read_start("not-a-pid"))


if __name__ == "__main__":
    unittest.main()
