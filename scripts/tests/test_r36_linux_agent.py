"""Round 36, Linux Data Plane agent: a Starter Task starts and stops while the other endpoints of its port keep answering."""
import json
import os
import runpy
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
WORKER = """
import json, os, time
if 'live' in os.environ['MINA_ENVIRONMENT']:
    control, status = os.environ['MINA_STARTERS_FILE'], os.environ['MINA_STARTERS_STATUS_FILE']
    while True:
        try:
            value = json.load(open(control, encoding='utf-8'))
            with open(status + '.w', 'w', encoding='utf-8') as out:
                json.dump({'revision': value['revision'], 'running': value['enabled'], 'errors': {}}, out)
            os.replace(status + '.w', status)
        except (OSError, ValueError):
            pass
        time.sleep(.05)
time.sleep(60)
"""


class LinuxAgentStarterTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        ini = self.root / "agent.ini"
        ini.write_text("[control-plane]\n[data-plane]\nid=qa\nagent_key=mina-agent_x\n", encoding="utf-8")
        with patch.dict(os.environ, {"MINA_CONFIG_FILE": str(ini), "MINA_INSTALL_ROOT": str(self.root), "MINA_AGENT_ROOT": str(self.root / "state")}):
            self.ns = runpy.run_path(str(ROOT / "scripts" / "linux" / "remote-data-plane-agent.py"))["reconcile"].__globals__
        script = self.root / "worker.py"
        script.write_text(WORKER, encoding="utf-8")
        self.ns["COMMAND"] = f'"{Path(sys.executable).as_posix()}" "{script.as_posix()}"'
        self.reports = []
        self.ns["json_call"] = Mock(side_effect=lambda _method, _path, body=None: self.reports.append(body) or {})
        application = self.root / "state" / "applications" / "dep-00001" / "application"
        application.mkdir(parents=True)
        (application / "project.json").write_text("{}", encoding="utf-8")
        self.addCleanup(lambda: self.ns["stop_many"]({"dep-00001": True}))

    def item(self, environment, states, **more):
        return {"id": "dep-00001", "state": "RUNNING", "environment": environment, "runtimeGeneration": "g1", "desiredInstances": 1, "starterStates": states, **more}

    def pid(self):
        return self.ns["workers"]["dep-00001"]["processes"][0].pid

    def change(self, environment):
        self.ns["reconcile"]([self.item(environment, {"a": "STARTED", "b": "STARTED"})])
        before = self.pid()
        log = self.ns["LOG_ROOT"] / "dep-0000-1.log"
        end = time.monotonic() + 20
        while environment == "live" and not self.ns["live_starters"].supported([log]):
            self.assertLess(time.monotonic(), end)
            time.sleep(.05)
        changed = self.item(environment, {"a": "STARTED", "b": "STOPPED"}, runtimeGeneration="g2", liveGeneration={"base": "g1", "current": "g2"})
        self.ns["reconcile"]([changed])
        self.ns["reconcile"]([changed])
        self.assertEqual((self.reports[-1]["state"], self.reports[-1]["runtimeGeneration"]), ("RUNNING", "g2"))
        return before, self.pid(), log

    def test_the_running_worker_follows_the_change(self):
        before, after, log = self.change("live")
        self.assertEqual(before, after)
        self.assertEqual(json.loads(log.with_suffix(".starters-status").read_text(encoding="utf-8"))["running"], ["a"])

    def test_an_older_worker_restarts(self):
        before, after, _log = self.change("older")
        self.assertNotEqual(before, after)

    def test_a_restart_by_the_operator_still_restarts(self):
        before, _after, _log = self.change("live")
        self.ns["reconcile"]([self.item("live", {"a": "STARTED", "b": "STOPPED"}, runtimeGeneration="g3", liveGeneration={"base": "g1", "current": "g2"})])
        self.assertNotEqual(self.pid(), before)


if __name__ == "__main__":
    unittest.main()
