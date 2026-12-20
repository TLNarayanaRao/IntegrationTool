"""Final Control Plane review (19 December 2026): graceful worker stop.

Runtime workers (backend/run_deployment.py, the exported engine) drain on SIGTERM
or Ctrl+Break: intake stops, running jobs get MINA_SHUTDOWN_GRACE_SECONDS
(default 30) to finish, and the worker exits 0. The Control Plane defeated that:

* Windows: ``taskkill /T /F`` killed the worker at once (no Ctrl+Break), and a
  Ctrl+Break sent the obvious way (os.kill) never arrives at a worker started with
  CREATE_NO_WINDOW, because it has its own hidden console;
* Linux: SIGTERM was followed by SIGKILL after 5 s;
* workers recovered from an earlier run got 4 s (TerminateProcess on Windows);
* the Python agent used TerminateProcess on Windows and a 10 s wait;
* a bulk stop stopped deployments one after the other.
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from administrator.app import main, worker_shutdown

# A worker that drains like run_deployment.py: on the stop signal it finishes
# its "job" (JOB seconds), writes "drained" and exits 0. "ignore" never stops.
WORKER = r"""
import signal, sys, time
from pathlib import Path
out, job, mode = Path(sys.argv[1]), float(sys.argv[2]), sys.argv[3]
stop = []
def request(*_): stop.append(1)
for name in ("SIGTERM", "SIGINT", "SIGBREAK"):
    number = getattr(signal, name, None)
    if number is not None:
        signal.signal(number, signal.SIG_IGN if mode == "ignore" else request)
out.with_suffix(".ready").write_text("ready")
while not stop:
    time.sleep(.05)
