"""API management on the standalone Linux Data Plane agent: the deployment record's
apiPolicy becomes the worker's MINA_API_POLICY_FILE, and usage files are uploaded
then removed. Without apiPolicy nothing is written (existing deployments unchanged)."""
import json
import os
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

AGENT = Path(__file__).resolve().parents[1] / "linux" / "remote-data-plane-agent.py"
POLICY = {"format": "mina-api-policy", "version": 1, "deploymentId": "qa-1", "apis": [], "keys": []}


class LinuxAgentApiPolicyTests(unittest.TestCase):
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
        self.ns["start"] = lambda deployment: self.ns["workers"].__setitem__(deployment["id"], {
            "processes": [Mock(pid=1, **{"poll.return_value": None})], "package": None,
            "generation": deployment.get("runtimeGeneration"), "packageRevision": deployment.get("packageRevision"), "startedAt": 0})
        self.policy_file = self.ns["API_ROOT"] / "qa-1" / "api-policy.json"

    def deployment(self, **extra):
        return {"id": "qa-1", "state": "RUNNING", "runtimeGeneration": "g1", "packageRevision": "r1", **extra}

    def test_policy_is_written_replaced_and_removed(self):
        self.ns["reconcile"]([self.deployment()])
        self.assertFalse(self.ns["API_ROOT"].exists(), "nothing is written without API management")
        self.ns["reconcile"]([self.deployment(apiPolicy=POLICY)])
        self.assertEqual(json.loads(self.policy_file.read_text()), POLICY)
        changed = {**POLICY, "revision": "2"}
        self.ns["reconcile"]([self.deployment(apiPolicy=changed)])
        self.assertEqual(json.loads(self.policy_file.read_text())["revision"], "2")
        self.ns["reconcile"]([self.deployment()])
        self.assertFalse(self.policy_file.exists())

    def test_worker_environment_names_the_policy_and_usage_paths(self):
        application = self.ns["APP_ROOT"] / "qa-1" / "application"
        application.mkdir(parents=True)
        (application / "project.json").write_text("{}", encoding="utf-8")
        with patch("subprocess.Popen", return_value=Mock(pid=7)) as popen:
            self.ns["_start_instances"]({**self.deployment(), "environment": "qa"})
        env = popen.call_args.kwargs["env"]
        self.assertEqual(env["MINA_API_POLICY_FILE"], str(self.policy_file))
        self.assertEqual(env["MINA_API_USAGE_DIR"], str(self.policy_file.parent / "api-usage"))

    def test_usage_files_are_uploaded_then_removed(self):
        usage = self.ns["API_ROOT"] / "qa-1" / "api-usage"
        usage.mkdir(parents=True)
        document = {"format": "mina-api-usage", "version": 1, "deploymentId": "qa-1", "rows": [{"route": "GET /a", "calls": 1}]}
        (usage / "usage-1.json").write_text(json.dumps(document), encoding="utf-8")
        self.ns["ship_api_usage"](self.deployment())
        call, = [c for c in self.calls.call_args_list if c.args[1].endswith("/api-usage")]
        self.assertEqual(call.args[1], "/api/data-planes/qa/agent/deployments/qa-1/api-usage")
        self.assertEqual(call.args[2], {"files": [document]})
        self.assertEqual(list(usage.iterdir()), [])
        self.calls.reset_mock()
        self.ns["ship_api_usage"](self.deployment())
        self.assertFalse(self.calls.called, "nothing to upload, no request")

    def test_a_failed_upload_keeps_the_files(self):
        usage = self.ns["API_ROOT"] / "qa-1" / "api-usage"
        usage.mkdir(parents=True)
        (usage / "usage-1.json").write_text(json.dumps({"format": "mina-api-usage", "rows": []}), encoding="utf-8")
        self.calls.side_effect = OSError("offline")
        with self.assertRaises(OSError):
            self.ns["ship_api_usage"](self.deployment())
        self.assertEqual([p.name for p in usage.iterdir()], ["usage-1.json"])


if __name__ == "__main__":
    unittest.main()
