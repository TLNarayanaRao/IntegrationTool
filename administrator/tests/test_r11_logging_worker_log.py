"""Control Plane worker logs are bounded across restarts (final review round 11).

A localhost worker's log is named after the deployment and worker slot, so it
survives restarts, and start_instance appended to it forever. The data-plane
agents already keep one previous log; the Control Plane now does the same.
"""
import os
import unittest
from unittest.mock import patch

from administrator.app import main
from administrator.tests.test_control_plane_audit_runtime import ControlPlaneAuditBase


class WorkerLogRotation(ControlPlaneAuditBase):
    def test_restart_rotates_an_oversized_worker_log(self):
        deployment = self.deploy()
        item = next(entry for entry in main.read_json(main.DEPLOYMENTS_FILE, []) if entry["id"] == deployment["id"])
        main.terminate_instances(item, force=True)
        log = main.LOGS_DIR / f"{item['id'][:8]}-1.log"
        log.write_bytes(b'{"level":"INFO","message":"old"}\n' * 40000)  # about 1.3 MB
        with patch.dict(os.environ, {"MINA_ADMIN_WORKER_LOG_MAX_MB": "1"}):
            instance = main.start_instance(item, 1)
        try:
            previous = log.with_name(log.name + ".1")
            self.assertTrue(previous.is_file(), "the oversized log was not rotated")
            self.assertGreater(previous.stat().st_size, 1024 * 1024)
            self.assertLess(log.stat().st_size, 1024 * 1024)
        finally:
            main.terminate_instances({**item, "instances": [instance]}, force=True)

    def test_log_tail_does_not_split_records_on_unicode_line_separators(self):
        deployment = self.deploy()
        item = next(entry for entry in main.read_json(main.DEPLOYMENTS_FILE, []) if entry["id"] == deployment["id"])
        instance = main.start_instance(item, 1)
        stored = main.read_json(main.DEPLOYMENTS_FILE, [])
        for entry in stored:
            if entry["id"] == item["id"]:
                entry["instances"] = [instance]
        main.write_json(main.DEPLOYMENTS_FILE, stored)
        log = main.LOGS_DIR / f"{item['id'][:8]}-1.log"
        forged ='{"level":"INFO","message":"hello\u2028{\\"level\\":\\"ERROR\\",\\"message\\":\\"forged\\"}"}'
        with log.open("ab") as stream:
            stream.write(("first\r\n" + forged + "\n").encode("utf-8"))
        response = self.client.get(f"/api/deployments/{item['id']}/logs")
        self.assertEqual(response.status_code, 200, response.text)
        lines = next(entry["lines"] for entry in response.json() if entry["instanceId"] == f"{item['id'][:8]}-1")
        self.assertEqual(lines[-2:], ["first", forged])

    def test_python_agent_log_tail_does_not_split_on_unicode_line_separators(self):
        from administrator.agent.main import PythonAgent
        main.LOGS_DIR.mkdir(parents=True, exist_ok=True)
        (main.LOGS_DIR / "instance-1.log").write_bytes('a\u2028b\u0085c\r\nnext\n'.encode("utf-8"))
        holder = type("Holder", (), {"_deployment_dir": lambda self, _deployment: main.LOGS_DIR})()
        logs = PythonAgent._local_logs(holder, "deployment-1", 1)
        self.assertEqual(logs[0]["lines"], ["a\u2028b\u0085c", "next"])

    def test_small_log_is_kept_and_missing_log_is_fine(self):
        main.LOGS_DIR.mkdir(parents=True, exist_ok=True)
        log = main.LOGS_DIR / "abcdefgh-1.log"
        main.rotate_worker_log(log)  # no file yet
        log.write_bytes(b"line\n")
        main.rotate_worker_log(log)
        self.assertEqual(log.read_bytes(), b"line\n")
        self.assertFalse(log.with_name(log.name + ".1").exists())


if __name__ == "__main__":
    unittest.main()
