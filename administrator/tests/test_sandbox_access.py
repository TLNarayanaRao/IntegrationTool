"""Sandbox deployments without sign-in, and HTTP Basic sign-in for pipelines."""
import base64
import io
import json
import unittest
import zipfile
from unittest.mock import patch

from fastapi.testclient import TestClient

from administrator.app import main, sandbox_access
from administrator.tests import test_production_runtime as base

HEADERS = {"X-MINA-Sandbox": "1"}


def package(version="1.0.0-sandbox.1", environments=("sandbox",), application="orders", secrets=("DB_PASSWORD",)):
    manifest = {"format": "mina-deployment", "formatVersion": 1, "artifact": application, "version": version,
                "applicationName": application.title(), "applicationId": application, "target": "on-prem",
                "environments": list(environments), "secretKeysByEnvironment": {name: list(secrets) for name in environments},
                "starterTaskIds": ["main"], "includedTaskIds": ["main"]}
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("application/project.json", json.dumps({"id": application, "properties": {}}))
        archive.writestr("application/tasks/main.json", json.dumps({"id": "main", "name": "Main", "kind": "starter", "activities": []}))
    return output.getvalue()


class SandboxCase(unittest.TestCase):
    setUp_base = base.ProductionTestCase.setUp
    tearDown_base = base.ProductionTestCase.tearDown
    ok = base.ProductionTestCase.ok

    def setUp(self):
        self.setUp_base()
        self.ok(self.client.post("/api/data-planes", json={"id": "box", "name": "Sandbox server", "type": "agent", "namespaces": ["default"]}))
        # A Studio on the private network: no credential at all.
        self.studio = TestClient(main.app, base_url="http://control.example", client=("10.1.2.3", 50001))

    def tearDown(self):
        self.tearDown_base()

    def turn_on(self, **change):
        return self.client.put("/api/sandbox-access", json={"enabled": True, "dataPlaneId": "box", **change})

    def deploy(self, body=None, headers=HEADERS, client=None, **options):
        options = {"secrets": {"DB_PASSWORD": "example-only"}, **options}
        return (client or self.studio).post("/api/sandbox/deployments", headers=headers, files={"file": ("orders.mpkg", body or package())},
                                            data={"options": json.dumps(options)})


