"""R20 Control Plane: version matrix, find a setting, and the regression fixes of this round."""
import json
import unittest

from administrator.app import main, prod_common as pc
from administrator.tests import test_r18_operations_desk as r18

URL = "/api/operations"


class FleetLookupTests(r18.DeskTestCase):
    def set_profile(self, deployment, values):
        package = next(value for value in main.package_inventory() if value["packageId"] == deployment["packageId"])
        path = main.stored_package_path(package) / "environments" / f"{deployment['environment']}.json"
        path.write_text(json.dumps(values), encoding="utf-8")

    def find(self, text, headers=None, **extra):
        return self.client.get(f"{URL}/settings", params={"q": text, **extra}, headers=headers or {})

    def test_the_matrix_shows_what_waits_for_promotion(self):
        self.remote_plane()
        for version in ("1.2.3", "1.10.0", "2.0.0"):
            self.upload(version)
        self.deploy("1.10.0", "dev")
        self.deploy("1.2.3", "production")
        body = self.ok(self.client.get(f"{URL}/versions"))
        self.assertEqual(body["environments"], ["dev", "production"])
        row = body["applications"][0]
        self.assertEqual((row["latest"], row["latestDeployed"]), ("2.0.0", False))
        self.assertIsNone(row["environments"]["dev"]["behind"])
        self.assertEqual(row["environments"]["production"]["behind"], "1.10.0")
        self.assertEqual(row["environments"]["dev"]["versions"], [{"version": "1.10.0", "deployments": 1, "running": 1}])
        self.deploy("1.2.3", "dev")
        self.assertTrue(self.ok(self.client.get(f"{URL}/versions"))["applications"][0]["environments"]["dev"]["mixed"])

    def test_a_setting_is_found_without_showing_secrets(self):
        self.set_profile(self.app(), [
            {"key": "orders.url", "value": "jdbc:db://app:Hidden1@db01.test/orders?password=Hidden2", "data_type": "string"},
            {"key": "partner.token", "value": "Hidden3", "data_type": "string"},
            {"key": "DB_PASSWORD", "value": "", "data_type": "password"},
            {"key": "google", "value": '{"private_key":"Hidden4"}', "data_type": "json"},
            {"key": "retries", "value": 25, "data_type": "integer"}])
        row = self.ok(self.find("DB01"))["results"][0]
        self.assertEqual((row["key"], row["value"], row["deployments"]), ("orders.url", "jdbc:db://***@db01.test/orders?password=***", 1))
        for word in ("Hidden1", "Hidden2", "Hidden3", "Hidden4"):
            self.assertEqual(self.ok(self.find(word))["total"], 0, word)
        for word in ("partner.token", "google", "DB_PASSWORD"):
            body = self.ok(self.find(word))
            self.assertEqual([(row["key"], row["secret"], row["value"]) for row in body["results"]], [(word, True, None)])
        self.assertEqual(self.ok(self.find("retries 25"))["total"], 1)
        self.assertEqual(self.ok(self.find("db01", environment="production"))["total"], 0)
        self.assertEqual(self.find(" a ").status_code, 422)

    def test_a_team_sees_its_own_applications_and_only_with_access_to_environments(self):
        self.set_profile(self.app(), [{"key": "host", "value": "db01.test", "data_type": "string"}])
        team = self.team()
        self.assertEqual(self.ok(self.client.get(f"{URL}/versions", headers=team))["applications"], [])
        self.assertEqual(self.ok(self.find("db01", team))["total"], 0)
        self.upload(headers=team)
        own = self.ok(self.client.post("/api/deployments", headers=team, json={
            "packageId": "orders:1.2.3", "environment": "dev", "dataPlaneId": "remote", "namespace": "team-a", "secrets": {"DB_PASSWORD": "p"}}))
        package = next(value for value in main.package_inventory() if value["teamId"] == "delivery-a")
        (main.stored_package_path(package) / "environments" / "dev.json").write_text(
            json.dumps([{"key": "host", "value": "db02.test", "data_type": "string"}]), encoding="utf-8")
        self.assertEqual(self.ok(self.find("db0", team))["results"][0]["value"], "db02.test")
        self.assertEqual(len(self.ok(self.find("db0"))["results"]), 2)
        self.assertEqual(own["teamId"], "delivery-a")
        teams = main.read_json(main.TEAMS_FILE, [])
        next(value for value in teams if value["id"] == "delivery-a")["sections"] = {"environments": "none"}
        main.write_json(main.TEAMS_FILE, teams)
        self.assertEqual(self.find("db0", team).status_code, 403)
        self.assertEqual(len(self.ok(self.client.get(f"{URL}/versions", headers=team))["applications"]), 1)


class RegressionTests(r18.DeskTestCase):
    def test_a_wrong_deployment_list_is_refused_not_a_crash(self):
        for path, body in (("/api/governance/secrets/rotate", {"deploymentIds": 5, "values": {"A": "b"}}),
                           ("/api/production/rollouts", {"deploymentIds": 5, "packageId": "orders:1.2.3"})):
            self.assertIn(self.client.post(path, json=body).status_code, range(400, 500), path)

    def test_odd_file_names_are_not_found(self):
        for name in ("a:b", "x|y", "con"):
            self.assertEqual(self.client.get(f"/{name}").status_code, 404, name)

    def test_large_answers_are_compressed_and_unchanged(self):
        packed = self.client.get("/openapi.json", headers={"Accept-Encoding": "gzip"})
        plain = self.client.get("/openapi.json", headers={"Accept-Encoding": "identity"})
        self.assertEqual(packed.headers.get("content-encoding"), "gzip")
        self.assertNotIn("content-encoding", plain.headers)
        self.assertEqual(packed.json(), plain.json())

    def test_a_batch_reads_once_and_sees_its_own_writes(self):
        reads = []
        with pc.batch():
            self.assertEqual([pc.once("k", lambda: reads.append(1) or 7) for _ in range(3)], [7, 7, 7])
            pc.save("r20.json", [1])
            self.assertEqual(pc.load("r20.json", []), [1])
            pc.save("r20.json", [1, 2])
            self.assertEqual(pc.load("r20.json", []), [1, 2])
        self.assertEqual(len(reads), 1)
        pc.once("k", lambda: reads.append(1))
        self.assertEqual(len(reads), 2)

    def test_a_deleted_package_is_not_served_from_the_path_cache(self):
        self.upload()
        self.assertEqual(self.client.get("/api/packages/orders/1.2.3").status_code, 200)
        self.assertEqual(self.client.delete("/api/packages/orders/1.2.3").status_code, 200)
        self.assertEqual(self.client.get("/api/packages/orders/1.2.3").status_code, 404)


if __name__ == "__main__":
    unittest.main()
