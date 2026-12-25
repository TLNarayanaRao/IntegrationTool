"""Control Plane audit, 19 December 2026 (second pass): route security sweeps,
tenant isolation, health disclosure, credential throttling, webhook SSRF,
legacy alert growth and deployment backup round trips."""
import io
import json
import socket
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from administrator.app import main, notifications
from administrator.tests.test_audit_fixes import package_bytes
from administrator.tests.test_control_plane_audit_runtime import ControlPlaneAuditBase

class PathValues(dict):
    def __missing__(self, key):  # parameters of routes added later default to an unknown id
        return "x"


PATH_VALUES = PathValues({"deployment_id": "x", "artifact": "orders", "version": "1.2.3", "environment": "dev", "team_id": "x",
               "plane_id": "x", "machine_id": "x", "task_id": "main", "instance_id": "x-1", "action": "stop",
               "token_id": "x", "alert_id": "x", "capability_id": "x", "resource_id": "x", "principal_id": "x",
               "library_id": "x", "asset_type": "deployment", "asset_id": "x", "rollout_id": "x", "promotion_id": "x",
               "slo_id": "x", "rule_id": "x", "incident_id": "x", "channel_id": "x", "window_id": "x", "item_id": "x",
               "name": "x", "correlation_id": "x"})


def api_routes():
    """Every API route, including routers mounted with include_router.

    FastAPI 0.14x wraps included routers in one ``_IncludedRouter`` entry, so a
    plain ``app.routes`` scan silently skipped every /api/production route."""
    for route in main.app.routes:
        nested = getattr(getattr(route, "original_router", None), "routes", None)
        for item in nested if nested is not None else [route]:
            if getattr(item, "path", "").startswith("/api/"):
                yield item


class TwoTeams(ControlPlaneAuditBase):
    def two_teams(self):
        tokens, deployments = {}, {}
        for team in ("blue", "red"):
            plane = f"{team}plane"
            self.assertEqual(self.client.post("/api/data-planes", json={"id": plane, "name": plane, "type": "agent", "namespaces": ["ns"],
                                                                        "provisionRuntime": True}).status_code, 200)
            created = self.client.post("/api/teams", json={"id": team, "name": team, "namespaceScopes": [{"dataPlaneId": plane, "namespace": "ns"}],
                                                           "initialAccessKey": {"name": f"{team}-manager", "roles": ["Application Manager"]}})
            self.assertEqual(created.status_code, 200, created.text)
            tokens[team] = {"X-Admin-Key": created.json()["initialAccessKey"]["token"]}
            self.assertEqual(self.client.post(f"/api/packages?teamId={team}", files={"file": ("o.mpkg", package_bytes(), "application/zip")}).status_code, 200)
            response = self.client.post("/api/deployments", json={"packageId": "orders:1.2.3", "teamId": team, "environment": "dev",
                                                                  "dataPlaneId": plane, "namespace": "ns", "secrets": {"DB_PASSWORD": "x"}})
            self.assertEqual(response.status_code, 200, response.text)
            deployments[team] = response.json()
        return tokens, deployments


