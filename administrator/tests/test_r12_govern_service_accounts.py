"""Scoped service accounts: tokens shown once and hashed, scopes, environment scopes,
network allow-lists, expiry, rotation, revocation and the failed sign-in lockout."""
import json
import unittest
from unittest.mock import patch

from administrator.app import governance, main
from administrator.tests import test_administrator as base


class ServiceAccountTests(unittest.TestCase):
    setUp = base.AdministratorTests.setUp
    tearDown = base.AdministratorTests.tearDown
    upload = base.AdministratorTests.upload

    def account(self, **payload):
        response = self.client.post("/api/governance/service-accounts", json={"name": "ci", **payload})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        return response.json()

    def test_token_is_shown_once_and_stored_hashed(self):
        created = self.account(scopes=["read"])
        token = created["token"]
        self.assertTrue(token.startswith("mina-sa_"))
        stored = (main.DATA_DIR / "production" / governance.ACCOUNTS_FILE).read_text()
        self.assertNotIn(token, stored)
        listed = self.client.get("/api/governance/service-accounts").json()
        self.assertNotIn("tokenHash", listed[0])
        self.assertNotIn(token, json.dumps(listed))
        session = self.client.get("/api/session", headers={"X-Control-Plane-Key": token})
        self.assertEqual(session.status_code, 200, session.text)
        self.assertEqual(session.json()["scopes"], ["read"])
        self.assertEqual(session.json()["serviceAccountId"], created["account"]["id"])

    def test_read_scope_cannot_change_anything(self):
        token = self.account(scopes=["read"])["token"]
        headers = {"X-Control-Plane-Key": token}
        self.assertEqual(self.client.get("/api/deployments", headers=headers).status_code, 200)
        refused = self.client.post("/api/packages", headers=headers,
                                   files={"file": ("orders.mpkg", base.package_bytes(), "application/zip")})
        self.assertEqual(refused.status_code, 403, refused.text)
        self.assertIn("deploy", refused.json()["detail"])
        self.assertEqual(self.client.post("/api/governance/service-accounts", headers=headers, json={"name": "x"}).status_code, 403)
        events = main.read_json(main.AUDIT_FILE, [])
        self.assertTrue(any(event["action"] == "service-account.denied" and event["outcome"] == "failure" for event in events))

    def test_environment_scopes_allow_dev_and_deny_production(self):
        self.assertEqual(self.upload().status_code, 200)
        token = self.account(scopes=[], environmentScopes={"dev": ["deploy", "operate", "secrets"]})["token"]
        headers = {"X-Control-Plane-Key": token}
        dev = self.client.post("/api/deployments", headers=headers, json={"packageId": "orders:1.2.3", "environment": "dev",
                                                                         "secrets": {"DB_PASSWORD": "fixture"}})
        self.assertEqual(dev.status_code, 200, dev.text)
        production = self.client.post("/api/deployments", headers=headers, json={
            "packageId": "orders:1.2.3", "environment": "production", "secrets": {"DB_PASSWORD": "x", "API_KEY": "y"}})
        self.assertEqual(production.status_code, 403, production.text)
        self.assertIn("production", production.json()["detail"])
        admin_made = self.client.post("/api/deployments", json={"packageId": "orders:1.2.3", "environment": "production",
                                                                "secrets": {"DB_PASSWORD": "x", "API_KEY": "y"}}).json()
        self.assertEqual(self.client.put(f"/api/deployments/{admin_made['id']}/secrets", headers=headers,
                                         json={"values": {"API_KEY": "z"}}).status_code, 403)
        self.assertEqual(self.client.put(f"/api/deployments/{dev.json()['id']}/secrets", headers=headers,
                                         json={"values": {"DB_PASSWORD": "rotated"}}).status_code, 200)
        # Package upload is not environment specific: the account has no global deploy scope.
        self.assertEqual(self.client.post("/api/packages", headers=headers,
                                          files={"file": ("orders.mpkg", base.package_bytes(version="2.0.0"), "application/zip")}).status_code, 403)

    def test_documented_pipeline_account_uploads_but_deploys_only_where_listed(self):
        # LINUX_SETUP.md "Recommended setup": scopes read+deploy plus environment lines. The general
        # deploy scope covers the environment-neutral upload; deployments still follow the lines only.
        token = self.account(scopes=["read", "deploy"], environmentScopes={"dev": ["deploy", "secrets"]})["token"]
        headers = {"X-Control-Plane-Key": token}
        uploaded = self.client.post("/api/packages", headers=headers,
                                    files={"file": ("orders.mpkg", base.package_bytes(), "application/zip")})
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        dev = self.client.post("/api/deployments", headers=headers, json={"packageId": "orders:1.2.3", "environment": "dev",
                                                                         "secrets": {"DB_PASSWORD": "fixture"}})
        self.assertEqual(dev.status_code, 200, dev.text)
        production = self.client.post("/api/deployments", headers=headers, json={
            "packageId": "orders:1.2.3", "environment": "production", "secrets": {"DB_PASSWORD": "x", "API_KEY": "y"}})
        self.assertEqual(production.status_code, 403, production.text)
        self.assertIn("production", production.json()["detail"])
        release = self.client.post("/api/releases", headers=headers, json={"packageId": "orders:1.2.3", "environment": "production"})
        self.assertEqual(release.status_code, 403, release.text)

    def test_classification_and_authorization_rules(self):
        self.assertEqual(governance.classify("GET", "/api/production/backups/x.zip", {}), (["admin"], False))
        self.assertEqual(governance.classify("POST", "/api/deployments/abc/restart", {}), (["operate"], True))
        self.assertEqual(governance.classify("PUT", "/api/deployments/abc/configuration", {"secrets": {"A": "b"}}), (["deploy", "secrets"], True))
        self.assertEqual(governance.classify("POST", "/api/deployments/bulk", {"action": "undeploy"}), (["deploy"], True))
        self.assertEqual(governance.classify("POST", "/api/production/promotions/p1/approve", {}), (["approve"], True))
        self.assertEqual(governance.classify("POST", "/api/deployments/preflight", {}), (["read"], False))
        self.assertEqual(governance.classify("DELETE", "/api/teams/x", {}), (["admin"], False))
        identity = {"scopes": ["operate"], "environmentScopes": {}}
        self.assertIsNone(governance.authorize(identity, "POST", "/api/runtime-ops/schedules/x/t/pause", {}, "127.0.0.1"))
        self.assertIsNotNone(governance.authorize(identity, "POST", "/api/deployments", {"environment": "dev"}, "127.0.0.1"))
        restricted = {"scopes": [], "environmentScopes": {"test": ["operate"]}}
        self.assertIn("could not be determined", governance.authorize(restricted, "POST", "/api/runtime-ops/tick", {}, "127.0.0.1"))

    def test_network_allow_list(self):
        token = self.account(scopes=["read"], allowedNetworks=["10.0.0.0/8"])["token"]
        refused = self.client.get("/api/deployments", headers={"X-Control-Plane-Key": token})
        self.assertEqual(refused.status_code, 403)
        self.assertEqual(self.client.post("/api/governance/service-accounts", json={"name": "bad", "allowedNetworks": ["nope"]}).status_code, 422)
        loopback = self.account(scopes=["read"], allowedNetworks=["127.0.0.0/8"])["token"]
        self.assertEqual(self.client.get("/api/deployments", headers={"X-Control-Plane-Key": loopback}).status_code, 200)

    def test_rotate_revoke_expire_and_delete(self):
        created = self.account(scopes=["read"], expiresInDays=30)
        account_id, old = created["account"]["id"], created["token"]
        rotated = self.client.post(f"/api/governance/service-accounts/{account_id}/rotate", json={})
        self.assertEqual(rotated.status_code, 200, rotated.text)
        new = rotated.json()["token"]
        self.assertEqual(self.client.get("/api/deployments", headers={"X-Control-Plane-Key": old}).status_code, 401)
        self.assertEqual(self.client.get("/api/deployments", headers={"X-Control-Plane-Key": new}).status_code, 200)
        self.assertEqual(self.client.delete(f"/api/governance/service-accounts/{account_id}").status_code, 409)
        self.assertEqual(self.client.post(f"/api/governance/service-accounts/{account_id}/revoke").status_code, 200)
        self.assertEqual(self.client.get("/api/deployments", headers={"X-Control-Plane-Key": new}).status_code, 401)
        self.assertEqual(self.client.delete(f"/api/governance/service-accounts/{account_id}").status_code, 200)
        expiring = self.account(scopes=["read"])
        values = main.read_json(main.DATA_DIR / "production" / governance.ACCOUNTS_FILE, [])
        values[0]["expiresAt"] = "2000-01-01T00:00:00+00:00"
        main.write_json(main.DATA_DIR / "production" / governance.ACCOUNTS_FILE, values)
        self.assertEqual(self.client.get("/api/deployments", headers={"X-Control-Plane-Key": expiring["token"]}).status_code, 401)
        self.assertEqual(self.client.get("/api/governance/service-accounts").json()[0]["status"], "EXPIRED")

    def test_lifetime_and_scope_validation(self):
        self.assertEqual(self.client.post("/api/governance/service-accounts", json={"name": "x", "expiresInDays": 900}).status_code, 422)
        self.assertEqual(self.client.post("/api/governance/service-accounts", json={"name": "x", "scopes": ["root"]}).status_code, 422)
        self.assertEqual(self.client.post("/api/governance/service-accounts",
                                          json={"name": "x", "environmentScopes": {"prod": ["admin"]}}).status_code, 422)
        self.assertEqual(self.client.post("/api/governance/service-accounts", json={"name": "x", "teamId": "missing"}).status_code, 404)

    def test_locked_address_gets_429_even_with_a_valid_service_account(self):
        token = self.account(scopes=["read"])["token"]
        with patch.object(main, "FAILED_AUTH_LIMIT", 2):
            main.FAILED_AUTH.clear()
            try:
                for guess in ("mina-sa_wrong-1", "mina-sa_wrong-2"):
                    self.assertEqual(self.client.get("/api/deployments", headers={"X-Control-Plane-Key": guess}).status_code, 401)
                self.assertEqual(self.client.get("/api/deployments", headers={"X-Control-Plane-Key": token}).status_code, 429)
                lockouts = self.client.get("/api/governance/credentials")
                # The admin key is refused too while the address is locked: inspect the throttle state directly.
                self.assertEqual(lockouts.status_code, 429)
                self.assertTrue(governance.lockouts()[0]["locked"])
            finally:
                main.FAILED_AUTH.clear()


if __name__ == "__main__":
    unittest.main()
