"""Control Plane audit (19 December 2026): Data Plane agent protocol.

The Data Plane must keep running flows when the Control Plane is down or sends
an unusable answer, and must converge again once it is back."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx

from administrator.agent import main as agent_module
from administrator.agent.main import PythonAgent, Settings

ITEM = {"id": "0123456789abcdef", "state": "RUNNING", "environment": "dev", "applicationId": "orders",
        "packageId": "orders:1", "packageRevision": "rev-1", "desiredInstances": 1, "runtimeGeneration": "g1",
        "pythonSource": {"entrypoint": "application/main.py"}}


def installed_package(_body, work, _digest):
    (work / "application").mkdir(parents=True, exist_ok=True)
    (work / "application" / "main.py").write_text("", encoding="utf-8")
    (work / "manifest.json").write_text(json.dumps({"applicationId": "orders"}), encoding="utf-8")
    return {"applicationId": "orders"}


def alive_worker(pid=4_300_000):
    process = Mock(pid=pid, returncode=None)
    process.poll.return_value = None
    return process


class Listing:
    def __init__(self, value):
        self.value = value

    def json(self):
        if isinstance(self.value, Exception):
            raise self.value
        return self.value


class AgentProtocolTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.state = Path(self.temporary.name)
        self.agents = []

    def tearDown(self):
        for agent in self.agents:
            agent.processes.clear()
            asyncio.run(agent.client.aclose())
        self.temporary.cleanup()

    def agent(self, mode="local"):
        value = PythonAgent(Settings("http://control-plane.test", "mina-agent_x", "plane", mode=mode, state_dir=self.state))
        value._package = AsyncMock(return_value=(b"zip", "0" * 64))
        value._report = AsyncMock()
        value._heartbeat = AsyncMock()
        self.agents.append(value)
        return value

    def test_unusable_desired_state_never_stops_running_workers(self):
        for answer in ({}, {"items": []}, None, "<html>", [{"state": "RUNNING"}], ["x"],
                       json.JSONDecodeError("truncated", "[{", 2)):
            agent = self.agent()
            worker = alive_worker()
            agent.processes[ITEM["id"]] = [worker]
            agent._request = AsyncMock(return_value=Listing(answer))
            with self.assertRaises(Exception, msg=repr(answer)):
                asyncio.run(agent.once())
            worker.terminate.assert_not_called()
            worker.kill.assert_not_called()
            self.assertIn(ITEM["id"], agent.processes, repr(answer))

    def test_unusable_desired_state_never_deletes_kubernetes_workloads(self):
        agent = self.agent(mode="kubernetes")
        agent._cleanup_kubernetes = AsyncMock()
        agent._request = AsyncMock(return_value=Listing({}))
        with self.assertRaises(Exception):
            asyncio.run(agent.once())
        agent._cleanup_kubernetes.assert_not_awaited()

    def test_failed_package_download_keeps_the_previous_workers_running(self):
        agent = self.agent()
        worker = alive_worker()
        agent.processes[ITEM["id"]] = [worker]
        agent.local_revisions[ITEM["id"]] = "older-configuration"
        agent._package = AsyncMock(side_effect=httpx.ConnectError("control plane down"))
        with self.assertRaises(httpx.ConnectError):
            asyncio.run(agent._reconcile_local(dict(ITEM)))
        worker.terminate.assert_not_called()
        self.assertEqual(agent.processes[ITEM["id"]], [worker])

    def start_then_crash(self, agent, launched):
        def launch(*args, **kwargs):
            process = alive_worker(4_400_000 + len(launched))
            launched.append(process)
            return process
        return launch

    def test_crash_restart_reuses_the_installed_package_without_the_control_plane(self):
        agent = self.agent()
        clock = [1000.0]
        agent._clock = lambda: clock[0]
        launched = []
        with patch.object(agent_module, "extract_python_package", side_effect=installed_package) as extract, \
                patch.object(agent_module.subprocess, "Popen", side_effect=self.start_then_crash(agent, launched)), \
                patch.object(agent_module.asyncio, "sleep", AsyncMock()), \
                patch.object(agent_module.PythonAgent, "_record_workers", Mock()):
            asyncio.run(agent._reconcile_local(dict(ITEM)))
            self.assertEqual((len(launched), agent._package.await_count), (1, 1))
            launched[-1].poll.return_value = 1
            launched[-1].returncode = 1
            agent._package = AsyncMock(side_effect=httpx.ConnectError("control plane down"))
            asyncio.run(agent._reconcile_local(dict(ITEM)))  # backoff
            clock[0] += 400
            asyncio.run(agent._reconcile_local(dict(ITEM)))  # restart
            self.assertEqual(len(launched), 2)
            agent._package.assert_not_awaited()
            self.assertEqual(extract.call_count, 1)
            # A new package revision is downloaded again.
            agent._package = AsyncMock(return_value=(b"zip", "0" * 64))
            asyncio.run(agent._reconcile_local({**ITEM, "packageRevision": "rev-2"}))
            agent._package.assert_awaited_once()
            self.assertEqual(extract.call_count, 2)

    def test_crashed_workers_are_supervised_while_the_control_plane_is_down(self):
        agent = self.agent()
        clock = [1000.0]
        agent._clock = lambda: clock[0]
        launched = []
        agent._request = AsyncMock(return_value=Listing([dict(ITEM)]))
        with patch.object(agent_module, "extract_python_package", side_effect=installed_package), \
                patch.object(agent_module.subprocess, "Popen", side_effect=self.start_then_crash(agent, launched)), \
                patch.object(agent_module.asyncio, "sleep", AsyncMock()), \
                patch.object(agent_module.PythonAgent, "_record_workers", Mock()):
            asyncio.run(agent.once())
            self.assertEqual(len(launched), 1)
            launched[-1].poll.return_value = 1
            launched[-1].returncode = 1
            agent._heartbeat = AsyncMock(side_effect=httpx.ConnectError("control plane down"))
            agent._report = AsyncMock(side_effect=httpx.ConnectError("control plane down"))
            agent._package = AsyncMock(side_effect=httpx.ConnectError("control plane down"))
            asyncio.run(agent._supervise_offline())  # schedules the backoff
            clock[0] += 400
            asyncio.run(agent._supervise_offline())
        self.assertEqual(len(launched), 2, "the crashed worker was not restarted while offline")
        self.assertFalse(agent._offline)
        # Offline supervision does not wait on report timeouts.
        reporter = PythonAgent(Settings("http://control-plane.test", "mina-agent_x", "plane", state_dir=self.state))
        self.agents.append(reporter)
        reporter._request = AsyncMock()
        reporter._offline = True
        asyncio.run(reporter._report(dict(ITEM), state="RUNNING", message="m", health="HEALTHY"))
        reporter._request.assert_not_awaited()

    def test_run_supervises_local_workers_when_a_cycle_fails(self):
        agent = self.agent()
        agent.once = AsyncMock(side_effect=[OSError("down"), asyncio.CancelledError()])
        agent._supervise_offline = AsyncMock()
        with patch.object(agent_module.asyncio, "sleep", AsyncMock()):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(agent.run())
        agent._supervise_offline.assert_awaited_once()

    def test_settings_refuse_plain_http_except_loopback(self):
        base = {"MINA_AGENT_KEY": "mina-agent_x", "MINA_DATA_PLANE_ID": "plane",
                "MINA_AGENT_STATE_DIR": str(self.state)}
        with patch.dict("os.environ", {**base, "MINA_CONTROL_PLANE_URL": "http://cp.example:19080"}, clear=False):
            with self.assertRaisesRegex(ValueError, "HTTPS"):
                Settings.from_environment()
        for url in ("https://cp.example", "http://127.0.0.1:19080", "http://localhost:19080"):
            with patch.dict("os.environ", {**base, "MINA_CONTROL_PLANE_URL": url}, clear=False):
                self.assertEqual(Settings.from_environment().control_plane_url, url)
        with patch.dict("os.environ", {**base, "MINA_CONTROL_PLANE_URL": "http://cp.example",
                                       "MINA_AGENT_ALLOW_INSECURE_HTTP": "1"}, clear=False):
            self.assertEqual(Settings.from_environment().control_plane_url, "http://cp.example")


if __name__ == "__main__":
    unittest.main()
