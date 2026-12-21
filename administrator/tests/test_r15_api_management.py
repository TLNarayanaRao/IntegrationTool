"""API management in the Control Plane: catalog, consumers, keys and plans, access and
lifecycle per API, policy distribution to workers and agents, usage analytics."""
import hashlib
import io
import json
import unittest
import zipfile
from pathlib import Path

from administrator.app import api_management, api_policy_wire, main
from administrator.tests import test_administrator as base

TECH = main.TECHNOLOGY_TEAM_ID


def listener_package(version="1.2.3", path="/orders/{id}"):
    manifest = {"format": "mina-deployment", "formatVersion": 1, "artifact": "orders", "version": version,
                "applicationName": "Orders", "target": "on-prem", "environments": ["dev", "production"],
                "secretKeysByEnvironment": {"dev": ["DB_PASSWORD"], "production": ["DB_PASSWORD"]},
                "starterTaskIds": ["main", "health"], "includedTaskIds": ["main", "health", "shared"]}
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("application/project.json", json.dumps({"id": "orders", "properties": {"dev": [], "production": []}}))
        archive.writestr("application/tasks/main.json", json.dumps({"id": "main", "name": "Orders API", "kind": "starter", "activities": [
            {"id": "listen", "name": "Receive", "type": "http_listener",
             "config": {"resourceId": "inbound", "path": path, "methods": "GET,POST", "authentication": "none"}},
            {"id": "end", "name": "End", "type": "end", "config": {}}]}))
        archive.writestr("application/tasks/health.json", json.dumps({"id": "health", "name": "Health", "kind": "starter", "activities": [
            {"id": "listen", "name": "Receive", "type": "rest", "config": {"operation": "receiver", "resourceId": "inbound", "path": "/health", "method": "GET"}}]}))
        # A listener in a subtask is not hosted and is not in the catalog.
        archive.writestr("application/tasks/shared.json", json.dumps({"id": "shared", "name": "Shared", "kind": "subtask", "activities": [
            {"id": "listen", "name": "Receive", "type": "http_listener", "config": {"resourceId": "inbound", "path": "/hidden"}}]}))
        archive.writestr("application/resources/http/inbound.json", json.dumps(
            {"id": "inbound", "type": "http", "name": "Inbound", "config": {"host": "0.0.0.0", "port": "${api.port}", "basePath": "/v1"}}))
        archive.writestr("environments/dev.json", json.dumps([{"key": "api.port", "value": "8085", "data_type": "string"}]))
        archive.writestr("environments/production.json", json.dumps([{"key": "api.port", "value": "9443", "data_type": "string"}]))
    return output.getvalue()


