"""Round 28: every route of the API is called by people who must not use it.

The routes come from the OpenAPI description, so a new route is part of the sweep without any work here.
Bodies are made from the schema: a request that is only refused because its body is wrong proves nothing."""
import re
import unittest

from administrator.app import main, section_access
from administrator.tests.test_r17_reliability import ReliabilityTestCase

METHODS = ("get", "post", "put", "patch", "delete")
PUBLIC = {("GET", "/api/health"), ("GET", "/api/auth/realms"), ("POST", "/api/auth/login")}
# These need no role: they end the caller's own session or only calculate an answer.
OWN_SESSION = {"/api/auth/logout"}
# Sandbox has its own rule: off by default, then limited to networks (tested in test_sandbox_access).
SANDBOX = {("GET", "/api/sandbox"), ("GET", "/api/sandbox/deployments"), ("POST", "/api/sandbox/deployments"),
           ("GET", "/api/sandbox/deployments/{deployment_id}")}


def sample(schema, root, depth=0):
    """The smallest value that fits a JSON schema."""
    if "$ref" in schema:
        return sample(root["components"]["schemas"][schema["$ref"].rsplit("/", 1)[1]], root, depth + 1)
    if "const" in schema:
        return schema["const"]
    if schema.get("enum"):
        return schema["enum"][0]
    for key in ("anyOf", "oneOf", "allOf"):
        if schema.get(key):
            options = [value for value in schema[key] if value.get("type") != "null"]
            return sample(options[0], root, depth + 1)
    kind = schema.get("type")
    if kind == "object" or "properties" in schema:
        return {name: sample(value, root, depth + 1) for name, value in schema.get("properties", {}).items()
                if name in schema.get("required", [])} if depth < 8 else {}
    if kind == "array":
        return [sample(schema.get("items", {}), root, depth + 1) for _ in range(max(1, schema.get("minItems", 0)))] if depth < 8 else []
    if kind in ("integer", "number"):
        low = schema.get("minimum", schema.get("exclusiveMinimum", 0) + 1 if "exclusiveMinimum" in schema else 1)
        return min(max(low, 1), schema.get("maximum", max(low, 1)))
    if kind == "boolean":
        return True
    pattern = schema.get("pattern", "")
    choices = re.fullmatch(r"\^?\(?(?:\?:)?([\w-]+(?:\|[\w-]+)+)\)?\$?", pattern)
    if choices:
        return choices[1].split("|")[0]
    return "x" * max(8, schema.get("minLength", 0)) if schema.get("maxLength", 99) >= 8 else "x" * schema["maxLength"]


