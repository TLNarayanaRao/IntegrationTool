"""Control Plane audit (19 December 2026): Python Data Plane agent lifecycle."""
import asyncio
import errno
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import psutil

from administrator.agent import main as agent_module
from administrator.agent.main import DeploymentFailure, PythonAgent, Settings

ITEM = {"id": "0123456789abcdef", "state": "RUNNING", "environment": "dev", "applicationId": "orders",
        "packageId": "orders:1", "desiredInstances": 1, "runtimeGeneration": "g1",
        "pythonSource": {"entrypoint": "application/main.py"}}


def sleeping_package(_body, work, _digest):
    (work / "application").mkdir(parents=True, exist_ok=True)
    (work / "application" / "__init__.py").write_text("", encoding="utf-8")
    (work / "application" / "main.py").write_text("import time\ntime.sleep(120)\n", encoding="utf-8")
    return {"applicationId": "orders"}


class AgentLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.state = Path(self.temporary.name)
        self.agents = []

    def tearDown(self):
        for agent in self.agents:
            asyncio.run(agent.close())
        self.temporary.cleanup()

    def agent(self):
        value = PythonAgent(Settings("http://control-plane.test", "mina-agent_x", "plane", state_dir=self.state))
        value._package = AsyncMock(return_value=(b"zip", "0" * 64))
        value._report = AsyncMock()
        self.agents.append(value)
        return value

    def test_crashing_worker_is_restarted_with_backoff_then_reported_failed(self):
        agent = self.agent()
        clock = [1000.0]
        agent._clock = lambda: clock[0]
        workers = []

        def launch(*args, **kwargs):
            process = Mock(pid=4_000_000 + len(workers), returncode=None)
            process.poll.return_value = None
            workers.append(process)
            return process

        extract = lambda _body, work, _digest: (work.mkdir(parents=True, exist_ok=True), {"applicationId": "orders"})[1]
        with patch.object(agent_module, "extract_python_package", side_effect=extract), \
                patch.object(agent_module.subprocess, "Popen", side_effect=launch), \
                patch.object(agent_module.asyncio, "sleep", AsyncMock()):
            asyncio.run(agent._reconcile_local(dict(ITEM)))
            self.assertEqual(len(workers), 1)
            restarts = 0
            with self.assertRaises(DeploymentFailure) as failure:
                for _ in range(40):
                    workers[-1].poll.return_value = 1  # crashed after startup
                    workers[-1].returncode = 1
                    before = len(workers)
                    asyncio.run(agent._reconcile_local(dict(ITEM)))
                    if len(workers) == before:
                        # Backing off: no restart, degraded report instead of a hot loop.
                        report = agent._report.await_args.kwargs
                        self.assertEqual(report["health"], "DEGRADED")
                        clock[0] += 400
                    else:
                        restarts += 1
            self.assertEqual(restarts, agent_module.MAX_CRASH_RESTARTS)
            self.assertIn("crashed", str(failure.exception))

    def test_a_stable_worker_resets_the_crash_counter(self):
        agent = self.agent()
        clock = [0.0]
        agent._clock = lambda: clock[0]
        agent.crashes[ITEM["id"]] = agent_module.MAX_CRASH_RESTARTS
        agent.started_at[ITEM["id"]] = 0.0
        process = Mock(pid=4_100_000, returncode=1)
        process.poll.return_value = 1
        agent.processes[ITEM["id"]] = [process]
        agent.local_revisions[ITEM["id"]] = agent._local_revision(dict(ITEM))
        clock[0] = agent_module.STABLE_WORKER_SECONDS + 1
        asyncio.run(agent._reconcile_local(dict(ITEM)))  # backoff, not failure
        self.assertEqual(agent.crashes[ITEM["id"]], 1)

    def test_agent_restart_stops_workers_orphaned_by_the_previous_agent(self):
        first = self.agent()
        with patch.object(agent_module, "extract_python_package", side_effect=sleeping_package):
            asyncio.run(first._reconcile_local(dict(ITEM)))
            orphan = first.processes[ITEM["id"]][0]
            self.assertIsNone(orphan.poll())
            first.processes.clear()  # the previous agent process died without stopping workers
            second = self.agent()
            asyncio.run(second._reconcile_local(dict(ITEM)))
        orphan.wait(timeout=10)
        self.assertIsNotNone(orphan.poll())
        self.assertIsNone(second.processes[ITEM["id"]][0].poll())

    def test_unlisted_deployments_with_orphaned_workers_are_stopped(self):
        first = self.agent()
        with patch.object(agent_module, "extract_python_package", side_effect=sleeping_package):
            asyncio.run(first._reconcile_local(dict(ITEM)))
        orphan = first.processes[ITEM["id"]][0]
        first.processes.clear()
        second = self.agent()
        second._stop_orphans(keep=set())
        orphan.wait(timeout=10)
        self.assertFalse((self.state / ITEM["id"] / "workers.json").exists())

    def test_oversized_worker_logs_are_rotated_on_start(self):
        agent = self.agent()
        directory = self.state / ITEM["id"]
        directory.mkdir()
        (directory / "instance-1.log").write_bytes(b"x" * 2048)
        with patch.object(agent_module, "MAX_LOG_BYTES", 1024), \
                patch.object(agent_module, "extract_python_package", side_effect=sleeping_package):
            asyncio.run(agent._reconcile_local(dict(ITEM)))
        self.assertEqual((directory / "instance-1.log.1").stat().st_size, 2048)
        self.assertLess((directory / "instance-1.log").stat().st_size, 1024)

    def test_full_disk_is_reported_as_transient_not_failed(self):
        agent = self.agent()
        full = OSError(errno.ENOSPC, "No space left on device")
        with patch.object(agent_module, "extract_python_package", side_effect=full):
            with self.assertRaises(RuntimeError) as raised:
                asyncio.run(agent._reconcile_local(dict(ITEM)))
        self.assertNotIsInstance(raised.exception, DeploymentFailure)
        self.assertIn("disk", str(raised.exception).lower())

    def test_shutdown_stops_workers_together_within_one_deadline(self):
        agent = self.agent()
        processes = []
        for index in range(3):
            process = Mock(pid=4_200_000 + index)
            process.poll.return_value = None
            process.wait.side_effect = subprocess.TimeoutExpired("x", 1)
            processes.append(process)
        agent.processes = {f"d{index}": [process] for index, process in enumerate(processes)}
        # Final review (19 December 2026): the wait is the workers' grace period
        # (capped by SHUTDOWN_GRACE_SECONDS) plus worker_shutdown's margin and kill wait.
        from administrator.app import worker_shutdown
        with patch.object(agent_module, "SHUTDOWN_GRACE_SECONDS", 0.05), \
                patch.object(worker_shutdown, "STOP_MARGIN_SECONDS", 0.05), \
                patch.object(worker_shutdown, "FORCE_WAIT_SECONDS", 0.2):
            started = time.monotonic()
            agent._stop_all()
        self.assertLess(time.monotonic() - started, 2)
        for process in processes:
            process.terminate.assert_called_once()
            process.kill.assert_called()

    def test_run_backs_off_while_the_control_plane_is_unreachable(self):
        agent = self.agent()
        agent.once = AsyncMock(side_effect=[OSError("down"), OSError("down"), OSError("down"), asyncio.CancelledError()])
        delays = []

        async def sleep(value):
            delays.append(value)

        with patch.object(agent_module.asyncio, "sleep", side_effect=sleep):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(agent.run())
        self.assertEqual(delays, sorted(delays))
        self.assertGreater(delays[-1], delays[0])
        self.assertLessEqual(delays[-1], agent_module.MAX_RECONNECT_SECONDS)


if __name__ == "__main__":
    unittest.main()