class ApiManagementTests(unittest.TestCase):
    setUp = base.AdministratorTests.setUp
    tearDown = base.AdministratorTests.tearDown

    # ------------------------------------------------------------- helpers
    def deploy(self, plane="localhost", environment="dev", instances=1):
        uploaded = self.client.post("/api/packages", files={"file": ("orders.mpkg", listener_package(), "application/zip")})
        self.assertIn(uploaded.status_code, (200, 409), uploaded.text)
        response = self.client.post("/api/deployments", json={"packageId": "orders:1.2.3", "environment": environment, "dataPlaneId": plane,
                                                              "instances": instances, "secrets": {"DB_PASSWORD": "fixture"}})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def remote_plane(self):
        self.client.post("/api/data-planes", json={"id": "remote", "name": "Remote", "type": "agent", "host": "api.remote.test",
                                                   "namespaces": ["default"]})
        self.client.post("/api/capabilities", json={"name": "Runtime", "type": "integration-runtime", "dataPlaneId": "remote", "namespace": "default"})
        return self.client.post("/api/data-planes/remote/agent-key").json()["agentKey"]

    def catalog(self, **query):
        response = self.client.get("/api/api-management/catalog", params=query)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def api(self, route):
        return next(entry for entry in self.catalog()["apis"] if entry["route"] == route)

    def consumer_with_key(self, **key):
        plan = self.client.post("/api/api-management/plans", json={"name": "Bronze", "ratePerMinute": 5, "dailyQuota": 101})
        self.assertEqual(plan.status_code, 200, plan.text)
        consumer = self.client.post("/api/api-management/consumers", json={"name": "Partner portal", "contact": "ops@partner.test"})
        self.assertEqual(consumer.status_code, 200, consumer.text)
        issued = self.client.post(f"/api/api-management/consumers/{consumer.json()['id']}/keys", json={"planId": plan.json()["id"], **key})
        self.assertEqual(issued.status_code, 200, issued.text)
        return plan.json(), consumer.json(), issued

    # --------------------------------------------------------------- catalog
    def test_catalog_lists_hosted_routes_with_endpoints_and_openapi(self):
        deployment = self.deploy()
        data = self.catalog()
        routes = sorted(entry["route"] for entry in data["apis"])
        self.assertEqual(routes, ["GET /v1/health", "GET /v1/orders/{id}", "POST /v1/orders/{id}"])
        entry = self.api("GET /v1/orders/{id}")
        self.assertEqual((entry["application"], entry["environment"], entry["teamId"], entry["protocol"], entry["authentication"]),
                         ("Orders", "dev", TECH, "HTTP", "none"))
        self.assertEqual(self.api("GET /v1/health")["protocol"], "REST")
        endpoint, = entry["endpoints"]
        self.assertEqual(endpoint["deploymentId"], deployment["id"])
        self.assertEqual(endpoint["url"], "http://127.0.0.1:8085/v1/orders/{id}")
        self.assertEqual(endpoint["docsUrl"], "http://127.0.0.1:8085/_mina/docs")
        self.assertEqual(entry["lifecycle"], "active")
        self.assertEqual(entry["settings"]["access"], "open")
        self.assertEqual([e["route"] for e in self.catalog(q="health")["apis"]], ["GET /v1/health"])
        self.assertEqual(self.catalog(environment="production")["apis"], [])
        document = self.client.get(f"/api/api-management/catalog/{entry['id']}/openapi").json()
        self.assertEqual(document["openapi"], "3.0.3")
        self.assertEqual(document["paths"]["/v1/orders/{id}"]["get"]["parameters"][0]["name"], "id")
        whole = self.client.get(f"/api/api-management/deployments/{deployment['id']}/openapi").json()
        self.assertEqual(sorted(whole["paths"]), ["/v1/health", "/v1/orders/{id}"])
        self.assertEqual(self.client.get("/api/api-management/catalog/unknown").status_code, 404)

    def test_api_ids_survive_new_package_versions(self):
        self.deploy()
        before = self.api("GET /v1/orders/{id}")["id"]
        self.assertEqual(before, api_management.api_id(TECH, "orders", "dev", "GET /v1/orders/{id}"))

    def test_python_engine_task_modules_are_read(self):
        source = ("from application.engine.models import Activity, TaskDefinition\n"
                  "def make_step_listen() -> Activity:\n"
                  "    return Activity(id='listen', type='http_listener', name='Receive', config={'path': '/items', 'methods': ['GET', 'DELETE']})\n"
                  "def make_step_call() -> Activity:\n"
                  "    return Activity(id='call', type='rest', name='Call', config={'operation': 'invoke', 'path': '/x'})\n"
                  "def build_task():\n"
                  "    return TaskDefinition(id='items', name='Items API', kind='starter', activities=[])\n")
        task, listeners = api_management.python_task_listeners(source)
        self.assertEqual(task, {"id": "items", "name": "Items API", "kind": "starter"})
        self.assertEqual([(item["type"], item["config"]["path"]) for item in listeners], [("http_listener", "/items")])
        self.assertEqual(api_management.methods_of(listeners[0]["config"]), ["GET", "DELETE"])
        self.assertEqual(api_management.python_task_listeners("def broken(:"), ({}, []))

    # -------------------------------------------------------- compatibility
    def test_nothing_configured_means_no_policy_for_workers_or_agents(self):
        local = self.deploy()
        key = self.remote_plane()
        remote = self.deploy(plane="remote")
        records = self.client.get("/api/data-planes/remote/agent/deployments", headers={"X-Control-Plane-Key": key}).json()
        record = next(item for item in records if item["id"] == remote["id"])
        self.assertNotIn("apiPolicy", record)
        self.assertIsNone(api_management.policy_for(main.read_json(main.DEPLOYMENTS_FILE, [])[0]))
        variables = api_management.worker_environment(local, "x-1")
        self.assertFalse(Path(variables["MINA_API_POLICY_FILE"]).exists())
        self.assertEqual(api_management.worker_environment(remote, "x-1"), {})
        self.assertFalse((main.DATA_DIR / "production" / api_management.STORE_FILE).exists())

    # --------------------------------------------------- consumers and keys
    def test_key_is_shown_once_stored_hashed_and_distributed(self):
        local = self.deploy(instances=2)
        agent_key = self.remote_plane()
        remote = self.deploy(plane="remote")
        plan, consumer, issued = self.consumer_with_key(environments=["dev"])
        self.assertEqual(issued.headers.get("Cache-Control"), "no-store")
        value = issued.json()["value"]
        self.assertTrue(value.startswith("mina-api_"))
        key_id = issued.json()["key"]["id"]
        stored = (main.DATA_DIR / "production" / api_management.STORE_FILE).read_text()
        self.assertNotIn(value, stored)
        self.assertIn(hashlib.sha256(value.encode()).hexdigest(), stored)
        listed = self.client.get("/api/api-management/consumers").json()
        self.assertNotIn(value, json.dumps(listed))
        self.assertNotIn("hash", listed[0]["keys"][0])
        self.assertEqual(listed[0]["keys"][0]["planName"], "Bronze")
        self.assertNotIn(value, json.dumps(main.read_json(main.AUDIT_FILE, [])))
        self.assertTrue(any(event["action"] == "api.key.issue" for event in main.read_json(main.AUDIT_FILE, [])))
        # localhost workers: the policy file is written at once, limits split across the 2 instances
        path = api_management.local_directory(local["id"]) / api_policy_wire.POLICY_NAME
        document = json.loads(path.read_text())
        entry, = document["keys"]
        self.assertEqual((entry["id"], entry["ratePerMinute"], entry["dailyQuota"], entry["routes"]), (key_id, 3, 51, "*"))
        self.assertEqual(entry["hash"], hashlib.sha256(value.encode()).hexdigest())
        self.assertEqual(document["deploymentId"], local["id"])
        self.assertNotIn(value, path.read_text())
        # data-plane agents receive the same policy in the deployment record
        records = self.client.get("/api/data-planes/remote/agent/deployments", headers={"X-Control-Plane-Key": agent_key}).json()
        record = next(item for item in records if item["id"] == remote["id"])
        self.assertEqual(record["apiPolicy"]["keys"][0]["ratePerMinute"], 5)
        # environment-restricted: no key for production
        self.assertIsNone(api_management.policy_for({**remote, "environment": "production"}))
        # revoke: the key leaves every policy and the localhost file is removed
        self.assertEqual(self.client.post(f"/api/api-management/keys/{key_id}/revoke").status_code, 200)
        self.assertFalse(path.exists())
        records = self.client.get("/api/data-planes/remote/agent/deployments", headers={"X-Control-Plane-Key": agent_key}).json()
        self.assertNotIn("apiPolicy", next(item for item in records if item["id"] == remote["id"]))
        self.assertEqual(self.client.delete(f"/api/api-management/plans/{plan['id']}").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/api-management/consumers/{consumer['id']}").status_code, 200)

    def test_key_rules_suspension_and_deletion_guards(self):
        self.deploy()
        orders = self.api("GET /v1/orders/{id}")
        plan, consumer, issued = self.consumer_with_key(apiIds=[orders["id"]])
        document = api_management.policy_for(main.read_json(main.DEPLOYMENTS_FILE, [])[0])
        self.assertEqual(document["keys"][0]["routes"], ["GET /v1/orders/{id}"])
        self.assertEqual(self.client.post(f"/api/api-management/consumers/{consumer['id']}/keys", json={"apiIds": ["nope"]}).status_code, 422)
        self.assertEqual(self.client.delete(f"/api/api-management/consumers/{consumer['id']}").status_code, 409)
        self.assertEqual(self.client.delete(f"/api/api-management/plans/{plan['id']}").status_code, 409)
        self.assertEqual(self.client.delete(f"/api/api-management/keys/{issued.json()['key']['id']}").status_code, 409)
        self.assertEqual(self.client.post(f"/api/api-management/consumers/{consumer['id']}/suspend").status_code, 200)
        self.assertIsNone(api_management.policy_for(main.read_json(main.DEPLOYMENTS_FILE, [])[0]))
        self.assertEqual(self.client.post(f"/api/api-management/consumers/{consumer['id']}/keys", json={}).status_code, 409)
        self.assertEqual(self.client.post(f"/api/api-management/consumers/{consumer['id']}/activate").status_code, 200)
        self.assertEqual(len(api_management.policy_for(main.read_json(main.DEPLOYMENTS_FILE, [])[0])["keys"]), 1)
        self.assertEqual(self.client.post("/api/api-management/consumers", json={"name": "partner PORTAL"}).status_code, 409)

    # ------------------------------------------------- access and lifecycle
    def test_access_and_lifecycle_settings_reach_the_policy(self):
        local = self.deploy()
        orders = self.api("GET /v1/orders/{id}")
        saved = self.client.put(f"/api/api-management/apis/{orders['id']}/settings", json={"access": "key", "analytics": True, "description": "Order lookup"})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(self.client.put(f"/api/api-management/apis/{orders['id']}/settings", json={"access": "maybe"}).status_code, 422)
        path = api_management.local_directory(local["id"]) / api_policy_wire.POLICY_NAME
        document = json.loads(path.read_text())
        routes = {api["route"]: api for api in document["apis"]}
        self.assertEqual(routes["GET /v1/orders/{id}"]["access"], "key")
        self.assertEqual(routes["POST /v1/orders/{id}"]["access"], "open")
        self.assertEqual(document["keys"], [])
        self.assertEqual(self.client.put(f"/api/api-management/apis/{orders['id']}/lifecycle", json={"state": "deprecated", "link": "javascript:alert(1)"}).status_code, 422)
        self.assertEqual(self.client.put(f"/api/api-management/apis/{orders['id']}/lifecycle", json={"state": "deprecated", "retireAtSunset": True}).status_code, 422)
        self.assertEqual(self.client.put(f"/api/api-management/apis/{orders['id']}/lifecycle", json={"state": "gone"}).status_code, 422)
        lifecycle = self.client.put(f"/api/api-management/apis/{orders['id']}/lifecycle", json={
            "state": "deprecated", "sunsetAt": "2030-01-01T00:00:00Z", "retireAtSunset": True,
            "link": "https://docs.example.test/orders", "successor": "https://api.example.test/v2/orders"})
        self.assertEqual(lifecycle.status_code, 200, lifecycle.text)
        api = {item["route"]: item for item in json.loads(path.read_text())["apis"]}["GET /v1/orders/{id}"]
        self.assertEqual((api["state"], api["sunsetAt"], api["retireAtSunset"]), ("deprecated", "2030-01-01T00:00:00+00:00", True))
        self.assertTrue(api["deprecatedAt"])
        entry = self.api("GET /v1/orders/{id}")
        self.assertEqual(entry["lifecycle"], "deprecated")
        operation = self.client.get(f"/api/api-management/catalog/{orders['id']}/openapi").json()["paths"]["/v1/orders/{id}"]["get"]
        self.assertTrue(operation["deprecated"])
        self.assertEqual(operation["security"], [{"consumerKey": []}])
        self.assertEqual(self.catalog(lifecycle="deprecated")["apis"][0]["id"], orders["id"])
        events = [event["action"] for event in main.read_json(main.AUDIT_FILE, [])]
        self.assertIn("api.settings", events)
        self.assertIn("api.lifecycle", events)
        # back to active and open: no policy, the file is removed
        self.client.put(f"/api/api-management/apis/{orders['id']}/lifecycle", json={"state": "active"})
        self.client.put(f"/api/api-management/apis/{orders['id']}/settings", json={"access": "open"})
        self.assertFalse(path.exists())

    def test_generated_policy_is_accepted_by_the_listener_policy_module(self):
        """Contract: what the Control Plane writes is what backend/app/api_consumer_policy.py reads."""
        import importlib.util
        import os
        from unittest.mock import patch
        source = Path(main.__file__).resolve().parents[2] / "backend" / "app" / "api_consumer_policy.py"
        spec = importlib.util.spec_from_file_location("listener_api_policy_contract", source)
        listener = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(listener)
        local = self.deploy()
        orders = self.api("GET /v1/orders/{id}")
        self.client.put(f"/api/api-management/apis/{orders['id']}/settings", json={"access": "key"})
        self.client.put(f"/api/api-management/apis/{orders['id']}/lifecycle", json={"state": "deprecated", "sunsetAt": "2031-05-01T00:00:00Z"})
        _plan, _consumer, issued = self.consumer_with_key()
        path = api_management.local_directory(local["id"]) / api_policy_wire.POLICY_NAME
        parsed = listener.parse_policy(json.loads(path.read_text()))
        self.assertEqual(parsed.routes["GET /v1/orders/{id}"]["access"], "key")
        with patch.dict(os.environ, {"MINA_API_POLICY_FILE": str(path), "MINA_DEPLOYMENT_ID": local["id"]}):
            os.environ.pop("MINA_API_USAGE_DIR", None)
            headers = {"x-api-key": issued.json()["value"]}
            grant = listener.admit({"path": "/v1/orders/{id}"}, "GET", headers, [])
            self.assertEqual((grant.consumer, grant.key, grant.api), (issued.json()["key"]["consumerId"], issued.json()["key"]["id"], orders["id"]))
            self.assertNotIn("x-api-key", headers)
            self.assertIn("sunset", grant.headers)
            self.assertEqual(grant.headers["ratelimit-limit"], "5")

    def test_policy_download_for_an_exported_engine(self):
        local = self.deploy()
        self.assertEqual(self.client.get(f"/api/api-management/deployments/{local['id']}/policy").status_code, 404)
        _plan, _consumer, issued = self.consumer_with_key()
        response = self.client.get(f"/api/api-management/deployments/{local['id']}/policy")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertNotIn(issued.json()["value"], response.text)
        self.assertEqual(response.json()["format"], "mina-api-policy")
        self.assertIn("api.policy.download", [event["action"] for event in main.read_json(main.AUDIT_FILE, [])])

    # ---------------------------------------------------------- team scope
    def test_delivery_teams_see_and_manage_only_their_own(self):
        self.deploy()
        _plan, consumer, _issued = self.consumer_with_key()
        self.client.post("/api/data-planes", json={"id": "remote", "name": "Remote", "type": "agent", "namespaces": ["team-a"]})
        team = self.client.post("/api/teams", json={"id": "delivery-a", "name": "Delivery A",
                                                    "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "team-a"}],
                                                    "initialAccessKey": {"name": "First key"}})
        headers = {"X-Control-Plane-Key": team.json()["initialAccessKey"]["token"]}
        self.assertEqual(self.client.get("/api/api-management/catalog", headers=headers).json()["apis"], [])
        self.assertEqual(self.client.get("/api/api-management/consumers", headers=headers).json(), [])
        self.assertEqual(self.client.get("/api/api-management/plans", headers=headers).json(), [])
        orders = self.api("GET /v1/orders/{id}")
        self.assertEqual(self.client.put(f"/api/api-management/apis/{orders['id']}/settings", headers=headers, json={"access": "key"}).status_code, 404)
        self.assertEqual(self.client.post(f"/api/api-management/consumers/{consumer['id']}/keys", headers=headers, json={}).status_code, 404)
        self.assertEqual(self.client.post("/api/api-management/consumers", headers=headers, json={"name": "X", "teamId": TECH}).status_code, 403)
        own = self.client.post("/api/api-management/consumers", headers=headers, json={"name": "Team A app"})
        self.assertEqual(own.status_code, 200, own.text)
        self.assertEqual(own.json()["teamId"], "delivery-a")
        self.assertEqual(self.client.get("/api/api-management/usage", headers=headers).json()["rows"], [])

    # --------------------------------------------------------------- usage
    def usage_document(self, deployment_id, consumer_id="", key_id="", calls=4):
        return {"format": "mina-api-usage", "version": 1, "deploymentId": deployment_id, "to": "2026-01-01T00:00:00+00:00",
                "rows": [{"route": "GET /v1/orders/{id}", "apiId": api_management.api_id(TECH, "orders", "dev", "GET /v1/orders/{id}"),
                          "consumerId": consumer_id, "keyId": key_id, "calls": calls, "ok": calls - 1, "clientErrors": 1, "serverErrors": 0,
                          "denied": 1, "throttled": 1, "latencySumMs": 30.0, "latencyMaxMs": 20.0, "timedCalls": 3},
                         {"route": "=cmd|' /C calc'!A0", "calls": 5}, {"route": "GET /v1/x", "consumerId": "../../bad", "calls": 9}]}

    def test_usage_from_agents_and_local_workers_with_csv(self):
        local = self.deploy()
        agent_key = self.remote_plane()
        remote = self.deploy(plane="remote")
        _plan, consumer, issued = self.consumer_with_key()
        key_id = issued.json()["key"]["id"]
        agent = {"X-Control-Plane-Key": agent_key}
        endpoint = f"/api/data-planes/remote/agent/deployments/{remote['id']}/api-usage"
        document = {**self.usage_document(remote["id"], consumer["id"], key_id), "to": main.now()}
        accepted = self.client.post(endpoint, headers=agent, json={"files": [document]})
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(accepted.json()["rows"], 1)  # the forged rows are dropped
        self.assertEqual(self.client.post(endpoint, headers=agent, json={"files": [{"format": "other"}]}).status_code, 422)
        self.assertEqual(self.client.post(f"/api/data-planes/remote/agent/deployments/{local['id']}/api-usage", headers=agent,
                                          json={"files": [document]}).status_code, 404)
        self.assertEqual(self.client.post(endpoint, headers={"X-Control-Plane-Key": "mina-agent_wrong"}, json={"files": []}).status_code, 401)
        # a localhost worker's file is collected by the Control Plane itself
        usage_dir = api_management.local_directory(local["id"]) / api_policy_wire.USAGE_NAME
        usage_dir.mkdir(parents=True)
        (usage_dir / "usage-x-1-1.json").write_text(json.dumps({**self.usage_document(local["id"]), "to": main.now()}))
        data = self.client.get("/api/api-management/usage", params={"hours": 24}).json()
        self.assertFalse(list(usage_dir.glob("*.json")))
        self.assertEqual(data["totals"]["calls"], 8)
        rows = {row["consumer"]: row for row in data["rows"]}
        self.assertEqual(rows["Partner portal"]["calls"], 4)
        self.assertEqual(rows["Partner portal"]["averageMs"], 10.0)
        self.assertEqual(rows["Partner portal"]["errorRatePercent"], 25.0)
        self.assertEqual(rows["anonymous"]["deployments"], [local["id"]])
        self.assertEqual(rows["Partner portal"]["application"], "Orders")
        listed = self.client.get("/api/api-management/consumers").json()
        self.assertEqual(listed[0]["keys"][0]["callsToday"], 3)  # 4 calls, 1 refused
        filtered = self.client.get("/api/api-management/usage", params={"consumerId": consumer["id"]}).json()
        self.assertEqual(filtered["totals"]["calls"], 4)
        csv_text = self.client.get("/api/api-management/usage.csv").text
        self.assertTrue(csv_text.startswith("application,environment,route"))
        self.assertIn("Partner portal", csv_text)
        self.assertNotIn(issued.json()["value"], csv_text)
        # a report with an implausible time (clock skew, replayed file) is booked at the current hour
        api_management.ingest(self.usage_document(remote["id"], calls=7) | {"to": "2020-01-01T00:00:00+00:00"}, remote["id"])
        api_management.prune_usage()
        self.assertEqual(self.client.get("/api/api-management/usage", params={"hours": 24 * 35}).json()["totals"]["calls"], 15)
        # rows older than the retention are deleted
        connection = api_management._usage_connection()
        with connection:
            connection.execute("UPDATE usage SET hour='2020-01-01T00:00:00+00:00' WHERE deployment=?", (local["id"],))
        connection.close()
        api_management.prune_usage()
        connection = api_management._usage_connection()
        remaining = connection.execute("SELECT DISTINCT deployment FROM usage").fetchall()
        connection.close()
        self.assertEqual(remaining, [(remote["id"],)])

    def test_csv_cells_cannot_start_formulas(self):
        self.assertEqual(api_management.csv_cell("=1+1"), "'=1+1")
        self.assertEqual(api_management.csv_cell("Orders"), "Orders")


class WireTests(unittest.TestCase):
    def test_agent_wire_writes_replaces_and_removes_the_policy(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder) / "dep"
            self.assertFalse(api_policy_wire.sync_policy(directory, {"id": "dep"}))
            self.assertFalse(directory.exists())
            self.assertTrue(api_policy_wire.sync_policy(directory, {"apiPolicy": {"format": "mina-api-policy", "version": 1}}))
            self.assertFalse(api_policy_wire.sync_policy(directory, {"apiPolicy": {"format": "mina-api-policy", "version": 1}}))
            self.assertTrue((directory / "api-policy.json").exists())
            self.assertTrue(api_policy_wire.sync_policy(directory, {}))
            self.assertFalse((directory / "api-policy.json").exists())
            usage = directory / "api-usage"
            usage.mkdir(parents=True)
            (usage / "usage-a.json").write_text(json.dumps({"format": "mina-api-usage", "rows": []}))
            (usage / "usage-b.json").write_text("{broken")
            (usage / "usage-c.json.tmp").write_text("partial")
            files = api_policy_wire.pending_usage(directory)
            self.assertEqual([path.name for path, _ in files], ["usage-a.json"])
            self.assertFalse((usage / "usage-b.json").exists())
            api_policy_wire.forget_usage(files)
            self.assertEqual(sorted(path.name for path in usage.iterdir()), ["usage-c.json.tmp"])
            self.assertEqual(api_policy_wire.worker_variables(directory)["MINA_API_USAGE_DIR"], str(usage))


if __name__ == "__main__":
    unittest.main()
