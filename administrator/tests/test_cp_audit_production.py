"""Control Plane audit, 19 December 2026 (second pass): production runtime
math and lifecycle edge cases (SLO windows, activity statistics, drift,
rollout rollback, audit-ledger tamper evidence, state restore, application
identity of legacy packages)."""
import io
import json
import sqlite3
import zipfile
from contextlib import closing
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from administrator.app import activity_metrics, audit_ledger, cp_backup, main, prod_common, rollouts
from administrator.tests.test_production_runtime import ProductionTestCase, package_bytes


def metric_time(moment):
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds")


def seed_timings(deployment_id, rows):
    """rows: (time, correlation, failed, duration)"""
    path = main.metrics_path()
    activity_metrics.set_enabled(path, deployment_id, True, "2000-01-01T00:00:00.000000+00:00")
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.executemany("INSERT INTO timings (deployment,time,instance,task,activity,name,type,operation,correlation,failed,duration) "
                         "VALUES (?,?,'i','main','a','A','x','o',?,?,?)", [(deployment_id, *row) for row in rows])


def legacy_package(artifact, version):
    """A package exported before manifests carried an applicationId."""
    manifest = {"format": "mina-deployment", "formatVersion": 1, "artifact": artifact, "version": version,
                "applicationName": artifact.title(), "target": "on-prem", "environments": ["dev"],
                "secretKeysByEnvironment": {"dev": ["DB_PASSWORD"]}, "starterTaskIds": ["main"], "includedTaskIds": ["main"]}
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("application/project.json", "{}")
        archive.writestr("application/tasks/main.json", json.dumps({"id": "main", "activities": []}))
        archive.writestr("environments/dev.json", "[]")
    return output.getvalue()


class StatisticsTests(ProductionTestCase):
    def test_activity_window_is_exact_beyond_the_sample_limit(self):
        now = datetime.now(timezone.utc)
        # 100 events; the 10 slowest failed. A sample of the 50 fastest saw none.
        seed_timings("d1", [(metric_time(now - timedelta(seconds=5)), f"c{index}", int(index > 90), float(index))
                            for index in range(1, 101)])
        with patch.object(prod_common, "MAX_SAMPLE_ROWS", 50):
            stats = prod_common.activity_window(["d1"], now - timedelta(minutes=5))
        self.assertEqual((stats["count"], stats["failed"], stats["errorRatePercent"]), (100, 10, 10.0))
        self.assertEqual((stats["p50Ms"], stats["p95Ms"], stats["p99Ms"]), (50.0, 95.0, 99.0))
        empty = prod_common.activity_window(["d1"], now + timedelta(minutes=1))
        self.assertEqual((empty["count"], empty["errorRatePercent"], empty["p95Ms"]), (0, None, None))

    def test_slo_error_budget_uses_the_configured_window(self):
        self.remote_plane()
        self.upload()
        item = self.deploy()
        now = datetime.now(timezone.utc)
        rows = [(metric_time(now - timedelta(minutes=10)), f"good-{index}", 0, 10.0) for index in range(10)]
        rows += [(metric_time(now - timedelta(days=2)), f"bad-{index}", 1, 10.0) for index in range(10)]
        seed_timings(item["id"], rows)
        slo = self.ok(self.client.post("/api/production/slos", json={"name": "Orders", "deploymentId": item["id"],
                                                                    "objectivePercent": 99, "windowDays": 3}))
        self.assertEqual(slo["errorBudget"]["window"], "3d")
        self.assertEqual(slo["errorBudget"]["badJobs"], 10)
        self.assertEqual(slo["status"], "BREACHED")
        self.assertEqual([window["window"] for window in slo["windows"]], ["1h", "6h", "24h", "3d"])

    def test_slo_job_statistics_are_exact_beyond_the_job_limit(self):
        now = datetime.now(timezone.utc)
        seed_timings("d2", [(metric_time(now - timedelta(minutes=1)), f"job-{index}", int(index <= 5), float(index))
                            for index in range(1, 101)])
        from administrator.app import slo
        with patch.object(slo, "MAX_JOBS", 20):
            result = slo.evaluate({"id": "s", "name": "s", "deploymentId": "d2", "objectivePercent": 99, "windowDays": 1,
                                   "latencyThresholdMs": 90})
        hour = result["windows"][0]
        self.assertEqual((hour["jobs"], hour["badJobs"]), (100, 15))  # 5 failed + 10 slower than 90 ms
        self.assertEqual((hour["p50Ms"], hour["p99Ms"]), (50.0, 99.0))
        self.assertFalse(hour["truncated"])


