"""Round 29: a request the Control Plane refuses concerns one application; the agent keeps looking after the others."""
import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from administrator.agent import runtime_ops
from administrator.agent.main import DeploymentFailure, PythonAgent, Settings


class Worker:
    pid = 1

    def poll(self):
        return None


class AgentIsolationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.agent = PythonAgent(Settings("http://127.0.0.1:1", "key", "plane", state_dir=Path(folder.name).resolve()))
        self.items = [{"id": f"deployment-{number}", "state": "RUNNING", "environment": "dev",
                       "pythonSource": {"entrypoint": "application/main.py"}} for number in (1, 2)]
        self.sent, self.refused, self.lost = [], (), False
        self.agent._request = self.request

    async def request(self, method, path, **values):
        name = path.split("/agent/")[-1]
        if self.lost and method == "POST":
            raise httpx.ConnectError("lost")
        if any(part in path for part in self.refused):
            raise httpx.HTTPStatusError("refused", request=httpx.Request(method, "http://x"), response=httpx.Response(413))
        if name == "deployments":
            return httpx.Response(200, json=self.items)
        if name == "ops/sync":
            return httpx.Response(200, json={"controls": {}, "commands": [{"id": "c1", "type": "other"}, {"id": "c2", "type": "other"}]})
        self.sent.append((name, values.get("json")))
        return httpx.Response(200, json={"accepted": [job["id"] for job in (values.get("json") or {}).get("jobs", [])]})

    def names(self):
        return [name for name, _ in self.sent]

    async def test_an_application_whose_failure_report_is_refused_does_not_stop_the_cycle(self):
        reconciled = []

        async def reconcile(item):
            reconciled.append(item["id"])
            if item["id"] == "deployment-1":
                raise DeploymentFailure("broken package")
        self.agent._reconcile_local = reconcile
        self.refused = ("deployment-1",)
        await self.agent.once()
        self.assertEqual(reconciled, ["deployment-1", "deployment-2"])

    async def test_a_refused_upload_does_not_hold_back_commands_and_other_applications(self):
        self.agent.processes = {item["id"]: [Worker()] for item in self.items}
        self.refused = ("deployment-1", "/c1/")
        await self.agent.ops.sync(self.items)
        self.assertEqual(self.names(), ["ops/deployments/deployment-2/status", "ops/commands/c2/result"])

    async def test_a_lost_connection_still_ends_the_exchange_at_once(self):
        self.agent.processes = {item["id"]: [Worker()] for item in self.items}
        self.lost = True
        with self.assertRaises(httpx.ConnectError):
            await self.agent.ops.sync(self.items)

    async def test_large_failed_jobs_are_sent_in_smaller_requests(self):
        folder = self.agent.ops.ops_dir("deployment-1") / "failed"
        folder.mkdir(parents=True)
        for number in range(5):
            (folder / f"{number}.json").write_text(json.dumps({"id": f"job-{number}", "input": "x" * 400}), encoding="utf-8")
        with patch.object(runtime_ops, "UPLOAD_BYTES", 1000):
            await self.agent.ops._upload_failed_jobs("deployment-1")
        self.assertEqual([[job["id"] for job in body["jobs"]] for _, body in self.sent],
                         [["job-0", "job-1"], ["job-2", "job-3"], ["job-4"]])
        self.assertEqual(list(folder.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
