"""Editing an environment profile keeps secret-named text properties as required secrets.

Studio's package export blanks text properties named like a credential (for example
``crmApiToken``) and lists them as required deployment secrets. Saving the profile in
the Control Plane used to recompute the list from ``password`` properties only, so the
token silently stopped being required and the worker started without it.
"""
import unittest

from administrator.app import main
from administrator.tests import test_administrator as base


class ProfileSecretKeyRuleTests(unittest.TestCase):
    def test_rule(self):
        values = [
            {"key": "DB_PASSWORD", "value": "", "data_type": "password"},
            {"key": "crmApiToken", "value": "", "data_type": "string"},
            {"key": "legacyClientSecret", "value": "kept-from-an-older-profile", "data_type": "string"},
            {"key": "oauth.tokenUrl", "value": "", "data_type": "string"},
            {"key": "region", "value": "", "data_type": "string"},
            {"key": "apiKeyCount", "value": "", "data_type": "integer"},
        ]
        self.assertEqual(main.profile_secret_keys(values), ["DB_PASSWORD", "crmApiToken"])


class ProfileSecretKeyApiTests(unittest.TestCase):
    setUp = base.AdministratorTests.setUp
    tearDown = base.AdministratorTests.tearDown
    upload = base.AdministratorTests.upload

    def test_profile_edit_keeps_secret_named_text_property_required(self):
        self.assertEqual(self.upload().status_code, 200)
        profile = [{"key": "orders.batchSize", "value": 25, "data_type": "integer"},
                   {"key": "DB_PASSWORD", "value": "", "data_type": "password"},
                   {"key": "crmApiToken", "value": "", "data_type": "string"}]
        updated = self.client.put("/api/packages/orders/1.2.3/environments/dev", json={"values": profile})
        self.assertEqual(updated.status_code, 200, updated.text)
        package = next(item for item in main.package_inventory() if item.get("packageId") == "orders:1.2.3")
        self.assertEqual(package["secretKeysByEnvironment"]["dev"], ["DB_PASSWORD", "crmApiToken"])
        missing = self.client.post("/api/deployments", json={"packageId": "orders:1.2.3", "environment": "dev",
                                                             "machine": "localhost", "secrets": {"DB_PASSWORD": "x"}})
        self.assertGreaterEqual(missing.status_code, 400, missing.text)
        self.assertIn("crmApiToken", missing.text)


if __name__ == "__main__":
    unittest.main()