class DriftTests(ProductionTestCase):
    def test_a_stopped_deployment_with_saved_configuration_is_not_restarted_by_reconcile(self):
        self.remote_plane()
        self.upload()
        item = self.deploy()
        self.ok(self.client.put(f"/api/deployments/{item['id']}/configuration", json={"instances": 2, "redeploy": False}))
        self.assertTrue(self.stored(item["id"])["configurationPending"])
        self.ok(self.client.post(f"/api/deployments/{item['id']}/stop"))
        generation = self.stored(item["id"])["runtimeGeneration"]
        self.ok(self.client.post(f"/api/data-planes/remote/agent/deployments/{item['id']}/report", headers=self.agent,
                                 json={"state": "STOPPED", "runtimeGeneration": generation, "instances": []}))
        drift = self.ok(self.client.get("/api/production/drift"))
        self.assertEqual(drift["count"], 0, drift)
        result = self.ok(self.client.post(f"/api/production/drift/{item['id']}/reconcile"))
        self.assertIsNone(result["action"])
        self.assertEqual(self.stored(item["id"])["state"], "STOPPED")


class RolloutRollbackTests(ProductionTestCase):
    def setUp(self):
        super().setUp()
        self.remote_plane()
        for version in ("1.2.3", "1.2.4", "1.2.5"):
            self.upload(version)
        self.first = self.deploy()

    def finished_rollout(self):
        rollout = self.ok(self.client.post("/api/production/rollouts", json={
            "targetPackageId": "orders:1.2.4", "deploymentIds": [self.first["id"]], "strategy": "all-at-once", "bakeSeconds": 0}))
        self.run_ticks()
        self.report(self.first["id"], "HEALTHY")
        self.run_ticks()
        self.assertEqual(self.ok(self.client.get(f"/api/production/rollouts/{rollout['id']}"))["status"], "SUCCEEDED")
        return rollout

    def test_rolling_back_an_old_rollout_never_overwrites_a_later_version(self):
        rollout = self.finished_rollout()
        later = self.ok(self.client.post("/api/production/rollouts", json={
            "targetPackageId": "orders:1.2.5", "deploymentIds": [self.first["id"]], "strategy": "all-at-once", "bakeSeconds": 0}))
        refused = self.client.post(f"/api/production/rollouts/{rollout['id']}/rollback", json={"comment": "old"})
        self.assertEqual(refused.status_code, 409, refused.text)
        self.run_ticks()
        self.report(self.first["id"], "HEALTHY")
        self.run_ticks()
        self.assertEqual(self.ok(self.client.get(f"/api/production/rollouts/{later['id']}"))["status"], "SUCCEEDED")
        self.assertEqual(self.stored(self.first["id"])["packageId"], "orders:1.2.5")
        self.ok(self.client.post(f"/api/production/rollouts/{rollout['id']}/rollback", json={"comment": "old"}))
        self.run_ticks()
        current = self.ok(self.client.get(f"/api/production/rollouts/{rollout['id']}"))
        self.assertEqual(self.stored(self.first["id"])["packageId"], "orders:1.2.5", current["events"])
        self.assertEqual(current["deployments"][self.first["id"]]["status"], "ROLLBACK_SKIPPED")


