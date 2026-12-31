"""r30: data-plane agent upgrades, shutdown, secrets and instance lock; workers that need their child processes to finish.

* An upgrade stopped the running version before the new one was unpacked: on a full disk nothing ran any more.
* A second stop signal during the agent's shutdown left every worker running without an agent.
* Two agents on one state directory stopped each other's workers for ever.
* Decrypted secrets of an undeployed application stayed on the machine.
* A stop signal went to the worker's whole process group (Linux): a Java bridge ended at once and the job using it failed.
"""
import asyncio
import errno
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from administrator.agent import main as agent_module
from administrator.agent.main import DeploymentFailure, PythonAgent, Settings
from administrator.app import worker_shutdown
from administrator.app.worker_shutdown import WorkerStop, stop_workers

ROOT = Path(__file__).resolve().parents[2]
ITEM = {"id": "0123456789abcdef", "state": "RUNNING", "environment": "dev", "applicationId": "orders",
        "packageId": "orders:1", "packageRevision": "r1", "desiredInstances": 1, "runtimeGeneration": "g1",
        "secrets": {"TOKEN": "one"}, "pythonSource": {"entrypoint": "application/main.py"}}


def package(_body, work, _digest):
    (work / "application").mkdir(parents=True)
    (work / "application" / "__init__.py").write_text("", encoding="utf-8")
    (work / "application" / "main.py").write_text("import time\ntime.sleep(120)\n", encoding="utf-8")
    (work / "manifest.json").write_text('{"applicationId": "orders"}', encoding="utf-8")
    return {"applicationId": "orders"}


class AgentCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="mina agent \u00fc ")
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name).resolve()

    def agent(self):
        agent = PythonAgent(Settings("http://control-plane.test", "mina-agent_x", "plane", state_dir=self.state))
        agent._package = AsyncMock(return_value=(b"zip", "0" * 64))
        agent._report = AsyncMock()
        self.addCleanup(lambda: asyncio.run(agent.close()))
        return agent

    def reconcile(self, agent, extract=package, **changes):
        with patch.object(agent_module, "extract_python_package", side_effect=extract):
            asyncio.run(agent._reconcile_local({**ITEM, **changes}))


class Upgrade(AgentCase):
    def test_a_full_disk_leaves_the_running_version_alone(self):
        agent = self.agent()
        self.reconcile(agent)
        worker = agent.processes[ITEM["id"]][0]

        def full(_body, work, _digest):
            work.mkdir(parents=True)
            raise OSError(errno.ENOSPC, "No space left on device")
        with self.assertRaisesRegex(RuntimeError, "disk is full"):
            self.reconcile(agent, full, packageRevision="r2")
        self.assertIsNone(worker.poll(), "the running version was stopped")
        directory = self.state / ITEM["id"]
        self.assertTrue((directory / "package/application/main.py").is_file())
        self.assertFalse((directory / "package.new").exists())
        self.assertEqual(json.loads((directory / ".deployment-secrets.json").read_text()), {"TOKEN": "one"})
        self.reconcile(agent, packageRevision="r2", secrets={"TOKEN": "two"})  # space again
        self.assertIsNotNone(worker.poll())
        self.assertIsNone(agent.processes[ITEM["id"]][0].poll())
        self.assertEqual(json.loads((directory / ".deployment-secrets.json").read_text()), {"TOKEN": "two"})
        if os.name == "posix":
            self.assertEqual((directory / ".deployment-secrets.json").stat().st_mode & 0o777, 0o600)

    def test_a_package_of_another_application_does_not_replace_the_installed_one(self):
        agent = self.agent()
        self.reconcile(agent)

        def other(*args):
            package(*args)
            return {"applicationId": "other"}
        with self.assertRaises(DeploymentFailure):
            self.reconcile(agent, other, packageRevision="r2")
        manifest = json.loads((self.state / ITEM["id"] / "package/manifest.json").read_text())
        self.assertEqual(manifest, {"applicationId": "orders"})
        self.assertFalse((self.state / ITEM["id"] / "package.new").exists())