class RouteSweepTests(TwoTeams):
    def test_route_inventory_includes_the_production_router(self):
        paths = {route.path for route in api_routes()}
        self.assertIn("/api/production/rollouts", paths)
        self.assertIn("/api/production/backups/restore", paths)

    def test_every_route_except_health_requires_a_credential(self):
        checked = 0
        for route in api_routes():
            for method in getattr(route, "methods", set()) - {"HEAD"}:
                path = route.path.format_map(PATH_VALUES)
                response = self.client.request(method, path, headers={"X-Admin-Key": ""}, json={})
                checked += 1
                if route.path == "/api/health":
                    self.assertEqual(response.status_code, 200)
                elif route.path in main.PUBLIC_API_PATHS:
                    # Directory sign-in: the realm list and the login form itself (see test_realms_ldap).
                    self.assertIn(route.path, {"/api/auth/login", "/api/auth/realms"})
                    self.assertNotEqual(response.status_code, 500)
                elif route.path.startswith("/api/sandbox") and route.path != "/api/sandbox-access":
                    # Sandbox deployments need no sign-in, and are off until the Admin turns them on.
                    self.assertIn((method, route.path), {("GET", "/api/sandbox"), ("GET", "/api/sandbox/deployments"),
                                                         ("GET", "/api/sandbox/deployments/{deployment_id}"), ("POST", "/api/sandbox/deployments")})
                    if route.path == "/api/sandbox":
                        self.assertEqual((response.status_code, response.json()["enabled"], set(response.json())), (200, False, {"enabled", "detail"}))
                    else:
                        self.assertEqual(response.status_code, 403, f"{method} {route.path} answered {response.status_code}")
                else:
                    self.assertEqual(response.status_code, 401, f"{method} {route.path} answered {response.status_code}")
        self.assertGreater(checked, 120)

    def test_viewer_cannot_change_anything_on_any_route_including_production(self):
        self.remote_plane()
        team = self.client.post("/api/teams", json={"id": "green", "name": "Green", "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "orders"}],
                                                    "initialAccessKey": {"name": "viewer", "roles": ["Application Viewer"]}})
        viewer = {"X-Admin-Key": team.json()["initialAccessKey"]["token"]}
        self.client.post("/api/packages?teamId=green", files={"file": ("o.mpkg", package_bytes(), "application/zip")})
        item = self.client.post("/api/deployments", json={"packageId": "orders:1.2.3", "teamId": "green", "environment": "dev",
                                                          "dataPlaneId": "remote", "namespace": "orders", "secrets": {"DB_PASSWORD": "x"}}).json()
        values = PathValues({**PATH_VALUES, "deployment_id": item["id"], "asset_id": item["id"], "team_id": "green", "plane_id": "remote"})
        before = main.DEPLOYMENTS_FILE.read_bytes()
        production = 0
        for route in api_routes():
            for method in getattr(route, "methods", set()) - {"GET", "HEAD"}:
                response = self.client.request(method, route.path.format_map(values), headers=viewer, json={})
                production += route.path.startswith("/api/production/")
                self.assertGreaterEqual(response.status_code, 400, f"{method} {route.path} returned {response.status_code}")
        self.assertGreater(production, 25)
        self.assertEqual(main.DEPLOYMENTS_FILE.read_bytes(), before)

    def test_no_get_route_shows_another_teams_deployment(self):
        tokens, deployments = self.two_teams()
        red = deployments["red"]
        # A change freeze scoped to red's deployment must not reveal it to blue.
        start = datetime.now(timezone.utc) - timedelta(minutes=1)
        self.assertEqual(self.client.post("/api/production/maintenance-windows", json={
            "name": "red freeze", "startsAt": start.isoformat(), "endsAt": (start + timedelta(hours=1)).isoformat(),
            "deploymentIds": [red["id"]], "dataPlaneIds": ["redplane"], "freezeChanges": True}).status_code, 200)
        values = PathValues({**PATH_VALUES, "deployment_id": red["id"], "asset_id": red["id"], "team_id": "red", "plane_id": "redplane"})
        for route in api_routes():
            if "GET" not in getattr(route, "methods", set()):
                continue
            response = self.client.get(route.path.format_map(values), headers=tokens["blue"])
            self.assertNotIn(red["id"], response.text, f"GET {route.path} leaks red's deployment to blue")
            self.assertNotIn("redplane", response.text if route.path != "/api/session" else "", f"GET {route.path} leaks red's machine")
        # Technology still sees the full window.
        windows = self.client.get("/api/production/maintenance-windows").json()
        self.assertEqual(windows[0]["deploymentIds"], [red["id"]])


