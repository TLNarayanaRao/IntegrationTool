"""Control Plane audit, 19 December 2026 (second pass): performance guards.

These tests count work (file reads, directory scans, SQLite connections)
instead of timing it, so they are stable on slow machines."""
import shutil
from unittest.mock import patch

from administrator.app import activity_metrics, alert_rules, main
from administrator.app import prod_common as pc
from administrator.tests.test_production_runtime import ProductionTestCase


class AgentPollTests(ProductionTestCase):
    def test_agent_poll_reads_the_secret_store_and_key_once(self):
        self.remote_plane()
        self.upload()
        ids = [self.deploy()["id"] for _ in range(4)]
        for deployment_id in ids[:2]:
            activity_metrics.set_enabled(main.metrics_path(), deployment_id, True, "2026-01-01T00:00:00.000000+00:00")
        with patch.object(main, "secret_cipher", wraps=main.secret_cipher) as cipher, \
                patch.object(activity_metrics, "settings", side_effect=AssertionError("one SQLite connection per deployment")):
            records = self.ok(self.client.get("/api/data-planes/remote/agent/deployments", headers=self.agent))
        self.assertEqual(cipher.call_count, 1)
        self.assertEqual({record["id"] for record in records}, set(ids))
        self.assertTrue(all(record["secrets"] == {"DB_PASSWORD": "p"} for record in records))
        self.assertEqual(sum("activityMetricOffsets" in record for record in records), 2)


class PackageScanTests(ProductionTestCase):
    def scans(self):
        original = type(main.PACKAGES_DIR).glob
        return patch.object(type(main.PACKAGES_DIR), "glob", autospec=True, side_effect=lambda path, pattern: original(path, pattern))

    def test_package_store_is_not_rescanned_on_every_request(self):
        self.upload()
        main.package_inventory()
        with self.scans() as glob:
            for _ in range(5):
                main.package_inventory()
        self.assertEqual(glob.call_count, 0)

    def test_hand_copied_packages_are_still_discovered(self):
        self.upload()
        main.package_inventory()
        source = main.PACKAGES_DIR / next(value["storagePath"] for value in main.package_inventory())
        shutil.copytree(source, source.parent / "9.9.9")
        main.PACKAGE_SCAN["at"] = float("-inf")  # the scan interval elapsed
        self.assertIn("orders:9.9.9", {value["packageId"] for value in main.package_inventory()})

    def test_an_upload_or_delete_is_visible_at_once(self):
        self.upload("1.2.3")
        main.package_inventory()
        self.upload("1.2.4")
        self.assertIn("orders:1.2.4", {value["packageId"] for value in main.package_inventory()})


class EvaluationCacheTests(ProductionTestCase):
    def test_alert_evaluation_reads_inventories_once_per_pass(self):
        self.remote_plane()
        self.upload()
        self.deploy()
        for metric in ("deployment-failed", "deployment-unhealthy", "error-rate", "latency-p95"):
            self.ok(self.client.post("/api/production/alert-rules", json={"name": metric, "metric": metric, "threshold": 1}))
        with patch.object(pc, "deployments", wraps=pc.deployments) as loads, \
                patch.object(pc, "metrics_enabled", side_effect=AssertionError("per-deployment SQLite lookup")):
            alert_rules.evaluate()
        self.assertEqual(loads.call_count, 1)

    def test_tracking_counts_collecting_deployments_with_one_query(self):
        self.remote_plane()
        self.upload()
        item = self.deploy()
        activity_metrics.set_enabled(main.metrics_path(), item["id"], True, "2026-01-01T00:00:00.000000+00:00")
        with patch.object(pc, "metrics_enabled", side_effect=AssertionError("per-deployment SQLite lookup")):
            result = self.ok(self.client.get("/api/production/tracking/search"))
        self.assertEqual(result["trackedDeployments"], 1)


class GrowthTests(ProductionTestCase):
    def test_unregistering_a_plane_drops_its_telemetry_history(self):
        self.remote_plane("gone")
        self.ok(self.client.post("/api/data-planes/gone/heartbeat", headers=self.agent, json={"cpuPercent": 5}))
        self.assertIn("gone", main.read_json(main.TELEMETRY_FILE, {}))
        self.ok(self.client.delete("/api/data-planes/gone"))
        self.assertNotIn("gone", main.read_json(main.TELEMETRY_FILE, {}))

    def test_bulk_actions_are_bounded_and_run_once_per_deployment(self):
        self.remote_plane()
        self.upload()
        item = self.deploy()
        result = self.ok(self.client.post("/api/deployments/bulk", json={"action": "restart", "deploymentIds": [item["id"]] * 3}))
        self.assertEqual(len(result["results"]), 1)
        too_many = self.client.post("/api/deployments/bulk", json={"action": "stop", "deploymentIds": [str(index) for index in range(main.BULK_LIMIT + 1)]})
        self.assertEqual(too_many.status_code, 422)