class PermissionCase(ReliabilityTestCase):
    """Two delivery teams; ``delivery-a`` owns one running application, ``delivery-b`` owns nothing."""

    def setUp(self):
        super().setUp()
        self.plane(namespaces=("orders", "team-a", "team-b"))
        self.manager = self.team()
        self.ok(self.client.post("/api/teams", json={"id": "delivery-b", "name": "Delivery B", "namespaceScopes": [
            {"dataPlaneId": "remote", "namespace": "team-b"}]}))
        self.viewer = self.key("delivery-a", "Application Viewer")
        self.stranger = self.key("delivery-b", "Application Manager")
        self.upload("secretapp", headers=self.manager)
        self.item = self.deploy("secretapp", namespace="team-a", headers=self.manager)
        self.schema = main.app.openapi()
        self.ids = {"deployment_id": self.item["id"], "artifact": "secretapp", "version": "1.0.0", "environment": "dev", "plane_id": "remote",
                    "machine_id": "remote", "team_id": "delivery-a", "asset_type": "deployment", "asset_id": self.item["id"], "task_id": "main",
                    "username": "someone", "key": "DB_PASSWORD", "action": "stop"}
        self.ids.update({"slo_id": self.made("/api/production/slos", {"name": "S", "deploymentId": self.item["id"], "objectivePercent": 99}),
                         "runbook_id": self.made("/api/runtime-ops/runbooks", {"name": "R", "deploymentId": self.item["id"], "steps": ["a"]}),
                         "timetable_id": self.made("/api/operations/hours", {"name": "H", "deploymentId": self.item["id"], "days": [0], "opens": "08:00", "closes": "18:00", "timeZone": "UTC"}),
                         "schedule_id": self.made("/api/insight/report-schedules", {"name": "Q", "frequency": "daily", "hourUtc": 3}),
                         "consumer_id": self.made("/api/api-management/consumers", {"name": "C"}),
                         "change_id": self.made("/api/change-control/requests", {"title": "T", "actions": [{"action": "restart", "deploymentId": self.item["id"]}]})})

    def made(self, path, body):
        response = self.client.post(path, headers=self.manager, json=body)
        self.assertEqual(response.status_code, 200, f"{path}: {response.text}")
        return response.json()["id"]

    def key(self, team, role):
        body = self.ok(self.client.post(f"/api/teams/{team}/tokens", json={"name": role, "roles": [role]}))
        return {"X-Control-Plane-Key": body["token"]}

    def routes(self):
        for path, operations in self.schema["paths"].items():
            for method in METHODS:
                if method in operations and path.startswith("/api/"):
                    yield method.upper(), path, operations[method]

    def call(self, method, path, operation, headers):
        url = re.sub(r"\{(\w+)(?::path)?\}", lambda match: str(self.ids.get(match[1], "unknown-id")), path)
        params, extra, options = {}, dict(headers), {}
        for item in operation.get("parameters", []):
            if item["in"] == "query" and (item.get("required") or item["name"] in ("deploymentId", "deployment")):
                known = {"deploymentId": self.item["id"], "left": self.item["id"], "right": self.item["id"], "packageId": "secretapp:1.0.0"}
                params[item["name"]] = known.get(item["name"], sample(item["schema"], self.schema))
        content = (operation.get("requestBody") or {}).get("content", {})
        if "application/json" in content:
            options["json"] = self.body(content["application/json"]["schema"])
        elif "multipart/form-data" in content:
            options["files"] = {"file": ("x.zip", b"PK", "application/zip")}
        return self.client.request(method, url, params=params, headers=extra, **options)

    def body(self, schema):
        value = sample(schema, self.schema)
        known = {"deploymentId": self.item["id"], "packageId": "secretapp:1.0.0", "teamId": "delivery-a", "dataPlaneId": "remote"}
        if isinstance(value, dict):
            value.update({name: known[name] for name in known if name in value})
            if "deploymentIds" in value:
                value["deploymentIds"] = [self.item["id"]]
        return value

    def state(self):
        """Everything an unauthorised call could have changed, without the audit and use counters."""
        files = (main.DEPLOYMENTS_FILE, main.PACKAGES_FILE, main.TEAMS_FILE, main.TOKENS_FILE, main.PRINCIPALS_FILE, main.CAPABILITIES_FILE,
                 main.RESOURCES_FILE, main.SECRETS_FILE, main.ALERTS_FILE)
        return {str(path.name): main.read_json(path, None) for path in files}


class SweepTests(PermissionCase):
    def sweep(self, headers, problem, skip=PUBLIC):
        """Calls every route and lists the answers for which ``problem(method, path, response)`` is true."""
        found, count = [], 0
        for method, path, operation in self.routes():
            if (method, path) in skip:
                continue
            count += 1
            response = self.call(method, path, operation, headers)
            if problem(method, path, response):
                found.append(f"{method} {path} -> {response.status_code} {response.text[:160]}")
        self.assertGreater(count, 380, "the sweep must cover the whole API")
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def leaks(self, response):
        return response.status_code < 300 and (self.item["id"] in response.text or "secretapp" in response.text.lower())

    def only_echo(self, response):
        """A secret rotation lists the ids it was given and refuses each one."""
        results = response.json().get("results") if response.headers["content-type"].startswith("application/json") and response.text[0] == "{" else None
        return bool(results) and isinstance(results, list) and all(row.get("error") == "Asset not found" and not row.get("updated") for row in results)

    def test_no_route_answers_without_a_credential(self):
        self.client.headers.pop("X-Admin-Key", None)
        self.sweep({}, lambda method, path, response: response.status_code != 401, PUBLIC | SANDBOX)

    def test_a_viewer_changes_nothing(self):
        before = self.state()
        self.sweep(self.viewer, lambda method, path, response: response.status_code >= 500 or (
            response.status_code < 400 and path not in OWN_SESSION and not section_access.is_read(method, path)))
        self.assertEqual(self.state(), before)

    def test_another_team_sees_and_changes_nothing(self):
        before = self.state()
        self.sweep(self.stranger, lambda method, path, response: response.status_code >= 500 or (
            self.leaks(response) and not self.only_echo(response)))
        self.assertEqual(self.state(), before)

    def test_an_agent_key_opens_only_the_agent_routes(self):
        self.sweep(self.agent, lambda method, path, response: response.status_code not in (401, 403, 404) and "/agent/" not in path
                   and not path.endswith("/heartbeat") and path != "/api/sandbox")

    def test_a_team_without_any_area_gets_no_data(self):
        self.ok(self.client.put("/api/teams/delivery-a", json={"name": "Delivery A", "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "team-a"}],
                                                                "sections": {name: "none" for name in section_access.IDS}}))
        self.sweep(self.manager, lambda method, path, response: self.leaks(response))



if __name__ == "__main__":
    unittest.main()
