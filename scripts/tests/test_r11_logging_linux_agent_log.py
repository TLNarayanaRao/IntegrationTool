"""Linux Data Plane agent worker logs are bounded across restarts (final review round 11).

The worker log is named after the deployment and worker slot, so it survives
restarts, and the agent appended to it forever. It now keeps one previous log
(``MINA_AGENT_MAX_LOG_MB``, default 50), like the Python agent."""
import os
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

AGENT = Path(__file__).resolve().parents[1] / "linux" / "remote-data-plane-agent.py"


class LinuxAgentWorkerLogRotation(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        ini = root / "agent.ini"
        ini.write_text("[control-plane]\n[data-plane]\nid=qa\nagent_key=mina-agent_x\n", encoding="utf-8")
        values = {"MINA_CONFIG_FILE": str(ini), "MINA_INSTALL_ROOT": str(root), "MINA_AGENT_ROOT": str(root / "state"),
                  "MINA_AGENT_MAX_LOG_MB": "1"}
        with patch.dict(os.environ, values):
            self.ns = runpy.run_path(str(AGENT))["reconcile"].__globals__

    def test_starting_a_worker_rotates_an_oversized_log(self):
        log = self.ns["LOG_ROOT"] / "qa-dep-1-1.log"
        log.write_bytes(b'{"level":"INFO"}\n' * 80000)  # about 1.4 MB
        with patch("subprocess.Popen", Mock(return_value=Mock(pid=4321))):
            self.ns["_start_instances"]({"id": "qa-dep-1", "desiredInstances": 1})
        previous = log.with_name(log.name + ".1")
        self.assertTrue(previous.is_file(), "the oversized log was not rotated")
        self.assertGreater(previous.stat().st_size, 1024 * 1024)
        self.assertEqual(log.stat().st_size, 0)

    def test_log_tail_does_not_split_records_on_unicode_line_separators(self):
        log = self.ns["LOG_ROOT"] / "qa-dep-3-1.log"
        record = '{"message":"hello\u2028{\\"level\\":\\"ERROR\\"}"}'
        log.write_bytes(("first\r\n" + record + "\n").encode("utf-8"))
        self.assertEqual(self.ns["tail_log_lines"](log, 10, 4096), ["first", record])

    def test_a_small_log_is_kept(self):
        log = self.ns["LOG_ROOT"] / "qa-dep-2-1.log"
        log.write_bytes(b"line\n")
        self.ns["rotate_worker_log"](log)
        self.assertEqual(log.read_bytes(), b"line\n")
        self.assertFalse(log.with_name(log.name + ".1").exists())


if __name__ == "__main__":
    unittest.main()
