"""Control Plane audit (19 December 2026): state durability, agent hot paths,
lifecycle orphans, alerts, metrics retention and route RBAC."""
import json
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from administrator.app import activity_metrics, main
from administrator.tests.test_audit_fixes import package_bytes


class ControlPlaneAuditBase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        main.DATA_DIR = root
        main.PACKAGES_DIR, main.STAGING_DIR, main.LOGS_DIR = root / "packages", root / "staging", root / "logs"
        main.DEPLOYMENTS_FILE, main.PACKAGES_FILE = root / "deployments.json", root / "packages.json"
        main.MACHINES_FILE, main.SECRETS_FILE = root / "machines.json", root / "secrets.json"
        main.AUDIT_FILE, main.KEY_FILE = root / "audit.json", root / ".secret.key"
        main.CAPABILITIES_FILE, main.RESOURCES_FILE, main.PRINCIPALS_FILE = root / "capabilities.json", root / "resources.json", root / "principals.json"
        main.TEAMS_FILE, main.TOKENS_FILE = root / "teams.json", root / "access-tokens.json"
        main.REVISIONS_FILE = root / "revisions.json"
        main.TELEMETRY_FILE = root / "telemetry-history.json"
        main.ALERTS_FILE = root / "alerts.json"
        main.PROCESS_STATES_FILE = root / "process-states.json"
        for name, value in (("API_KEY", "admin-test-key"), ("ALLOW_ADMIN_KEY_FOR_AGENTS", False),
                            ("ALLOW_DELIVERY_TEAMS_ON_LOCALHOST", False)):
            patcher = patch.object(main, name, value); patcher.start(); self.addCleanup(patcher.stop)
        main.RUNTIME_COMMAND = f'"{sys.executable}" -c "import time; time.sleep(60)"'
        main.REPORT_PERSISTED.clear()
        self.client_context = TestClient(main.app, base_url="http://localhost", client=("127.0.0.1", 50000),
                                         headers={"X-Admin-Key": "admin-test-key"})
        self.client = self.client_context.__enter__()

    def tearDown(self):
        for deployment in main.read_json(main.DEPLOYMENTS_FILE, []):
            main.terminate_instances(deployment, force=True)
        self.client_context.__exit__(None, None, None)
        self.temporary.cleanup()

    def remote_plane(self, plane_id="remote"):
        response = self.client.post("/api/data-planes", json={"id": plane_id, "name": plane_id, "type": "agent",
                                                              "namespaces": ["orders"], "provisionRuntime": True})
        self.assertEqual(response.status_code, 200, response.text)
        return {"X-Control-Plane-Key": response.json()["agentKey"]}

    def deploy(self, **target):
        upload = self.client.post("/api/packages", files={"file": ("orders.mpkg", package_bytes(), "application/zip")})
        self.assertIn(upload.status_code, (200, 409), upload.text)
        body = {"packageId": "orders:1.2.3", "environment": "dev", "secrets": {"DB_PASSWORD": "fixture"}, **target}
        response = self.client.post("/api/deployments", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def stored(self, deployment_id):
        return next(item for item in main.read_json(main.DEPLOYMENTS_FILE, []) if item["id"] == deployment_id)


class StateDurabilityTests(ControlPlaneAuditBase):
    def test_torn_state_file_recovers_last_good_copy_instead_of_empty_state(self):
        main.write_json(main.DEPLOYMENTS_FILE, [{"id": "first"}])
        main.write_json(main.DEPLOYMENTS_FILE, [{"id": "first"}, {"id": "second"}])
        # Power loss after the rename but before the data reached the disk.
        main.DEPLOYMENTS_FILE.write_bytes(b"")
        with self.assertLogs("administrator.app.main", level="ERROR"):
            recovered = main.read_json(main.DEPLOYMENTS_FILE, [])
        self.assertEqual(recovered, [{"id": "first"}])
        quarantined = list(main.DATA_DIR.glob("deployments.json.corrupt-*"))
        self.assertEqual(len(quarantined), 1)

    def test_corrupt_state_without_backup_is_quarantined_not_overwritten_silently(self):
        main.DEPLOYMENTS_FILE.write_text('[{"id": "half', encoding="utf-8")
        with self.assertLogs("administrator.app.main", level="ERROR"):
            self.assertEqual(main.read_json(main.DEPLOYMENTS_FILE, []), [])
        self.assertEqual(len(list(main.DATA_DIR.glob("deployments.json.corrupt-*"))), 1)

    def test_writes_are_flushed_before_rename(self):
        with patch.object(main.os, "fsync", wraps=main.os.fsync) as fsync:
            main.write_json(main.MACHINES_FILE, [{"id": "x"}])
        self.assertGreaterEqual(fsync.call_count, 1)
        self.assertEqual(main.read_json(main.MACHINES_FILE, []), [{"id": "x"}])

    def test_large_state_files_are_written_compactly(self):
        value = [{"id": str(index), "message": "x" * 200} for index in range(1000)]
        main.write_json(main.DEPLOYMENTS_FILE, value)
        self.assertNotIn(b"\n  ", main.DEPLOYMENTS_FILE.read_bytes())
        self.assertEqual(main.read_json(main.DEPLOYMENTS_FILE, []), value)

    def test_stale_temporary_files_are_removed_at_startup(self):
        stale = main.DATA_DIR / f".{'a' * 32}.tmp"
        stale.write_bytes(b"partial")
        main.remove_stale_temporary_files()
        self.assertFalse(stale.exists())


class AgentHotPathTests(ControlPlaneAuditBase):
    def test_unchanged_agent_reports_do_not_rewrite_deployments_file(self):
        agent = self.remote_plane()
        item = self.deploy(dataPlaneId="remote", namespace="orders")
        self.client.post(f"/api/deployments/{item['id']}/start")
        generation = self.stored(item["id"])["runtimeGeneration"]
        report = {"state": "RUNNING", "runtimeGeneration": generation, "instances": [{"id": "abc-1", "state": "RUNNING", "rssBytes": 1}],
                  "health": {"status": "HEALTHY", "message": "ok"}}
        url = f"/api/data-planes/remote/agent/deployments/{item['id']}/report"
        self.assertEqual(self.client.post(url, headers=agent, json=report).status_code, 200)
        with patch.object(main, "write_json", wraps=main.write_json) as writes:
            for usage in range(2, 6):  # volatile telemetry only
                report["instances"][0]["rssBytes"] = usage
                self.assertEqual(self.client.post(url, headers=agent, json=report).status_code, 200)
            written = [call.args[0] for call in writes.call_args_list]
        self.assertNotIn(main.DEPLOYMENTS_FILE, written)
        # A real state change is persisted immediately.
        report["health"] = {"status": "DEGRADED", "message": "slow"}
        self.client.post(url, headers=agent, json=report)
        self.assertEqual(self.stored(item["id"])["healthReport"]["status"], "DEGRADED")

    def test_coalesced_reports_still_persist_before_health_goes_stale(self):
        agent = self.remote_plane()
        item = self.deploy(dataPlaneId="remote", namespace="orders")
        self.client.post(f"/api/deployments/{item['id']}/start")
        generation = self.stored(item["id"])["runtimeGeneration"]
        url = f"/api/data-planes/remote/agent/deployments/{item['id']}/report"
        report = {"state": "RUNNING", "runtimeGeneration": generation, "health": {"status": "HEALTHY", "message": "ok"}}
        self.client.post(url, headers=agent, json=report)
        main.REPORT_PERSISTED[item["id"]] = (main.REPORT_PERSISTED[item["id"]][0], time.monotonic() - main.REPORT_PERSIST_SECONDS - 1)
        before = self.stored(item["id"])["healthReport"]["checkedAt"]
        time.sleep(0.01)
        self.client.post(url, headers=agent, json=report)
        self.assertNotEqual(self.stored(item["id"])["healthReport"]["checkedAt"], before)

    def test_remote_logs_are_kept_out_of_the_deployment_inventory(self):
        agent = self.remote_plane()
        item = self.deploy(dataPlaneId="remote", namespace="orders")
        self.client.post(f"/api/deployments/{item['id']}/start")
        generation = self.stored(item["id"])["runtimeGeneration"]
        self.client.post(f"/api/data-planes/remote/agent/deployments/{item['id']}/report", headers=agent,
                         json={"state": "RUNNING", "runtimeGeneration": generation,
                               "logs": [{"instanceId": "abc-1", "lines": ["first", "second"]}]})
        self.assertNotIn("remoteLogs", self.stored(item["id"]))
        listed = self.client.get("/api/deployments").json()
        self.assertNotIn("remoteLogs", listed[0])
        logs = self.client.get(f"/api/deployments/{item['id']}/logs?lines=1").json()
        self.assertEqual(logs, [{"instanceId": "abc-1", "lines": ["second"]}])

    def test_legacy_remote_logs_stored_in_the_record_are_still_served(self):
        self.remote_plane()
        item = self.deploy(dataPlaneId="remote", namespace="orders")
        deployments = main.read_json(main.DEPLOYMENTS_FILE, [])
        deployments[0]["remoteLogs"] = [{"instanceId": "old-1", "lines": ["legacy"]}]
        main.write_json(main.DEPLOYMENTS_FILE, deployments)
        logs = self.client.get(f"/api/deployments/{item['id']}/logs").json()
        self.assertEqual(logs, [{"instanceId": "old-1", "lines": ["legacy"]}])

    def test_heartbeat_writes_the_machine_inventory_once(self):
        agent = self.remote_plane()
        with patch.object(main, "write_json", wraps=main.write_json) as writes:
            self.assertEqual(self.client.post("/api/data-planes/remote/heartbeat", headers=agent, json={"cpuPercent": 3}).status_code, 200)
        self.assertEqual([call.args[0] for call in writes.call_args_list].count(main.MACHINES_FILE), 1)
        self.assertEqual(main.read_json(main.MACHINES_FILE, [])[-1]["status"], "ONLINE")

    def test_unchanged_heartbeat_health_reports_do_not_rewrite_deployments(self):
        agent = self.remote_plane()
        item = self.deploy(dataPlaneId="remote", namespace="orders")
        body = {"deploymentHealth": [{"deploymentId": item["id"], "status": "HEALTHY", "message": "fine"}]}
        self.client.post("/api/data-planes/remote/heartbeat", headers=agent, json=body)
        with patch.object(main, "write_json", wraps=main.write_json) as writes:
            self.client.post("/api/data-planes/remote/heartbeat", headers=agent, json=body)
        self.assertNotIn(main.DEPLOYMENTS_FILE, [call.args[0] for call in writes.call_args_list])

    def test_request_metrics_use_route_templates_not_concrete_ids(self):
        self.remote_plane()
        item = self.deploy(dataPlaneId="remote", namespace="orders")
        self.client.get(f"/api/deployments/{item['id']}")
        self.client.get("/api/deployments/does-not-exist")
        routes = main.REQUEST_METRICS["routes"]
        self.assertIn("GET /api/deployments/{deployment_id}", routes)
        self.assertFalse(any(item["id"] in key for key in routes))


class LifecycleOrphanTests(ControlPlaneAuditBase):
    def failed_local_with_live_worker(self):
        item = self.deploy()
        started = self.client.post(f"/api/deployments/{item['id']}/start")
        self.assertEqual(started.status_code, 200, started.text)
        deployments = main.read_json(main.DEPLOYMENTS_FILE, [])
        deployments[0]["state"] = "FAILED"  # e.g. one of several workers exited
        main.write_json(main.DEPLOYMENTS_FILE, deployments)
        worker = deployments[0]["instances"][0]
        self.assertTrue(main.instance_running(worker))
        return item, worker

    def test_start_from_failed_stops_surviving_workers_first(self):
        item, worker = self.failed_local_with_live_worker()
        process = main.PROCESS_HANDLES[worker["id"]]
        response = self.client.post(f"/api/deployments/{item['id']}/start")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNotNone(process.poll(), "the surviving worker was orphaned")

    def test_stop_is_allowed_for_a_failed_deployment(self):
        item, worker = self.failed_local_with_live_worker()
        response = self.client.post(f"/api/deployments/{item['id']}/stop")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.stored(item["id"])["state"], "STOPPED")
        self.assertFalse(main.instance_running(worker))

    def test_move_and_restore_refuse_while_local_workers_are_alive(self):
        item, _ = self.failed_local_with_live_worker()
        self.remote_plane()
        moved = self.client.post(f"/api/deployments/{item['id']}/move", json={"dataPlaneId": "remote", "namespace": "orders"})
        self.assertEqual(moved.status_code, 409, moved.text)
        self.assertIn("still running", moved.json()["detail"])
        backup = self.client.get(f"/api/deployments/{item['id']}/backup")
        restored = self.client.post(f"/api/deployments/{item['id']}/restore", files={"file": ("b.zip", backup.content, "application/zip")})
        self.assertEqual(restored.status_code, 409, restored.text)

    def test_move_to_another_plane_clears_reports_from_the_previous_plane(self):
        agent = self.remote_plane()
        self.remote_plane("second")
        item = self.deploy(dataPlaneId="remote", namespace="orders")
        self.client.post(f"/api/deployments/{item['id']}/start")
        generation = self.stored(item["id"])["runtimeGeneration"]
        self.client.post(f"/api/data-planes/remote/agent/deployments/{item['id']}/report", headers=agent, json={
            "state": "RUNNING", "runtimeGeneration": generation, "instances": [{"id": "abc-1", "state": "RUNNING"}],
            "health": {"status": "HEALTHY", "message": "on remote"}, "logs": [{"instanceId": "abc-1", "lines": ["x"]}]})
        self.client.post(f"/api/deployments/{item['id']}/stop")
        moved = self.client.post(f"/api/deployments/{item['id']}/move", json={"dataPlaneId": "second", "namespace": "orders"})
        self.assertEqual(moved.status_code, 200, moved.text)
        record = self.stored(item["id"])
        self.assertEqual(record["instances"], [])
        self.assertNotIn("healthReport", record)
        self.assertEqual(self.client.get(f"/api/deployments/{item['id']}/logs").json(), [])

    def test_data_plane_update_validates_namespace_ids(self):
        self.remote_plane()
        for namespaces in ([], ["bad/name"], ["<script>"]):
            response = self.client.put("/api/data-planes/remote", json={"name": "remote", "type": "agent", "namespaces": namespaces})
            self.assertEqual(response.status_code, 400, (namespaces, response.text))


