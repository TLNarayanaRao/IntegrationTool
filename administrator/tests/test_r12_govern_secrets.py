"""Secret version history, rotation across deployments, rollback; values never leave the server."""
import json
import unittest

from administrator.app import governance, main
from administrator.tests import test_administrator as base

FIRST, SECOND, SHARED = "alpha-first-value-111", "bravo-second-value-222", "charlie-shared-value-333"


class SecretVersionTests(unittest.TestCase):
    setUp = base.AdministratorTests.setUp
    tearDown = base.AdministratorTests.tearDown
    upload = base.AdministratorTests.upload

    def deploy(self, value=FIRST):
        response = self.client.post("/api/deployments", json={"packageId": "orders:1.2.3", "environment": "dev",
                                                               "secrets": {"DB_PASSWORD": value}})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def history_path(self):
        return main.DATA_DIR / "production" / governance.HISTORY_FILE

    def test_versions_rollback_and_no_value_exposure(self):
        self.assertEqual(self.upload().status_code, 200)
        item = self.deploy()
        self.assertEqual(self.client.put(f"/api/deployments/{item['id']}/secrets", json={"values": {"DB_PASSWORD": SECOND}}).status_code, 200)
        versions = self.client.get(f"/api/governance/secrets/{item['id']}/DB_PASSWORD/versions").json()["versions"]
        self.assertEqual([row["version"] for row in versions], [2, 1])
        self.assertTrue(versions[0]["current"])
        self.assertEqual(versions[0]["setBy"], "Technology Team Owner")
        self.assertNotIn("cipher", versions[0])
        inventory = self.client.get("/api/governance/secrets")
        self.assertEqual(inventory.status_code, 200)
        group = next(row for row in inventory.json()["secrets"] if row["key"] == "DB_PASSWORD")
        self.assertEqual(group["deployments"][0]["version"], 2)
        rolled = self.client.post(f"/api/governance/secrets/{item['id']}/DB_PASSWORD/rollback", json={"version": 1, "reason": "bad rotation"})
        self.assertEqual(rolled.status_code, 200, rolled.text)
        self.assertEqual(rolled.json()["currentVersion"], 3)
        self.assertEqual(main.deployment_secret_values(item["id"])["DB_PASSWORD"], FIRST)
        self.assertEqual(self.client.post(f"/api/governance/secrets/{item['id']}/DB_PASSWORD/rollback", json={"version": 9}).status_code, 404)
        for text in (inventory.text, json.dumps(versions), rolled.text, self.history_path().read_text(),
                     main.AUDIT_FILE.read_text(), (main.DATA_DIR / "production" / "audit-ledger.jsonl").read_text()):
            for secret in (FIRST, SECOND):
                self.assertNotIn(secret, text)

    def test_undeploy_removes_the_secret_history_at_once(self):
        # Found by the Linux end-to-end run: the encrypted versions of an undeployed deployment stayed on
        # disk until some other deployment's secret changed.
        self.assertEqual(self.upload().status_code, 200)
        gone, kept = self.deploy(), self.deploy(SECOND)
        for item in (gone, kept):
            self.assertEqual(self.client.put(f"/api/deployments/{item['id']}/secrets",
                                             json={"values": {"DB_PASSWORD": SHARED}}).status_code, 200)
        self.assertEqual(set(json.loads(self.history_path().read_text())), {gone["id"], kept["id"]})
        undeployed = self.client.post(f"/api/deployments/{gone['id']}/undeploy")
        self.assertEqual(undeployed.status_code, 200, undeployed.text)
        self.assertEqual(set(json.loads(self.history_path().read_text())), {kept["id"]})
        self.assertNotIn(gone["id"], json.loads(main.SECRETS_FILE.read_text()))
        self.assertEqual(self.client.delete(f"/api/deployments/{gone['id']}").status_code, 200)
        self.assertEqual(set(json.loads(self.history_path().read_text())), {kept["id"]})

    def test_rotate_across_deployments_and_restart(self):
        self.assertEqual(self.upload().status_code, 200)
        first, second = self.deploy(), self.deploy(SECOND)
        started = self.client.post(f"/api/deployments/{first['id']}/start")
        self.assertEqual(started.status_code, 200, started.text)
        group = next(row for row in self.client.get("/api/governance/secrets").json()["secrets"] if row["key"] == "DB_PASSWORD")
        self.assertEqual(group["distinctValues"], 2)
        rotated = self.client.post("/api/governance/secrets/rotate", json={
            "key": "DB_PASSWORD", "value": SHARED, "deploymentIds": [first["id"], second["id"], "missing"], "restart": True,
            "reason": "quarterly rotation"})
        self.assertEqual(rotated.status_code, 200, rotated.text)
        results = {row["deploymentId"]: row for row in rotated.json()["results"]}
        self.assertTrue(results[first["id"]]["updated"] and results[first["id"]]["restarted"])
        self.assertTrue(results[second["id"]]["updated"])
        self.assertFalse(results[second["id"]]["restarted"])  # not running
        self.assertIn("error", results["missing"])
        self.assertNotIn(SHARED, rotated.text)
        group = next(row for row in self.client.get("/api/governance/secrets").json()["secrets"] if row["key"] == "DB_PASSWORD")
        self.assertEqual(group["distinctValues"], 1)
        self.assertFalse(self.client.get(f"/api/deployments/{first['id']}").json().get("configurationPending"))
        events = [event for event in main.read_json(main.AUDIT_FILE, []) if event["action"] == "secret.rotate"]
        self.assertEqual(events[-1]["outcome"], "failure")  # one of three targets failed
        self.assertNotIn(SHARED, main.AUDIT_FILE.read_text())

    def test_value_saved_before_history_becomes_a_baseline(self):
        self.assertEqual(self.upload().status_code, 200)
        item = self.deploy()
        self.history_path().unlink()  # as on a Control Plane upgraded from a release without history
        self.assertEqual(self.client.put(f"/api/deployments/{item['id']}/secrets", json={"values": {"DB_PASSWORD": SECOND}}).status_code, 200)
        versions = self.client.get(f"/api/governance/secrets/{item['id']}/DB_PASSWORD/versions").json()["versions"]
        self.assertEqual([(row["version"], row["source"]) for row in versions], [(2, "update"), (1, "before-history")])

    def test_rotation_policy_and_missing_secrets(self):
        self.assertEqual(self.upload().status_code, 200)
        item = self.deploy()
        settings = self.client.put("/api/governance/settings", json={"secretRotationDays": 1, "secretVersionsKept": 2})
        self.assertEqual(settings.status_code, 200, settings.text)
        history = main.read_json(self.history_path(), {})
        history[item["id"]]["DB_PASSWORD"][-1]["setAt"] = "2000-01-01T00:00:00+00:00"
        main.write_json(self.history_path(), history)
        group = next(row for row in self.client.get("/api/governance/secrets").json()["secrets"] if row["key"] == "DB_PASSWORD")
        self.assertEqual(group["rotationDue"], 1)
        for value in ("v-a", "v-b", "v-c"):
            self.client.put(f"/api/deployments/{item['id']}/secrets", json={"values": {"DB_PASSWORD": value}})
        versions = self.client.get(f"/api/governance/secrets/{item['id']}/DB_PASSWORD/versions").json()["versions"]
        self.assertEqual(len(versions), 2)
        self.assertEqual(self.client.put("/api/governance/settings", json={"serviceAccountDefaultDays": 400}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
