"""Secrets that only the next version needs, and settings of Engine Python packages.

State lives in a temporary data folder; agents are simulated with HTTP calls to the test client."""
import io
import json
import unittest
import zipfile
from unittest.mock import patch

from administrator.app import insight_topology, main, release_insight, runtime_commands
from administrator.tests.test_r12_observe_insight import InsightTestCase
from administrator.tests.test_r16_delivery import DeliveryTestCase
from administrator.tests.test_r20_cp_delivery_notify import archive

NEW = "new-token-value-🌹"


def named(body, **changes):
    """The same archive with changed manifest entries."""
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(body)) as source, zipfile.ZipFile(output, "w") as target:
        for name in source.namelist():
            content = source.read(name)
            if name == "manifest.json":
                content = json.dumps({**json.loads(content), **changes})
            target.writestr(name, content)
    return output.getvalue()


class SecretsForTheNextVersionTests(DeliveryTestCase):
    def setUp(self):
        super().setUp()
        self.remote_plane()
        self.put_package(archive("1.2.3"))
        self.item = self.deploy()
        self.url = f"/api/deployments/{self.item['id']}"

    def put_package(self, body, **query):
        return self.ok(self.client.post("/api/packages", params=query, files={"file": ("orders.mpkg", body, "application/zip")}))

    def store(self, headers=None, **values):
        return self.client.put(f"{self.url}/secrets", json={"values": values}, headers=headers or {})

    def from_agent(self):
        record, = self.ok(self.client.get("/api/data-planes/remote/agent/deployments", headers=self.agent))
        single = main.agent_deployment_record("remote", self.item["id"])  # what the bootstrap of a pod gets
        self.assertEqual(single["secrets"], record["secrets"])
        return record

    def test_an_upgrade_that_needs_a_new_secret_can_be_released(self):
        self.put_package(archive("1.2.4", secrets=("DB_PASSWORD", "NEW_TOKEN")))
        self.pipeline(self.stage("production", "production", 1))  # dev is not a stage: direct rollout
        refused = self.client.post("/api/releases", json={"packageId": "orders:1.2.4", "environment": "dev", "strategy": "all-at-once", "bakeSeconds": 0})
        self.assertTrue(refused.status_code >= 400 or refused.json()["status"] != "SUCCEEDED", refused.text)
        self.assertIn("NEW_TOKEN", refused.text)
        answer = self.ok(self.store(NEW_TOKEN=NEW))
        self.assertEqual((answer["updated"], answer["forOtherVersions"]), (["NEW_TOKEN"], ["NEW_TOKEN"]))
        created = self.release()
        self.finish_rollout([self.item["id"]])
        self.assertEqual(self.get_release(created["id"])["status"], "SUCCEEDED")
        self.assertEqual(self.from_agent()["secrets"]["NEW_TOKEN"], NEW)
        detail = self.ok(self.client.get(self.url))
        self.assertIn({"name": "NEW_TOKEN", "configured": True}, detail["secrets"])
        self.assertEqual(detail["secretsForOtherVersions"], [])

    def test_the_running_version_notices_nothing(self):
        self.put_package(archive("1.2.4", secrets=("DB_PASSWORD", "NEW_TOKEN")))
        before = self.from_agent()
        self.ok(self.store(NEW_TOKEN=NEW))
        after = self.from_agent()
        for key in ("secrets", "packageRevision", "runtimeGeneration", "state", "environment"):
            self.assertEqual(after.get(key), before.get(key), key)
        self.assertFalse(self.stored(self.item["id"]).get("configurationPending"))
        self.assertNotIn("NEW_TOKEN", runtime_commands.local_environment(self.stored(self.item["id"])))
        self.assertEqual(main.deployment_secret_values(self.item["id"])["NEW_TOKEN"], NEW)

    def test_it_is_not_shown_as_used_and_the_value_is_nowhere(self):
        self.put_package(archive("1.2.4", secrets=("DB_PASSWORD", "NEW_TOKEN")))
        saved = self.store(NEW_TOKEN=NEW)
        detail = self.client.get(self.url)
        self.assertEqual([row["name"] for row in detail.json()["secrets"]], ["DB_PASSWORD"])
        self.assertEqual(detail.json()["secretsForOtherVersions"], ["NEW_TOKEN"])
        inventory = self.client.get("/api/governance/secrets")
        group = next(row for row in inventory.json()["secrets"] if row["key"] == "NEW_TOKEN")
        self.assertEqual((group["deployments"][0]["required"], group["deployments"][0]["configured"], group["missing"]), (False, True, 0))
        audit = main.AUDIT_FILE.read_text(encoding="utf-8")
        self.assertIn("for another version: NEW_TOKEN", audit)
        for text in (saved.text, detail.text, inventory.text, audit, main.REVISIONS_FILE.read_text(encoding="utf-8"),
                     main.DEPLOYMENTS_FILE.read_text(encoding="utf-8"), main.SECRETS_FILE.read_text(encoding="utf-8")):
            self.assertNotIn("new-token-value", text)

    def test_unknown_names_are_still_refused_and_nothing_is_stored(self):
        self.put_package(archive("1.2.4", secrets=("DB_PASSWORD", "NEW_TOKEN")))
        response = self.store(NEW_TOKEN=NEW, TYPO="x")
        self.assertEqual(response.status_code, 400)
        self.assertIn("TYPO", response.text)
        self.assertNotIn("NEW_TOKEN", response.text)
        self.assertEqual(set(main.deployment_secret_values(self.item["id"])), {"DB_PASSWORD"})

    def test_only_versions_of_the_same_application_count(self):
        body = archive("9.0.0", secrets=("DB_PASSWORD", "NEW_TOKEN"))
        self.put_package(named(body, artifact="billing", applicationId="billing", applicationName="Billing"))
        self.put_package(named(body, applicationId="somebody-else"))
        self.put_package(named(archive("9.0.1", secrets=("NEW_TOKEN",)), target="cloud"))
        self.assertEqual(self.store(NEW_TOKEN=NEW).status_code, 400)

    def test_only_the_environment_of_the_deployment_counts(self):
        self.put_package(named(archive("1.2.4"), secretKeysByEnvironment={"dev": ["DB_PASSWORD"], "production": ["DB_PASSWORD", "NEW_TOKEN"]}))
        self.put_package(named(archive("1.2.5"), environments=["production"], secretKeys=["NEW_TOKEN"], secretKeysByEnvironment={"production": ["NEW_TOKEN"]}))
        self.assertEqual(self.store(NEW_TOKEN=NEW).status_code, 400)

    def test_a_package_of_another_team_does_not_count(self):
        self.ok(self.client.post("/api/teams", json={"id": "payments", "name": "Payments",
                                                     "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "orders"}]}))
        self.put_package(archive("1.2.4", secrets=("DB_PASSWORD", "NEW_TOKEN")), teamId="payments")
        self.assertEqual(self.store(NEW_TOKEN=NEW).status_code, 400)

    def test_permissions_and_a_running_rollout_still_stop_it(self):
        self.put_package(archive("1.2.4", secrets=("DB_PASSWORD", "NEW_TOKEN")))
        team = self.ok(self.client.post("/api/teams", json={"id": "payments", "name": "Payments", "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "orders"}],
                                                            "initialAccessKey": {"name": "ci", "roles": ["Application Manager"]}}))
        other = {"X-Admin-Key": team["initialAccessKey"]["token"]}
        self.assertIn(self.store(headers=other, NEW_TOKEN=NEW).status_code, (403, 404))
        with patch.object(main, "rollout_active", return_value=True):
            self.assertEqual(self.store(NEW_TOKEN=NEW).status_code, 409)
        self.window(freezeChanges=True)
        self.assertEqual(self.store(NEW_TOKEN=NEW).status_code, 423)
        self.assertEqual(set(main.deployment_secret_values(self.item["id"])), {"DB_PASSWORD"})

    def test_a_changed_secret_of_the_running_version_still_waits_for_a_redeploy(self):
        self.put_package(archive("1.2.4", secrets=("DB_PASSWORD", "NEW_TOKEN")))
        answer = self.ok(self.store(DB_PASSWORD="changed", NEW_TOKEN=NEW))
        self.assertEqual((answer["updated"], answer["forOtherVersions"]), (["DB_PASSWORD", "NEW_TOKEN"], ["NEW_TOKEN"]))
        self.assertTrue(self.stored(self.item["id"])["configurationPending"])
        self.assertEqual(self.from_agent()["secrets"], {"DB_PASSWORD": "changed"})
        plain = self.ok(self.store(DB_PASSWORD="again"))
        self.assertNotIn("forOtherVersions", plain)
        self.assertEqual(self.ok(self.client.get(self.url))["secretsForOtherVersions"], ["NEW_TOKEN"])

    def test_going_back_to_the_old_version_takes_the_secret_away_from_the_worker_again(self):
        self.put_package(archive("1.2.4", secrets=("DB_PASSWORD", "NEW_TOKEN")))
        self.ok(self.store(NEW_TOKEN=NEW))
        item = self.stored(self.item["id"])
        self.assertEqual(set(main.worker_secret_values({**item, "requiredSecrets": ["DB_PASSWORD", "NEW_TOKEN"]})), {"DB_PASSWORD", "NEW_TOKEN"})
        self.assertEqual(set(main.worker_secret_values(item)), {"DB_PASSWORD"})
        self.assertEqual(set(main.worker_secret_values({**item, "heldSecrets": None})), {"DB_PASSWORD", "NEW_TOKEN"})


def project(**environments):
    """application/project.py as Studio's Python export writes it."""
    profiles = ",\n        ".join(f"{name!r}: [" + ", ".join(
        f"EnvironmentProperty(\n            key={key!r},\n            value={value!r},\n            data_type={kind!r},\n        )" for key, value, kind in rows) + "]"
        for name, rows in environments.items())
    return ("from .engine.models import EnvironmentProperty, Project\nraise SystemExit('package code must never run')\n\n"
            f"def build_project() -> Project:\n    return Project(\n        id='p',\n        properties={{ {profiles} }},\n        tasks=[],\n    )\n")


class PythonPackageSettingsTests(InsightTestCase):
    def engine(self, artifact, **environments):
        """A package with its properties only in application/project.py."""
        self.package(artifact, project_py=project(**environments))
        (main.PACKAGES_DIR / artifact / "1.0.0" / "environments" / "dev.json").unlink()
        packages = main.read_json(main.PACKAGES_FILE, [])
        packages[-1]["environments"] = list(environments)
        main.write_json(main.PACKAGES_FILE, packages)
        insight_topology.clear_cache()

    def profile(self, artifact, environment="dev"):
        return self.client.get(f"/api/packages/{artifact}/1.0.0/environments/{environment}")

    def test_the_environment_comparison_shows_the_settings(self):
        self.engine("orders", dev=[("DB_HOST", "dev.db 🌹", "string"), ("HTTP_PORT", 9000, "integer"), ("DB_PASSWORD", "", "password")],
                    production=[("DB_HOST", "prod.db", "string"), ("HTTP_PORT", 9000, "integer"), ("DB_PASSWORD", "", "password"), ("ONLY", True, "boolean")])
        answer = self.ok(self.client.get("/api/change-control/compare/environments?packageId=orders:1.0.0"))
        rows = {row["key"]: row for row in answer["properties"]}
        self.assertEqual(rows["DB_HOST"]["values"]["dev"], {"value": "dev.db 🌹", "type": "string"})
        self.assertTrue(rows["DB_HOST"]["differs"])
        self.assertFalse(rows["HTTP_PORT"]["differs"])
        self.assertEqual(rows["ONLY"]["missingIn"], ["dev"])
        self.assertTrue(rows["DB_PASSWORD"]["secret"])

    def test_the_package_comparison_shows_changed_settings(self):
        self.engine("orders", dev=[("DB_HOST", "a", "string"), ("OLD", "x", "string")])
        self.engine("orders2", dev=[("DB_HOST", "b", "string"), ("NEW", "y", "string")])
        answer = self.ok(self.client.get("/api/change-control/diff/packages?from=orders:1.0.0&to=orders2:1.0.0"))
        self.assertEqual({(row["key"], row["change"], row["from"], row["to"]) for row in answer["properties"]},
                         {("DB_HOST", "changed", "a", "b"), ("OLD", "removed", "x", None), ("NEW", "added", None, "y")})

    def test_the_profile_can_be_exported_and_keeps_every_type(self):
        rows = [("TEXT", "é 漢字 👨‍👩‍👧 \"quoted\"\n", "string"), ("N", 1.5, "number"), ("J", {"a": [1, None]}, "json"), ("B", False, "boolean")]
        self.engine("orders", dev=rows)
        response = self.profile("orders")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("orders-dev.json", response.headers["content-disposition"])
        self.assertEqual([(row["key"], row["value"], row["data_type"]) for row in response.json()], rows)

    def test_password_values_are_never_returned(self):
        self.engine("orders", dev=[("DB_PASSWORD", "left-in-code", "password")], production=[("DB_PASSWORD", "other-in-code", "password")])
        self.package("stored", profile=[{"key": "DB_PASSWORD", "value": "left-in-file", "data_type": "password"}])
        for response in (self.profile("orders"), self.profile("stored"),
                         self.client.get("/api/change-control/compare/environments?packageId=orders:1.0.0"),
                         self.client.get("/api/change-control/diff/packages?from=orders:1.0.0&to=stored:1.0.0")):
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn("DB_PASSWORD" if "diff" not in str(response.url) else "from", response.text)
            self.assertNotIn("-in-", response.text)

    def test_the_code_of_a_package_is_only_read(self):
        marker = main.DATA_DIR / "ran.txt"
        self.package("evil", project_py=f"open({str(marker)!r}, 'w').write('x')\n" + project(dev=[("A", "1", "string")]).replace(
            "value='1'", "value=__import__('os').getcwd()"))
        (main.PACKAGES_DIR / "evil" / "1.0.0" / "environments" / "dev.json").unlink()
        self.assertEqual(self.profile("evil").json(), [{"key": "A", "value": None, "data_type": "string"}])
        self.assertFalse(marker.exists())

    def test_a_stored_profile_file_still_counts_alone(self):
        self.package("both", profile=[{"key": "A", "value": "file", "data_type": "string"}], project_py=project(dev=[("A", "code", "string"), ("B", "code", "string")]))
        self.assertEqual(self.profile("both").json(), [{"key": "A", "value": "file", "data_type": "string"}])

    def test_damaged_code_and_unknown_environments_answer_404(self):
        self.engine("orders", dev=[("A", "1", "string")])
        self.assertEqual(self.profile("orders", "nowhere").status_code, 404)
        (main.PACKAGES_DIR / "orders" / "1.0.0" / "application" / "project.py").write_text("def broken(:", encoding="utf-8")
        insight_topology.clear_cache()
        self.assertEqual(self.profile("orders").status_code, 404)
        package = next(value for value in main.package_inventory() if value["packageId"] == "orders:1.0.0")
        self.assertEqual(release_insight.profile(package, "dev"), [])

    def test_saving_says_why_the_settings_of_a_python_package_cannot_be_changed(self):
        self.engine("orders", dev=[("A", "1", "string")])
        response = self.client.put("/api/packages/orders/1.0.0/environments/dev", json={"values": [{"key": "A", "value": "2", "data_type": "string"}], "redeploy": False})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertIn("upload a new version", response.json()["detail"])
        self.assertEqual(self.profile("orders").json()[0]["value"], "1")
        self.assertNotIn("environment.update", main.AUDIT_FILE.read_text(encoding="utf-8") if main.AUDIT_FILE.exists() else "")

    def test_two_python_applications_on_one_port_are_reported(self):
        for name in ("orders", "billing"):
            self.engine(name, dev=[("HTTP_PORT", 9000, "integer")])
            self.deployment(f"id-{name}", name)
        found = self.ok(self.client.get("/api/change-control/conflicts"))
        self.assertEqual([row["port"] for row in found["portConflicts"]], [9000])


if __name__ == "__main__":
    unittest.main()