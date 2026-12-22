"""The Linux Data Plane agent applies the Control Plane's per-deployment log limits."""
import os
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

AGENT = Path(__file__).resolve().parents[1] / "linux" / "remote-data-plane-agent.py"


class LinuxAgentLogLimitTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        ini = self.root / "agent.ini"
        ini.write_text("[control-plane]\n[data-plane]\nid=qa\nagent_key=mina-agent_x\n", encoding="utf-8")
        values = {"MINA_CONFIG_FILE": str(ini), "MINA_INSTALL_ROOT": str(self.root), "MINA_AGENT_ROOT": str(self.root / "state")}
        with patch.dict(os.environ, values):
            self.ns = runpy.run_path(str(AGENT))["reconcile"].__globals__
        self.logs = self.root / "logs"
        self.logs.mkdir()
        self.app = self.root / "application"
        self.app.mkdir()

    def write(self, name, size):
        path = self.logs / name
        path.write_bytes(b"x" * size)
        return path

    def test_new_engine_rotates_its_own_log_with_the_deployment_limits(self):
        (self.app / "main.py").write_text("# reads MINA_LOG_MAX_FILES\n", encoding="utf-8")
        log = self.logs / "abcdef12-1.log"
        capture, environment = self.ns["prepare_worker_logs"](log, {"maxFileSizeMb": 5, "maxFiles": 3}, self.app)
        self.assertEqual(capture.name, "abcdef12-1.stdout")
        self.assertEqual(environment["MINA_LOG_FILE"], str(log.resolve()))
        self.assertEqual(environment["MINA_LOG_MAX_BYTES"], str(5 * 1024 * 1024))
        self.assertEqual(environment["MINA_LOG_MAX_FILES"], "3")
        self.assertEqual(environment["MINA_LOG_BACKUP_COUNT"], "2")
        self.assertEqual(environment["MINA_LOG_CONSOLE"], "0")

    def test_older_engine_log_is_rotated_and_pruned_at_start(self):
        (self.app / "main.py").write_text("# old engine\n", encoding="utf-8")
        limits = {"maxFileSizeMb": 0.1, "maxFiles": 2}
        log = self.write("abcdef12-1.log", 200 * 1024)
        self.write("abcdef12-1.log.1", 10)
        self.write("abcdef12-1.log.2", 10)  # beyond the 2 files kept
        capture, environment = self.ns["prepare_worker_logs"](log, limits, self.app)
        self.assertEqual((capture, environment), (log, {}))
        self.assertFalse(log.exists())
        self.assertEqual((self.logs / "abcdef12-1.log.1").stat().st_size, 200 * 1024)
        self.assertFalse((self.logs / "abcdef12-1.log.2").exists())

    def test_without_limits_from_an_older_control_plane_the_previous_rotation_stays(self):
        log = self.logs / "abcdef12-1.log"
        capture, environment = self.ns["prepare_worker_logs"](log, None, self.app)
        self.assertEqual((capture, environment), (log, {}))
        capture, environment = self.ns["prepare_worker_logs"](log, {"maxFileSizeMb": 0, "maxFiles": 3}, self.app)
        self.assertEqual((capture, environment), (log, {}), "invalid limits are ignored")


if __name__ == "__main__":
    unittest.main()
