"""Change control cannot be bypassed through how a request is encoded or which route it uses."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from administrator.app import main  # noqa: E402
from administrator.tests.test_r12_change_control import ChangeControlTestCase  # noqa: E402


class ChangeControlBypass(ChangeControlTestCase):
    def protect_production(self):
        self.plane()
        self.upload("1.0.0")
        production = self.deploy(environment="production")
        self.ok(self.client.put("/api/change-control/policy", json={
            "protectedEnvironments": ["production"], "requiredApprovals": 0,
            "enforceDirectChanges": True, "requireTicket": False}))
        return production

    def test_body_encoding_does_not_skip_the_guard(self):
        production = self.protect_production()
        body = {"action": "restart", "deploymentIds": [production["id"]]}
        self.assertEqual(self.client.post("/api/deployments/bulk", json=body).status_code, 428)
        upper = self.client.post("/api/deployments/bulk", content=json.dumps(body).encode(),
                                 headers={"content-type": "application/JSON; charset=UTF-8"})
        self.assertEqual(upper.status_code, 428, upper.text)
        untyped = self.client.post("/api/deployments/bulk", content=json.dumps(body).encode(),
                                   headers={"content-type": ""})
        self.assertIn(untyped.status_code, (428, 422), untyped.text)
        padded = json.dumps(body) + " " * (5 * 1024 * 1024)
        large = self.client.post("/api/deployments/bulk", content=padded.encode(),
                                 headers={"content-type": "application/json"})
        self.assertEqual(large.status_code, 413, large.text[:200])
        broken = self.client.post("/api/deployments/bulk", content=b'{"action": "restart",',
                                  headers={"content-type": "application/json"})
        self.assertEqual(broken.status_code, 400)

    def test_moving_a_deployment_into_production_needs_a_change_request(self):
        self.protect_production()
        dev = self.deploy(environment="dev")
        moved = self.client.put(f"/api/deployments/{dev['id']}/configuration",
                                json={"environment": "production", "redeploy": True})
        self.assertEqual(moved.status_code, 428, moved.text)
        record = next(item for item in main.read_json(main.DEPLOYMENTS_FILE, []) if item["id"] == dev["id"])
        self.assertEqual(record["environment"], "dev")
        # Changes inside DEV stay direct.
        self.ok(self.client.put(f"/api/deployments/{dev['id']}/configuration", json={"redeploy": True}))

    def test_secret_rotation_with_restart_is_guarded(self):
        production = self.protect_production()
        rotated = self.client.post("/api/governance/secrets/rotate", json={
            "key": "DB_PASSWORD", "value": "new", "deploymentIds": [production["id"]], "restart": True, "reason": "x"})
        self.assertEqual(rotated.status_code, 428, rotated.text)
        override = self.client.post("/api/governance/secrets/rotate", json={
            "key": "DB_PASSWORD", "value": "new", "deploymentIds": [production["id"]], "restart": False, "reason": "x"},
            headers={"x-mina-change-override": "INC-42 emergency rotation"})
        self.assertNotEqual(override.status_code, 428, override.text)


if __name__ == "__main__":
    unittest.main()