class HealthDisclosureTests(ControlPlaneAuditBase):
    def test_anonymous_health_is_a_cheap_liveness_answer(self):
        self.deploy()
        with patch.object(main, "package_inventory", side_effect=AssertionError("inventory scanned")):
            anonymous = self.client.get("/api/health", headers={"X-Admin-Key": ""})
        self.assertEqual(anonymous.status_code, 200)
        body = anonymous.json()
        self.assertEqual((body["status"], body["component"]), ("ok", "mina-control-plane"))
        for private in ("deployments", "failedDeployments", "packages", "dataPlanes", "capabilities"):
            self.assertNotIn(private, body)
        detailed = self.client.get("/api/health").json()
        self.assertEqual(detailed["deployments"], 1)
        self.assertIn("runtimeAdapterConfigured", detailed)


class CredentialThrottleTests(ControlPlaneAuditBase):
    def setUp(self):
        super().setUp()
        main.FAILED_AUTH.clear()
        self.addCleanup(main.FAILED_AUTH.clear)

    def test_a_revoked_key_presented_repeatedly_never_locks_the_address(self):
        for _ in range(main.FAILED_AUTH_LIMIT * 2):
            self.assertEqual(self.client.get("/api/session", headers={"X-Admin-Key": "revoked"}).status_code, 401)
        self.assertEqual(self.client.get("/api/session").status_code, 200)

    def test_repeated_wrong_keys_are_throttled_per_client(self):
        for index in range(main.FAILED_AUTH_LIMIT):
            self.assertEqual(self.client.get("/api/session", headers={"X-Admin-Key": f"guess-{index}"}).status_code, 401)
        blocked = self.client.get("/api/session", headers={"X-Admin-Key": "guess-next"})
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked.headers)
        # Even the right key waits until the window ends: a guesser cannot test it.
        self.assertEqual(self.client.get("/api/session").status_code, 429)
        # Requests without a credential (a console before sign-in) are not counted.
        main.FAILED_AUTH.clear()
        for _ in range(main.FAILED_AUTH_LIMIT + 5):
            self.assertEqual(self.client.get("/api/session", headers={"X-Admin-Key": ""}).status_code, 401)
        self.assertEqual(self.client.get("/api/session").status_code, 200)

    def test_throttle_window_expires(self):
        for index in range(main.FAILED_AUTH_LIMIT + 1):
            self.client.get("/api/session", headers={"X-Admin-Key": f"guess-{index}"})
        self.assertEqual(self.client.get("/api/session").status_code, 429)
        for client in list(main.FAILED_AUTH):
            main.FAILED_AUTH[client] = {key: stamp - main.FAILED_AUTH_WINDOW_SECONDS - 1 for key, stamp in main.FAILED_AUTH[client].items()}
        self.assertEqual(self.client.get("/api/session").status_code, 200)


class WebhookRebindingTests(unittest.TestCase):
    def test_connection_uses_the_validated_address_not_a_second_lookup(self):
        answers = [[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))],
                   [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 80))]]
        calls = []

        def lookup(host, port, *args, **kwargs):
            calls.append(host)  # a rebinding resolver: public first, metadata afterwards
            return answers[0] if len(calls) == 1 else answers[1]

        def connect(address, *args, **kwargs):
            raise ConnectionRefusedError(f"would connect to {address[0]}")

        with patch.object(notifications.socket, "getaddrinfo", side_effect=lookup), \
                patch.object(notifications.socket, "create_connection", side_effect=connect) as created:
            with self.assertRaises(notifications.DeliveryError) as raised:
                notifications._post("http://rebind.example/hook", b"{}", {})
        self.assertFalse(any("169.254" in str(call.args[0][0]) for call in created.call_args_list), created.call_args_list)
        self.assertTrue(all(call.args[0][0] == "93.184.216.34" for call in created.call_args_list))
        self.assertIn("Connection failed", str(raised.exception))

    def test_ipv4_mapped_and_nat64_metadata_addresses_are_blocked(self):
        for address in ("::ffff:169.254.169.254", "0.0.0.0", "fe80::1", "64:ff9b::a9fe:a9fe"):
            self.assertTrue(notifications.blocked_address(address), address)
        self.assertFalse(notifications.blocked_address("10.1.2.3"))