time.sleep(job)
out.write_text("drained")
sys.exit(0)
"""


def start_worker(folder: Path, name: str, job: float = 1.0, mode: str = "drain"):
    """Start a worker exactly as start_instance does (own process group, no window)."""
    out = folder / f"{name}.txt"
    flags = (subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == "nt" else 0
    process = subprocess.Popen([sys.executable, "-c", WORKER, str(out), str(job), mode], creationflags=flags,
                               start_new_session=os.name == "posix", stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 30
    while not out.with_suffix(".ready").exists():
        if process.poll() is not None or time.monotonic() > deadline:
            raise RuntimeError("test worker did not start")
        time.sleep(.05)
    return process, out


class GracefulStopCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.processes = []

        def reap():
            for process in self.processes:
                if process.poll() is None:
                    process.kill()
                    process.wait(10)
        self.addCleanup(reap)

    def worker(self, name, job=1.0, mode="drain"):
        process, out = start_worker(self.folder, name, job, mode)
        self.processes.append(process)
        return process, out

    def owned_instance(self, name, process, grace=30):
        main.PROCESS_HANDLES[name] = process
        self.addCleanup(main.PROCESS_HANDLES.pop, name, None)
        return {"id": name, "ownerRunId": main.RUN_ID, "pid": process.pid, "state": "RUNNING",
                "shutdownGraceSeconds": grace}


class ControlPlaneStopTests(GracefulStopCase):
    def test_stop_lets_the_in_flight_job_finish(self):
        process, out = self.worker("w1", job=1.5)
        instance = self.owned_instance("w1", process)
        main.terminate_instance(instance)
        self.assertEqual(out.read_text() if out.exists() else None, "drained", "the worker was killed mid-job")
        self.assertEqual(process.returncode, 0)
        self.assertEqual(instance["state"], "STOPPED")

    def test_kill_is_immediate(self):
        process, out = self.worker("w1", job=5)
        started = time.monotonic()
        main.terminate_instance(self.owned_instance("w1", process), force=True)
        self.assertLess(time.monotonic() - started, 5)
        self.assertIsNotNone(process.poll())
        self.assertFalse(out.exists())

    def test_a_hung_worker_is_killed_after_grace_and_margin(self):
        process, _ = self.worker("w1", mode="ignore")
        started = time.monotonic()
        with patch.object(worker_shutdown, "STOP_MARGIN_SECONDS", 0.5):
            main.terminate_instance(self.owned_instance("w1", process, grace=0.5))
        elapsed = time.monotonic() - started
        self.assertIsNotNone(process.poll())
        self.assertGreaterEqual(elapsed, 0.9, "the worker was not given its grace period")
        self.assertLess(elapsed, 8)

    def test_instances_of_a_deployment_stop_in_parallel(self):
        first, first_out = self.worker("w1", job=2)
        second, second_out = self.worker("w2", job=2)
        item = {"instances": [self.owned_instance("w1", first), self.owned_instance("w2", second)]}
        started = time.monotonic()
        main.terminate_instances(item)
        self.assertLess(time.monotonic() - started, 3.6, "workers were stopped one after the other")
        self.assertEqual((first_out.read_text(), second_out.read_text()), ("drained", "drained"))

    def test_a_worker_recovered_from_an_earlier_run_also_drains(self):
        import psutil
        process, out = self.worker("w1", job=1.5)
        main.stop_recovered_worker(psutil.Process(process.pid), False, 30)
        process.wait(10)
        self.assertEqual(out.read_text() if out.exists() else None, "drained")

    def test_instance_grace_comes_from_the_worker_environment(self):
        self.assertEqual(main.instance_shutdown_grace({"shutdownGraceSeconds": 12}), 12)
        self.assertEqual(main.instance_shutdown_grace({}), 30)
        self.assertEqual(main.instance_shutdown_grace({"shutdownGraceSeconds": 10 ** 6}),
                         worker_shutdown.MAX_SHUTDOWN_GRACE_SECONDS)
        self.assertEqual(worker_shutdown.shutdown_grace("abc"), 30)
        self.assertEqual(worker_shutdown.shutdown_grace("-4"), 0)
        self.assertEqual(worker_shutdown.shutdown_grace("nan"), 30)

    def test_bulk_actions_run_in_parallel(self):
        def slow(deployment_id, action, request):
            time.sleep(1)
            return {"id": deployment_id, "action": action}
        with patch.object(main, "lifecycle", side_effect=slow):
            started = time.monotonic()
            result = main.bulk_deployment_action({"action": "stop", "deploymentIds": ["a", "b", "c", "a"]}, Mock())
        self.assertLess(time.monotonic() - started, 2.5)
        self.assertEqual([row["id"] for row in result["results"]], ["a", "b", "c"])

    def test_bulk_starts_stay_sequential_for_slot_checks(self):
        running, peak = [0], [0]

        def start(deployment_id, action, request):
            running[0] += 1
            peak[0] = max(peak[0], running[0])
            time.sleep(.2)
            running[0] -= 1
            return {"id": deployment_id}
        with patch.object(main, "lifecycle", side_effect=start):
            main.bulk_deployment_action({"action": "start", "deploymentIds": ["a", "b", "c"]}, Mock())
        self.assertEqual(peak[0], 1)

    def test_bulk_errors_are_reported_per_deployment(self):
        def lifecycle(deployment_id, action, request):
            if deployment_id == "b":
                raise main.HTTPException(409, "busy")
            return {"id": deployment_id}
        with patch.object(main, "lifecycle", side_effect=lifecycle):
            result = main.bulk_deployment_action({"action": "stop", "deploymentIds": ["a", "b"]}, Mock())
        self.assertEqual(result["results"], [{"id": "a"}, {"id": "b", "error": "busy"}])


class PythonAgentStopTests(GracefulStopCase):
    def agent(self):
        from administrator.agent.main import PythonAgent, Settings
        agent = PythonAgent(Settings("http://127.0.0.1:9", "key", "plane", state_dir=self.folder / "state"))
        self.addCleanup(lambda: __import__("asyncio").run(agent.client.aclose()))
        return agent

    def test_the_agent_stop_lets_the_in_flight_job_finish(self):
        agent = self.agent()
        process, out = self.worker("a1", job=1.5)
        agent.processes["deployment-1"] = [process]
        agent.shutdown_grace["deployment-1"] = 30
        agent._stop_local("deployment-1")
        self.assertEqual(out.read_text() if out.exists() else None, "drained")
        self.assertEqual(process.returncode, 0)

    def test_the_agent_stops_deployments_in_parallel(self):
        agent = self.agent()
        first, first_out = self.worker("a1", job=2)
        second, second_out = self.worker("a2", job=2)
        agent.processes.update({"deployment-1": [first], "deployment-2": [second]})
        started = time.monotonic()
        agent._stop_many({"deployment-1": False, "deployment-2": False})
        self.assertLess(time.monotonic() - started, 3.6)
        self.assertEqual((first_out.read_text(), second_out.read_text()), ("drained", "drained"))
        self.assertEqual(agent.processes, {})

    def test_agent_workers_lead_their_own_process_group(self):
        import inspect
        from administrator.agent import main as agent_main
        source = inspect.getsource(agent_main.PythonAgent._reconcile_local)
        self.assertIn("CREATE_NEW_PROCESS_GROUP", source)
        self.assertIn("start_new_session", source)


if __name__ == "__main__":
    unittest.main()