class AlertTests(ControlPlaneAuditBase):
    def test_invalid_thresholds_are_rejected_with_400(self):
        for threshold in ("abc", "nan", "inf", None, [1]):
            response = self.client.post("/api/alerts", json={"type": "failed-deployment", "threshold": threshold})
            self.assertEqual(response.status_code, 400, (threshold, response.text))

    def test_alert_evaluation_records_transitions_and_does_not_rewrite_on_every_read(self):
        created = self.client.post("/api/alerts", json={"type": "offline-data-plane", "threshold": 1, "name": "planes"}).json()
        first = next(item for item in self.client.get("/api/alerts").json() if item["id"] == created["id"])
        self.assertEqual(first["state"], "OK")
        self.assertIn("lastTransitionAt", first)
        with patch.object(main, "write_json", wraps=main.write_json) as writes:
            self.client.get("/api/alerts")
        self.assertNotIn(main.ALERTS_FILE, [call.args[0] for call in writes.call_args_list])
        self.remote_plane()  # REGISTERED, not ONLINE -> counts as offline
        firing = next(item for item in self.client.get("/api/alerts").json() if item["id"] == created["id"])
        self.assertEqual((firing["state"], firing["previousState"]), ("FIRING", "OK"))
        self.assertEqual(main.read_json(main.ALERTS_FILE, [])[0]["state"], "FIRING")

    def test_alert_evaluation_scales_linearly(self):
        self.remote_plane()
        rules = [{"id": f"a{index}", "name": "n", "type": "unhealthy-application", "threshold": 1,
                  "dataPlaneId": "remote" if index % 2 else None, "enabled": True} for index in range(2000)]
        main.write_json(main.ALERTS_FILE, rules)
        deployments = [{"id": f"d{index}", "state": "RUNNING", "dataPlaneId": "remote", "teamId": main.TECHNOLOGY_TEAM_ID,
                        "healthReport": {"status": "HEALTHY", "checkedAt": main.now()}} for index in range(300)]
        main.write_json(main.DEPLOYMENTS_FILE, deployments)
        with patch.object(main, "deployment_health", wraps=main.deployment_health) as health:
            values = self.client.get("/api/alerts").json()
        self.assertEqual(len(values), 2000)
        self.assertLessEqual(health.call_count, 300)


