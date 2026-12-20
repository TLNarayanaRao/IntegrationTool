"""Team quotas, credential activity and revocation, lockout release, security posture
and configuration export/import without secret values."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from administrator.app import governance, main
from administrator.tests import test_administrator as base

TECH = main.TECHNOLOGY_TEAM_ID


class PlatformGovernanceTests(unittest.TestCase):
    setUp = base.AdministratorTests.setUp
    tearDown = base.AdministratorTests.tearDown
    upload = base.AdministratorTests.upload

    def deploy(self, instances=1):
        return self.client.post("/api/deployments", json={"packageId": "orders:1.2.3", "environment": "dev", "instances": instances,
                                                          "secrets": {"DB_PASSWORD": "fixture"}})

    def test_team_quotas_are_enforced(self):
        self.assertEqual(self.upload().status_code, 200)
        quota = self.client.put(f"/api/governance/quotas/{TECH}", json={"maxDeployments": 1, "maxInstances": 2, "maxPackages": 1})
        self.assertEqual(quota.status_code, 200, quota.text)
        first = self.deploy(2)
        self.assertEqual(first.status_code, 200, first.text)
        second = self.deploy()
        self.assertEqual(second.status_code, 409)
        self.assertIn("quota", second.json()["detail"])
        scaled = self.client.put(f"/api/deployments/{first.json()['id']}/configuration", json={"instances": 3, "redeploy": False})
        self.assertEqual(scaled.status_code, 409, scaled.text)
        smaller = self.client.put(f"/api/deployments/{first.json()['id']}/configuration", json={"instances": 1, "redeploy": False})
        self.assertEqual(smaller.status_code, 200, smaller.text)
        package = self.upload(base.package_bytes(version="2.0.0"))
        self.assertEqual(package.status_code, 409)
        usage = next(row for row in self.client.get("/api/governance/quotas").json() if row["teamId"] == TECH)
        self.assertEqual(usage["usage"], {"deployments": 1, "instances": 1, "packages": 1})
        self.assertEqual(self.client.put(f"/api/governance/quotas/{TECH}", json={}).json()["limits"], {})
        self.assertEqual(self.deploy().status_code, 200)
        self.assertEqual(self.client.put("/api/governance/quotas/missing", json={}).status_code, 404)

    def test_credential_activity_revoke_and_lockout_release(self):
        created = self.client.post("/api/governance/service-accounts", json={"name": "monitor", "scopes": ["read"]}).json()
        self.assertEqual(self.client.get("/api/deployments", headers={"X-Control-Plane-Key": created["token"]}).status_code, 200)
        listing = self.client.get("/api/governance/credentials").json()
        rows = {row["credentialId"]: row for row in listing["credentials"]}
        self.assertGreater(rows["admin-key"]["requests"], 0)
        account = rows[f"service-account:{created['account']['id']}"]
        self.assertEqual(account["requests"], 1)
        self.assertEqual(account["lastAddress"], "127.0.0.1")
        self.assertNotIn(created["token"], json.dumps(listing))
        revoked = self.client.post("/api/governance/credentials/revoke", json={"credentialId": account["credentialId"]})
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertEqual(self.client.get("/api/deployments", headers={"X-Control-Plane-Key": created["token"]}).status_code, 401)
        self.assertEqual(self.client.post("/api/governance/credentials/revoke", json={"credentialId": "admin-key"}).status_code, 422)
        governance.flush_activity()
        self.assertTrue((main.DATA_DIR / "production" / governance.ACTIVITY_FILE).exists())
        main.FAILED_AUTH["203.0.113.9"] = {"a": 1e12}
        try:
            locked = self.client.get("/api/governance/credentials").json()["lockouts"]
            self.assertIn("203.0.113.9", [row["address"] for row in locked])
            self.assertEqual(self.client.delete("/api/governance/lockouts", params={"address": "203.0.113.9"}).status_code, 200)
            self.assertNotIn("203.0.113.9", main.FAILED_AUTH)
            self.assertEqual(self.client.delete("/api/governance/lockouts", params={"address": "203.0.113.9"}).status_code, 404)
        finally:
            main.FAILED_AUTH.pop("203.0.113.9", None)
            main.FAILED_AUTH.pop("127.0.0.1", None)  # the revoked token above counted as a failed sign-in

    def test_team_token_revocation_from_credentials(self):
        main.write_json(main.TOKENS_FILE, [{"id": "t1", "teamId": TECH, "name": "old", "tokenHash": "x", "status": "ACTIVE"}])
        revoked = self.client.post("/api/governance/credentials/revoke", json={"credentialId": "team-token:t1"})
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertEqual(main.read_json(main.TOKENS_FILE, [])[0]["status"], "REVOKED")

    def test_security_posture(self):
        main.write_json(main.TOKENS_FILE, [{"id": "t1", "teamId": TECH, "name": "endless", "tokenHash": "x", "status": "ACTIVE"}])
        result = self.client.get("/api/governance/posture")
        self.assertEqual(result.status_code, 200, result.text)
        checks = {row["id"]: row for row in result.json()["checks"]}
        self.assertEqual(checks["admin-key"]["status"], "warning")  # the test key is short
        self.assertEqual(checks["token-expiry"]["status"], "warning")
        self.assertEqual(checks["audit-ledger"]["status"], "ok")
        with patch.object(main, "API_KEY", "k" * 40):
            self.client.headers["X-Admin-Key"] = "k" * 40
            checks = {row["id"]: row for row in self.client.get("/api/governance/posture").json()["checks"]}
            self.assertEqual(checks["admin-key"]["status"], "ok")

    def test_configuration_export_and_import(self):
        resource = self.client.post("/api/resources", json={"name": "Vault", "type": "secret-provider",
                                                            "configuration": {"url": "https://vault.example", "token": "s.very-secret"}})
        self.assertEqual(resource.status_code, 200, resource.text)
        principal = self.client.post("/api/access/principals", json={"name": "Ops", "type": "user",
                                                                     "permissions": [{"role": "Application Viewer", "scope": "control-plane", "resourceId": "*"}]})
        self.assertEqual(principal.status_code, 200, principal.text)
        self.client.put(f"/api/governance/quotas/{TECH}", json={"maxDeployments": 5})
        self.client.post("/api/governance/service-accounts", json={"name": "ci", "scopes": ["deploy"]})
        exported = self.client.get("/api/governance/config/export")
        self.assertEqual(exported.status_code, 200)
        text = exported.text
        for forbidden in ("s.very-secret", "tokenHash", "agentKeyHash"):
            self.assertNotIn(forbidden, text)
        document = exported.json()
        self.assertEqual(document["sections"]["resources"][0]["redactedFields"], ["token"])
        # Import into a fresh Control Plane data folder.
        self.tearDown()
        self.setUp()
        plan = self.client.post("/api/governance/config/import", json={"document": document, "dryRun": True})
        self.assertEqual(plan.status_code, 200, plan.text)
        actions = {section: [row["action"] for row in rows] for section, rows in plan.json()["plan"].items()}
        self.assertIn("create", actions["principals"])
        self.assertEqual(actions["resources"], ["create"])
        self.assertEqual(actions["serviceAccounts"], ["skip"])
        self.assertNotIn("Ops", [row.get("name") for row in main.read_json(main.PRINCIPALS_FILE, [])])  # dry run changes nothing
        applied = self.client.post("/api/governance/config/import", json={"document": document, "dryRun": False})
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertTrue(all(row["result"] == "applied" for row in applied.json()["results"]), applied.text)
        self.assertIn("Ops", [row.get("name") for row in main.read_json(main.PRINCIPALS_FILE, [])])
        self.assertNotIn("token", main.read_json(main.RESOURCES_FILE, [])[0]["configuration"])
        self.assertEqual(governance.quotas()[TECH], {"maxDeployments": 5})
        again = self.client.post("/api/governance/config/import", json={"document": document, "dryRun": True}).json()
        self.assertEqual(again["totals"]["create"], 0)
        self.assertEqual(self.client.post("/api/governance/config/import", json={"document": {"format": "x"}}).status_code, 422)

    def test_delivery_team_sees_only_its_quota_and_cannot_manage_governance(self):
        self.client.post("/api/data-planes", json={"id": "remote", "name": "Remote", "type": "agent", "namespaces": ["team-a"]})
        self.client.post("/api/capabilities", json={"name": "Runtime", "type": "integration-runtime", "dataPlaneId": "remote", "namespace": "team-a"})
        team = self.client.post("/api/teams", json={"id": "delivery-a", "name": "Delivery A",
                                                    "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "team-a"}],
                                                    "initialAccessKey": {"name": "First key"}})
        self.assertEqual(team.status_code, 200, team.text)
        headers = {"X-Control-Plane-Key": team.json()["initialAccessKey"]["token"]}
        quotas = self.client.get("/api/governance/quotas", headers=headers).json()
        self.assertEqual([row["teamId"] for row in quotas], ["delivery-a"])
        for method, path in (("get", "/api/governance/service-accounts"), ("get", "/api/governance/posture"),
                             ("get", "/api/governance/credentials"), ("get", "/api/governance/config/export")):
            self.assertEqual(getattr(self.client, method)(path, headers=headers).status_code, 403, path)
        self.assertEqual(self.client.put("/api/governance/quotas/delivery-a", headers=headers, json={}).status_code, 403)
        self.assertEqual(self.client.get("/api/governance/secrets", headers=headers).json()["secrets"], [])
        rows = {row["credentialId"]: row for row in self.client.get("/api/governance/credentials").json()["credentials"]}
        self.assertEqual(rows[f"team-token:{team.json()['initialAccessKey']['id']}"]["requests"], 7)


if __name__ == "__main__":
    unittest.main()