class Lifecycle(AgentCase):
    def test_a_second_stop_signal_does_not_leave_workers_behind(self):
        agent = self.agent()
        self.reconcile(agent)
        worker = agent.processes[ITEM["id"]][0]

        async def interrupted():
            agent.client.aclose = AsyncMock(side_effect=asyncio.CancelledError())
            await agent.close()
        with self.assertRaises(asyncio.CancelledError):
            asyncio.run(interrupted())
        self.assertIsNotNone(worker.poll())
        agent.client.aclose = AsyncMock()

    def test_secrets_go_with_the_deployment(self):
        agent = self.agent()
        self.reconcile(agent)
        directory = self.state / ITEM["id"]
        agent._heartbeat = AsyncMock()
        agent.ops.sync = AsyncMock()
        for listing, kept in (([{**ITEM, "state": "STOPPED"}], True), ([], False)):
            agent._request = AsyncMock(return_value=Mock(json=Mock(return_value=listing)))
            asyncio.run(agent.once())
            self.assertEqual((directory / ".deployment-secrets.json").exists(), kept)
        self.assertTrue((directory / "instance-1.log").exists(), "logs stay")

    def test_only_one_agent_uses_a_state_directory(self):
        code = ("import sys; from pathlib import Path; from administrator.agent.main import lock_state_dir; "
                "lock = lock_state_dir(Path(sys.argv[1])); print('locked', flush=True); sys.stdin.read()")
        first = subprocess.Popen([sys.executable, "-c", code, str(self.state)], cwd=ROOT, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(first.stdout.readline().strip(), "locked")
            with self.assertRaisesRegex(SystemExit, "already uses"):
                agent_module.lock_state_dir(self.state)
        finally:
            first.communicate("", timeout=20)
        agent_module.lock_state_dir(self.state).close()


WORKER = r"""
import signal, subprocess, sys, time
from pathlib import Path
out = Path(sys.argv[1])
bridge = subprocess.Popen([sys.executable, "-c", sys.argv[2]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
bridge.stdout.readline()
out.with_suffix(".bridge").write_text(str(bridge.pid))
stop = []
signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
out.with_suffix(".ready").write_text("ready")
while not stop:
    time.sleep(.05)
time.sleep(1)
try:
    bridge.stdin.write("job\n"); bridge.stdin.flush()
    out.write_text(bridge.stdout.readline().strip() or "bridge gone")
except OSError:
    out.write_text("bridge gone")
"""
# Like the Java bridge: no signal handling of its own. The second kind also outlives its worker.
BRIDGE = "import sys\nprint('up', flush=True)\nfor line in sys.stdin: print('done', flush=True)\n"
LINGERING = BRIDGE + "import time\ntime.sleep(60)\n"


@unittest.skipUnless(os.name == "posix", "process groups of Linux")
class WorkerWithChild(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name) / "worker.txt"

    def start(self, bridge, *wrapper):
        command = [*wrapper, sys.executable, "-c", WORKER, str(self.out), bridge]
        process = subprocess.Popen(command, start_new_session=True)
        self.addCleanup(process.wait)
        self.addCleanup(WorkerStop(process).kill)
        deadline = time.monotonic() + 20
        while not self.out.with_suffix(".ready").exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.05)
        return process, int(self.out.with_suffix(".bridge").read_text())

    def gone(self, pid):
        try:
            return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
        except OSError:
            return True

    def test_the_child_serves_the_running_job_until_the_worker_ends(self):
        process, bridge = self.start(BRIDGE)
        self.assertEqual(stop_workers([WorkerStop(process, 10)]), [])
        self.assertEqual(self.out.read_text(), "done")
        self.assertTrue(self.gone(bridge))

    def test_a_child_that_stays_is_ended_right_after_its_worker(self):
        for label, module in (("with psutil", worker_shutdown.psutil), ("without psutil", None)):
            with self.subTest(label), patch.object(worker_shutdown, "psutil", module):
                process, bridge = self.start(LINGERING)
                started = time.monotonic()
                stop = WorkerStop(process, 20)
                self.assertEqual(stop_workers([stop]), [])
                self.assertEqual((self.out.read_text(), stop.outcome), ("done", "graceful"))
                self.assertLess(time.monotonic() - started, 6)
                self.assertTrue(self.gone(bridge))
                for path in self.out.parent.iterdir():
                    path.unlink()

    def test_a_worker_behind_a_shell_still_drains(self):
        process, _bridge = self.start(BRIDGE, "bash", "-c", '"$@"; exit $?', "x")
        self.assertEqual(stop_workers([WorkerStop(process, 10)]), [])
        self.assertTrue(self.out.exists(), "the worker behind the shell did not drain")


class PodShape(unittest.TestCase):
    def test_a_stopping_pod_gets_time_to_finish(self):
        import types
        created = {}
        apps = Mock()
        apps.create_namespaced_deployment.side_effect = lambda _namespace, body: created.update(body)
        apps.read_namespaced_deployment.return_value = Mock(status=Mock(ready_replicas=1))
        with tempfile.TemporaryDirectory() as folder, patch.dict(sys.modules, {
                "kubernetes": types.ModuleType("kubernetes"), "kubernetes.client": types.ModuleType("kubernetes.client"),
                "kubernetes.client.exceptions": types.SimpleNamespace(ApiException=type("ApiException", (Exception,), {}))}):
            agent = PythonAgent(Settings("http://control-plane.test", "k", "plane", "kubernetes", Path(folder)))
            agent._kubernetes, agent._report = lambda: (Mock(), apps), AsyncMock()

            async def run():
                await agent._reconcile_kubernetes({**ITEM, "namespace": "default", "secrets": {"MINA_SHUTDOWN_GRACE_SECONDS": "60"}})
                await agent.client.aclose()
            asyncio.run(run())
        spec = created["spec"]["template"]["spec"]
        self.assertGreater(spec["terminationGracePeriodSeconds"], 60 + agent_module.PRE_STOP_SECONDS)
        self.assertIn("preStop", spec["containers"][0]["lifecycle"])


if __name__ == "__main__":
    unittest.main()