class MetricsRetentionTests(ControlPlaneAuditBase):
    def seed(self, deployment_id, rows):
        path = main.metrics_path()
        activity_metrics.set_enabled(path, deployment_id, True, "2000-01-01T00:00:00.000000+00:00")
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.executemany("INSERT INTO timings (deployment,time,instance,task,activity,name,type,operation,correlation,failed,duration) "
                             "VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
        return path

    def test_summary_totals_cover_every_group_not_only_the_first_200(self):
        rows = [("d", "2026-06-01T00:00:00.000000+00:00", "i", "t", f"a{index}", "n", "x", "o", "c", index % 2, 1.0)
                for index in range(450)]
        path = self.seed("d", rows)
        report = activity_metrics.summary(path, "d", None, None)
        self.assertEqual((report["count"], report["failed"], len(report["activities"]), report["truncated"]), (450, 225, 200, True))

    def test_retention_prunes_old_timings_and_deleted_deployments(self):
        path = self.seed("keep", [("keep", "2000-01-01T00:00:00.000000+00:00", "i", "t", "a", "n", "x", "o", "c", 0, 1.0),
                                  ("keep", "2999-01-01T00:00:00.000000+00:00", "i", "t", "a", "n", "x", "o", "c", 0, 1.0)])
        removed = activity_metrics.prune(path, "2026-01-01T00:00:00.000000+00:00")
        self.assertEqual(removed, 1)
        activity_metrics.purge_deployment(path, "keep")
        self.assertEqual(activity_metrics.summary(path, "keep", None, None)["count"], 0)
        self.assertFalse(activity_metrics.settings(path, "keep")["hasHistory"])

    def test_deleting_an_application_purges_its_metrics(self):
        item = self.deploy()
        self.seed(item["id"], [(item["id"], "2026-06-01T00:00:00.000000+00:00", "i", "t", "a", "n", "x", "o", "c", 0, 1.0)])
        self.assertEqual(self.client.post(f"/api/deployments/{item['id']}/undeploy").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/deployments/{item['id']}").status_code, 200)
        self.assertEqual(activity_metrics.summary(main.metrics_path(), item["id"], None, None)["count"], 0)


class RouteAuthorizationTests(ControlPlaneAuditBase):
    def test_application_viewer_cannot_change_anything_on_any_route(self):
        self.remote_plane()
        team = self.client.post("/api/teams", json={"id": "blue", "name": "Blue", "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "orders"}],
                                                    "initialAccessKey": {"name": "viewer", "roles": ["Application Viewer"]}})
        self.assertEqual(team.status_code, 200, team.text)
        viewer = {"X-Admin-Key": team.json()["initialAccessKey"]["token"]}
        upload = self.client.post("/api/packages?teamId=blue", files={"file": ("orders.mpkg", package_bytes(), "application/zip")})
        self.assertEqual(upload.status_code, 200, upload.text)
        item = self.client.post("/api/deployments", json={"packageId": "orders:1.2.3", "teamId": "blue", "environment": "dev",
                                                          "dataPlaneId": "remote", "namespace": "orders",
                                                          "secrets": {"DB_PASSWORD": "fixture"}}).json()
        values = {"deployment_id": item["id"], "artifact": "orders", "version": "1.2.3", "environment": "dev", "team_id": "blue",
                  "plane_id": "remote", "machine_id": "remote", "task_id": "main", "instance_id": "x-1", "action": "stop",
                  "token_id": "x", "alert_id": "x", "capability_id": "x", "resource_id": "x", "principal_id": "x",
                  "library_id": "x", "asset_type": "deployment", "asset_id": item["id"]}
        before = main.DEPLOYMENTS_FILE.read_bytes()
        checked = 0
        for route in main.app.routes:
            methods = getattr(route, "methods", set()) - {"GET", "HEAD"}
            if not methods or not route.path.startswith("/api/"):
                continue
            path = route.path.format(**values)
            for method in methods:
                response = self.client.request(method, path, headers=viewer, json={})
                checked += 1
                self.assertGreaterEqual(response.status_code, 400, f"{method} {route.path} returned {response.status_code}")
        self.assertGreater(checked, 40)
        self.assertEqual(self.stored(item["id"])["state"], "DEPLOYED")
        self.assertEqual(main.DEPLOYMENTS_FILE.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