class LedgerTamperTests(ProductionTestCase):
    def test_truncating_or_deleting_the_ledger_is_detected(self):
        for index in range(5):
            main.audit("test.event", str(index))
        self.assertTrue(audit_ledger.verify()["valid"])
        path = audit_ledger.ledger_file()
        lines = path.read_text(encoding="utf-8").splitlines()
        path.write_text("\n".join(lines[:-2]) + "\n", encoding="utf-8")  # drop the newest two entries
        audit_ledger._TAIL.clear()  # as after a Control Plane restart
        result = audit_ledger.verify()
        self.assertFalse(result["valid"], result)
        self.assertIn("missing", result["reason"])
        path.unlink()
        audit_ledger._TAIL.clear()
        self.assertFalse(audit_ledger.verify()["valid"])

    def test_a_fresh_ledger_and_compaction_still_verify(self):
        self.assertTrue(audit_ledger.verify()["valid"])
        for index in range(3):
            main.audit("test.event", str(index))
        with patch.dict(audit_ledger.DEFAULT_POLICY, {"maxEntries": 1}):
            audit_ledger.compact()
        audit_ledger._TAIL.clear()
        self.assertTrue(audit_ledger.verify()["valid"], audit_ledger.verify())


class StateRestoreTests(ProductionTestCase):
    def test_restore_returns_to_the_backup_point_in_time(self):
        backup = io.BytesIO()
        cp_backup.write_backup(backup, False, "test")
        # State created after the backup:
        self.ok(self.client.post("/api/alerts", json={"type": "failed-deployment", "threshold": 1}))
        prod_common.save("slos.json", [{"id": "later"}])
        self.assertTrue(main.ALERTS_FILE.exists())
        response = self.client.post("/api/production/backups/restore?dryRun=false",
                                    files={"file": ("cp.zip", backup.getvalue(), "application/zip")})
        result = self.ok(response)
        self.assertFalse(main.ALERTS_FILE.exists())
        self.assertFalse(prod_common.data_path("slos.json").exists())
        self.assertIn("alerts.json", result["removed"])
        # The safety snapshot still has them.
        with zipfile.ZipFile(cp_backup.backups_dir() / result["safetySnapshot"]) as archive:
            self.assertIn("alerts.json", archive.namelist())

    def test_restore_reports_secrets_the_current_key_cannot_read(self):
        self.remote_plane()
        self.upload()
        self.deploy()
        backup = io.BytesIO()
        cp_backup.write_backup(backup, False, "test")
        main.KEY_FILE.write_bytes(main.Fernet.generate_key())  # a different Control Plane key
        audit_ledger._KEYS.clear()
        result = self.ok(self.client.post("/api/production/backups/restore?dryRun=true",
                                          files={"file": ("cp.zip", backup.getvalue(), "application/zip")}))
        self.assertEqual(result["unreadableSecrets"], 1)
        self.assertTrue(any("secret key" in warning for warning in result["warnings"]))


class ApplicationIdentityTests(ProductionTestCase):
    def setUp(self):
        super().setUp()
        self.remote_plane()
        for artifact in ("orders", "billing"):
            response = self.client.post("/api/packages", files={"file": (f"{artifact}.mpkg", legacy_package(artifact, "1.0.0"), "application/zip")})
            self.assertEqual(response.status_code, 200, response.text)
        self.item = self.ok(self.client.post("/api/deployments", json={"packageId": "orders:1.0.0", "environment": "dev", "dataPlaneId": "remote",
                                                                       "namespace": "orders", "secrets": {"DB_PASSWORD": "p"}}))
        self.ok(self.client.post(f"/api/deployments/{self.item['id']}/start"))

    def test_packages_without_application_ids_cannot_replace_another_application(self):
        rollout = self.client.post("/api/production/rollouts", json={"targetPackageId": "billing:1.0.0", "deploymentIds": [self.item["id"]]})
        self.assertEqual(rollout.status_code, 409, rollout.text)
        self.assertIn("different application", rollout.text)
        revisions = main.read_json(main.REVISIONS_FILE, [])
        revisions.append({"id": "forged", "revision": 99, "assetType": "deployment", "assetId": self.item["id"],
                          "teamId": main.TECHNOLOGY_TEAM_ID, "snapshot": {"packageId": "billing:1.0.0", "environment": "dev"}})
        main.write_json(main.REVISIONS_FILE, revisions)
        revert = self.client.post(f"/api/deployments/{self.item['id']}/revert", json={"revision": 99})
        self.assertEqual(revert.status_code, 409, revert.text)
        self.assertEqual(self.stored(self.item["id"])["packageId"], "orders:1.0.0")