class SandboxAccessTests(SandboxCase):
    def test_it_is_off_until_the_admin_turns_it_on(self):
        self.assertFalse(self.ok(self.studio.get("/api/sandbox"))["enabled"])
        self.assertEqual(self.deploy().status_code, 403)
        self.assertEqual(self.studio.get("/api/sandbox/deployments").status_code, 403)
        self.assertEqual(self.studio.get("/api/sandbox-access").status_code, 401)
        self.assertEqual(self.studio.put("/api/sandbox-access", json={"enabled": True, "dataPlaneId": "box"}).status_code, 401)

    def test_turning_it_on_prepares_the_space(self):
        view = self.ok(self.turn_on())
        self.assertEqual((view["problem"], view["namespace"]), ("", "sandbox"))
        plane = self.ok(self.client.get("/api/data-planes/box"))
        self.assertEqual(plane["namespaces"], ["default", "sandbox"])
        self.assertEqual([item["namespace"] for item in plane["capabilities"]], ["sandbox"])
        self.ok(self.turn_on(name="Play area"))  # saving again adds nothing twice
        self.assertEqual(len(self.ok(self.client.get("/api/data-planes/box"))["capabilities"]), 1)
        info = self.ok(self.studio.get("/api/sandbox"))
        self.assertEqual((info["name"], info["dataPlaneName"], info["target"]), ("Play area", "Sandbox server", "on-prem"))

    def test_deploy_start_and_replace_without_a_credential(self):
        self.ok(self.turn_on())
        first = self.ok(self.deploy())
        self.assertEqual((first["deployment"]["state"], first["deployment"]["environment"], first["replaced"]), ("RUNNING", "sandbox", 0))
        self.assertNotIn("example-only", json.dumps(first))
        second = self.ok(self.deploy(package("1.0.0-sandbox.2")))
        self.assertEqual((second["replaced"], second["deployment"]["application"]), (1, first["deployment"]["application"]))
        rows = self.ok(self.studio.get("/api/sandbox/deployments"))
        self.assertEqual([row["id"] for row in rows], [second["deployment"]["id"]])
        self.assertEqual([item["version"] for item in main.package_inventory()], ["1.0.0-sandbox.2"])
        audit = [item for item in main.read_json(main.AUDIT_FILE, []) if item["action"] == "sandbox.deploy"]
        self.assertIn("10.1.2.3", audit[-1]["detail"])

    def test_a_refused_version_leaves_the_running_one_alone(self):
        self.ok(self.turn_on())
        first = self.ok(self.deploy())
        self.assertEqual(self.deploy(package("1.0.0-sandbox.2"), secrets={}).status_code, 422)
        self.assertEqual([row["id"] for row in self.ok(self.studio.get("/api/sandbox/deployments"))], [first["deployment"]["id"]])
        self.assertEqual([item["version"] for item in main.package_inventory()], ["1.0.0-sandbox.1"])

    def test_a_version_without_a_runtime_does_not_replace_the_running_one(self):
        self.ok(self.turn_on(dataPlaneId="localhost", acceptSharedMachine=True))
        first = self.ok(self.deploy())
        with patch.object(main, "RUNTIME_COMMAND", ""):
            result = self.deploy(package("1.0.0-sandbox.2"))
        self.assertEqual(result.status_code, 409)
        self.assertIn(".pympkg", result.json()["detail"])
        rows = self.ok(self.studio.get("/api/sandbox/deployments"))
        self.assertEqual([(row["id"], row["state"]) for row in rows], [(first["deployment"]["id"], "RUNNING")])

    def test_other_environments_are_refused(self):
        self.ok(self.turn_on())
        for environments in (("dev",), ("sandbox", "prod"), ("qa",), ("production",)):
            result = self.deploy(package(environments=environments))
            self.assertEqual(result.status_code, 422, environments)
            self.assertIn("Git Actions", result.json()["detail"])
        self.assertEqual(main.package_inventory(), [])

    def test_nothing_else_is_opened(self):
        self.ok(self.turn_on())
        deployed = self.ok(self.deploy())["deployment"]["id"]
        for method, path in (("get", "/api/deployments"), ("get", "/api/packages"), ("post", "/api/packages"), ("post", "/api/deployments"),
                             ("post", f"/api/deployments/{deployed}/stop"), ("get", "/api/teams"), ("get", "/api/sandbox-access"),
                             ("get", "/api/sandboxes"), ("get", "/api/deployment-targets")):
            self.assertEqual(getattr(self.studio, method)(path).status_code, 401, path)
        ordinary = main.read_json(main.DEPLOYMENTS_FILE, [])
        main.write_json(main.DEPLOYMENTS_FILE, [*ordinary, {**ordinary[0], "id": "dev-one", "environment": "dev"}])
        self.assertEqual(self.studio.get("/api/sandbox/deployments/dev-one").status_code, 404)

    def test_the_caller_must_be_on_an_allowed_network_and_send_the_header(self):
        self.ok(self.turn_on())
        self.assertEqual(self.deploy(headers={}).status_code, 403)
        outside = TestClient(main.app, client=("203.0.113.7", 50002))
        self.assertEqual(self.deploy(client=outside).status_code, 403)
        self.ok(self.turn_on(allowedNetworks=[]))
        self.ok(self.deploy(client=outside))
        self.assertEqual(self.turn_on(allowedNetworks=["not-a-network"]).status_code, 422)

    def test_limits_and_the_shared_machine(self):
        self.ok(self.turn_on(maxInstances=1, maxApplications=1))
        self.assertEqual(self.deploy(instances=2).status_code, 422)
        self.ok(self.deploy())
        self.assertEqual(self.deploy(package(application="billing")).status_code, 409)
        self.assertEqual(self.turn_on(dataPlaneId="localhost").status_code, 422)
        self.ok(self.turn_on(dataPlaneId="localhost", acceptSharedMachine=True))
        self.assertEqual(self.turn_on(namespace="prod").status_code, 422)
        self.assertEqual(self.turn_on(dataPlaneId="missing").status_code, 422)

    def test_bad_options_never_echo_secrets(self):
        self.ok(self.turn_on())
        result = self.studio.post("/api/sandbox/deployments", headers=HEADERS, files={"file": ("a.mpkg", package())},
                                  data={"options": '{"secrets": {"DB_PASSWORD": ["example-only"]}}'})
        self.assertEqual(result.status_code, 422)
        self.assertNotIn("example-only", result.text)

    def test_a_delivery_team_can_own_the_sandbox(self):
        self.ok(self.client.post("/api/teams", json={"id": "orders-team", "name": "Orders", "namespaceScopes": [{"dataPlaneId": "box", "namespace": "default"}]}))
        self.ok(self.turn_on(teamId="orders-team"))
        team = next(item for item in main.read_json(main.TEAMS_FILE, []) if item["id"] == "orders-team")
        self.assertEqual([scope["namespace"] for scope in team["namespaceScopes"]], ["default", "sandbox"])
        self.ok(self.deploy())
        self.assertEqual(sandbox_access.sandbox_deployments()[0]["teamId"], "orders-team")

    def test_turning_it_off_stops_access_at_once(self):
        self.ok(self.turn_on())
        self.ok(self.deploy())
        self.ok(self.client.put("/api/sandbox-access", json={"enabled": False, "dataPlaneId": "box"}))
        self.assertEqual(self.deploy(package("1.0.0-sandbox.2")).status_code, 403)
        self.assertEqual(len(sandbox_access.sandbox_deployments()), 1)