class LegacyAlertGrowthTests(ControlPlaneAuditBase):
    def test_identical_alert_rules_are_rejected_and_the_count_is_capped(self):
        body = {"type": "resource-threshold", "metric": "cpuPercent", "threshold": 20, "name": "High CPU"}
        self.assertEqual(self.client.post("/api/alerts", json=body).status_code, 200)
        duplicate = self.client.post("/api/alerts", json=body)
        self.assertEqual(duplicate.status_code, 409, duplicate.text)
        main.write_json(main.ALERTS_FILE, [{"id": str(index), "type": "failed-deployment", "threshold": index + 1}
                                          for index in range(main.LEGACY_ALERT_LIMIT)])
        self.assertEqual(self.client.post("/api/alerts", json={"type": "failed-deployment", "threshold": 99999}).status_code, 409)


class DeploymentBackupTests(ControlPlaneAuditBase):
    def test_backup_of_a_legacy_record_without_data_plane_id_restores(self):
        item = self.deploy()
        deployments = main.read_json(main.DEPLOYMENTS_FILE, [])
        deployments[0].pop("dataPlaneId")  # records written before data planes existed
        main.write_json(main.DEPLOYMENTS_FILE, deployments)
        backup = self.client.get(f"/api/deployments/{item['id']}/backup")
        self.assertEqual(backup.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(backup.content)) as archive:
            self.assertEqual(json.loads(archive.read("deployment-state.json"))["dataPlaneId"], "localhost")
        restored = self.client.post(f"/api/deployments/{item['id']}/restore", files={"file": ("b.zip", backup.content, "application/zip")})
        self.assertEqual(restored.status_code, 200, restored.text)

    def test_backup_never_contains_two_state_documents(self):
        item = self.deploy()
        (main.PACKAGES_DIR / item["packageStoragePath"] / "deployment-state.json").write_text("{}")
        backup = self.client.get(f"/api/deployments/{item['id']}/backup")
        with zipfile.ZipFile(io.BytesIO(backup.content)) as archive:
            names = archive.namelist()
        self.assertEqual(names.count("deployment-state.json"), 1)
        self.assertFalse(any(name.rsplit("/", 1)[-1].startswith(".") for name in names), names)
        restored = self.client.post(f"/api/deployments/{item['id']}/restore", files={"file": ("b.zip", backup.content, "application/zip")})
        self.assertEqual(restored.status_code, 200, restored.text)


class TestIsolationTests(unittest.TestCase):
    def test_every_suite_keeps_all_state_files_in_its_temporary_directory(self):
        """test_administrator left ALERTS_FILE on the real administrator/data, so
        each run added another "High CPU" rule there (89 on one dev box)."""
        from administrator.tests import test_administrator, test_audit_fixes, test_control_plane_audit_runtime, test_production_runtime
        bases = [test_administrator.AdministratorTests, test_audit_fixes.ControlPlaneAuditTests,
                 test_control_plane_audit_runtime.ControlPlaneAuditBase, test_production_runtime.ProductionTestCase]
        names = [name for name in dir(main) if name.endswith("_FILE") and isinstance(getattr(main, name), main.Path)]
        self.assertIn("ALERTS_FILE", names)
        for base in bases:
            case = base("run")
            case.setUp()
            try:
                for name in names:
                    self.assertEqual(getattr(main, name).parent, main.DATA_DIR, f"{base.__name__} leaves {name} outside its data dir")
            finally:
                case.tearDown()
                case.doCleanups()


if __name__ == "__main__":
    unittest.main()
