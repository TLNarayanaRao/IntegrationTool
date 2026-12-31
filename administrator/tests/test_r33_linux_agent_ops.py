"""Round 33: intake controls, failed jobs, replay and run now on the standalone Linux agent."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from administrator.app import linux_agent_ops
from administrator.app.linux_agent_ops import LinuxAgentOps

BASE = "/api/data-planes/qa/agent/ops"
APPLICATION = """import json, os, sys, time
job = json.load(open(sys.argv[sys.argv.index("--replay-file") + 1]))
time.sleep(job.get("sleep", 0))
print(json.dumps({"status": job["end"], "output": {"plane": os.environ["PLANE"]}, "fault": {"message": "Order rejected"}}))
sys.exit(0 if job["end"] == "completed" else 4)
"""


def refused(code):
    return urllib.error.HTTPError("u", code, "refused", {}, None)


class LinuxAgentOpsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "package").mkdir()
        (self.root / "package" / "job.py").write_text(APPLICATION, encoding="utf-8")
        self.commands, self.controls, self.calls = [], {}, []
        self.problems = {}  # path -> exception
        self.ops = self.agent()

    def agent(self):
        return LinuxAgentOps(self.root / "ops", "qa", self.call, self.job_command)

    def job_command(self, deployment):
        if deployment["id"] == "old":
            raise ValueError("Not a Python package")
        return [sys.executable, "job.py"], self.root / "package", {**os.environ, "PLANE": "qa"}

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if path in self.problems:
            raise self.problems[path]
        if method == "GET":
            return {"commands": self.commands, "controls": self.controls}
        return {"accepted": [job["id"] for job in body["jobs"] if job["id"] != "refused"]} if path.endswith("/failed-jobs") else {}

    def sync(self, ops=None, wait=True):
        ops = ops or self.ops
        ops.sync([{"id": "d1"}, {"id": "d2"}, {"id": "old"}], ["d1", "d2"])
        for thread in list(ops.running.values()) if wait else ():
            thread.join(30)

    def results(self):
        return [(path.split("/")[-2], body["status"], body["message"]) for _, path, body in self.calls if path.endswith("/result")]

    @staticmethod
    def command(identifier, deployment="d1", **job):
        return {"id": identifier, "type": "run-job", "deploymentId": deployment, "job": {"end": "completed", **job}}

    def test_controls_are_written_for_assigned_applications(self):
        self.controls = {"d1": {"starters": {"a": {"paused": True}}}, "foreign": {}}
        self.sync()
        variables = self.ops.worker_variables("d1")
        self.assertEqual(json.loads(Path(variables["MINA_CONTROL_FILE"]).read_text()), self.controls["d1"])
        self.assertFalse((self.root / "ops" / "foreign").exists())
        self.assertEqual(self.calls[0][:2], ("GET", f"{BASE}/sync?mode=local"))
        if os.name == "posix":
            self.assertEqual((self.root / "ops" / "d1").stat().st_mode & 0o777, 0o700)
            self.assertEqual(Path(variables["MINA_CONTROL_FILE"]).stat().st_mode & 0o777, 0o600)

    def test_failed_jobs_are_deleted_after_the_control_plane_has_them(self):
        for name, text in (("a", '{"id":"a","n":NaN}'), ("b", '{"id":"refused"}'), ("c", '{"id":"c"')):
            path = Path(self.ops.worker_variables("d1")["MINA_FAILED_JOBS_DIR"]) / f"{name}.json"
            path.parent.mkdir(exist_ok=True)
            path.write_text(text, encoding="utf-8")
        url = f"{BASE}/deployments/d1/failed-jobs"
        self.problems[url] = refused(503)
        self.sync()
        self.assertEqual(sorted(item.name for item in path.parent.iterdir()), ["a.json", "b.json"])  # c was cut off
        del self.problems[url]
        self.sync()
        self.assertEqual([item.name for item in path.parent.iterdir()], ["b.json"])
        self.assertEqual(self.calls[-1][2]["jobs"][0], {"id": "a", "n": "NaN"})

    def test_failed_jobs_are_sent_in_parts(self):
        folder = Path(self.ops.worker_variables("d2")["MINA_FAILED_JOBS_DIR"])
        folder.mkdir()
        for number in range(120):
            (folder / f"{number:03}.json").write_text(json.dumps({"id": f"j{number}"}), encoding="utf-8")
        self.sync()
        self.assertEqual([len(body["jobs"]) for _, path, body in self.calls if path.endswith("failed-jobs")], [50, 50, 20])
        self.assertEqual(list(folder.iterdir()), [])

    def test_a_command_runs_once_and_its_result_is_sent(self):
        self.commands = [self.command("ok"), self.command("bad", end="failed")]
        self.sync()
        self.assertEqual(sorted(self.results()), [("bad", "FAILED", "Order rejected"), ("ok", "SUCCEEDED", "Job completed")])
        report = next(body["report"] for _, path, body in self.calls if path.endswith("ok/result"))
        self.assertEqual(json.loads(report["outputPreview"]), {"plane": "qa"})
        with patch.object(linux_agent_ops, "run_job_process") as run:
            self.sync()  # delivered again, for example because the answer was lost
            self.sync(self.agent())
        run.assert_not_called()
        self.assertEqual(self.results().count(("ok", "SUCCEEDED", "Job completed")), 3)

    def test_a_lost_result_is_sent_with_the_next_cycle(self):
        self.commands = [self.command("ok")]
        self.problems[f"{BASE}/commands/ok/result"] = urllib.error.URLError("down")
        self.sync()
        self.assertEqual(self.ops.running, {})
        self.problems.clear()
        self.calls.clear()
        self.sync()
        self.assertEqual(self.results(), [("ok", "SUCCEEDED", "Job completed")])

    def test_a_job_of_a_killed_agent_is_unknown(self):
        self.ops._record("lost", {"state": "running"})
        self.commands = [self.command("lost")]
        self.sync(self.agent())
        self.assertEqual(self.results(), [("lost", "UNKNOWN", linux_agent_ops.RESTARTED)])

    def test_what_cannot_run_is_answered_at_once(self):
        self.commands = [self.command("a", "old"), self.command("b", "gone"), {**self.command("c"), "type": "other"}, "x", {"id": ""}]
        self.sync()
        self.assertEqual([(name, status) for name, status, _ in self.results()], [("a", "FAILED"), ("b", "FAILED"), ("c", "FAILED")])
        self.assertEqual(self.results()[0][2], "Not a Python package")

    def test_no_more_than_four_jobs_and_a_stop_ends_them(self):
        self.commands = [self.command(f"j{number}", sleep=60) for number in range(6)]
        self.sync(wait=False)
        self.sync(wait=False)
        self.assertEqual(sorted(self.ops.running), ["j0", "j1", "j2", "j3"])
        time.sleep(1)
        began = time.monotonic()
        self.ops.shutdown(20)
        self.assertLess(time.monotonic() - began, 15)
        self.assertEqual({(status, name) for name, status, _ in self.results()}, {("UNKNOWN", f"j{number}") for number in range(4)})

    def test_one_refused_request_does_not_stop_the_others(self):
        self.commands = [self.command("a", "old"), self.command("b", "old")]
        self.problems[f"{BASE}/commands/a/result"] = refused(409)
        self.sync()
        self.assertEqual([name for name, _, _ in self.results()], ["a", "b"])

    def test_a_control_plane_without_runtime_operations_is_not_asked_again(self):
        self.problems[f"{BASE}/sync?mode=local"] = refused(404)
        self.sync()
        self.sync()
        self.assertEqual((len(self.calls), self.ops.supported), (1, False))

    def test_the_journal_stays_small_and_survives_damage(self):
        with patch.object(linux_agent_ops, "MAX_JOURNAL", 5):
            threads = [threading.Thread(target=self.ops._record, args=(f"c{number}", {"state": "done"})) for number in range(20)]
            for thread in threads: thread.start()  # noqa: E701
            for thread in threads: thread.join()  # noqa: E701
        self.assertEqual(len(self.ops.journal()), 5)
        (self.root / "ops" / "journal.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.ops.journal(), {})


if __name__ == "__main__":
    unittest.main()