class BasicSignInTests(SandboxCase):
    def account(self, **change):
        return self.ok(self.client.post("/api/governance/service-accounts", json={
            "name": "Orders pipeline", "scopes": ["read", "deploy"], "environmentScopes": {"dev": ["deploy"]}, **change}))

    def basic(self, username, password):
        return {"Authorization": "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()}

    def test_a_service_account_signs_in_with_username_and_token(self):
        made = self.account()
        self.assertEqual(made["account"]["username"], "orders-pipeline")
        self.assertEqual(self.account()["account"]["username"], "orders-pipeline-2")
        self.assertEqual(self.studio.get("/api/deployments", headers=self.basic("orders-pipeline", made["token"])).status_code, 200)
        self.assertEqual(self.studio.get("/api/deployments", headers=self.basic("someone-else", made["token"])).status_code, 401)
        self.assertEqual(self.studio.get("/api/deployments", headers=self.basic("orders-pipeline", made["token"] + "x")).status_code, 401)
        self.assertEqual(self.studio.get("/api/deployments", headers={"Authorization": "Basic %%%"}).status_code, 401)

    def test_basic_keeps_the_scopes_of_the_account(self):
        made = self.account(username="dev.deployer")
        headers = self.basic("dev.deployer", made["token"])
        refused = self.studio.post("/api/deployments", headers=headers, json={"packageId": "orders:1", "environment": "prod"})
        self.assertEqual(refused.status_code, 403, refused.text)
        self.assertIn("prod", refused.json()["detail"])

    def test_other_credentials_do_not_work_as_a_basic_password(self):
        self.assertEqual(self.studio.get("/api/deployments", headers=self.basic("admin", "admin-test-key")).status_code, 401)
        self.assertEqual(self.client.get("/api/deployments", headers=self.basic("proxy", "user")).status_code, 200)  # the key wins

    def test_usernames_are_checked_and_unique(self):
        self.account(username="deployer")
        for username, code in (("Deployer", 409), ("a:b", 422), ("-x", 422)):
            result = self.client.post("/api/governance/service-accounts", json={"name": "Other", "username": username})
            self.assertEqual(result.status_code, code, username)


if __name__ == "__main__":
    unittest.main()
