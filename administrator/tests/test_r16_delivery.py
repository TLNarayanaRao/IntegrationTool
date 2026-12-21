"""R16 Control Plane features: CI/CD release API, runtime residue after stop/undeploy,
DORA delivery metrics, package retention and the Prometheus export.

State lives in a temporary directory; agents are simulated with HTTP calls to the
test client. No external network is used.
"""
import json
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import HTTPException

from administrator.app import (delivery_metrics, main, package_retention, production, prometheus_export, releases,
                               rollouts, runtime_residue)
from administrator.tests import test_production_runtime as base

SECRET = "r16-very-secret-value"


class DeliveryTestCase(unittest.TestCase):
    setUp_base = base.ProductionTestCase.setUp
    tearDown = base.ProductionTestCase.tearDown
    ok = base.ProductionTestCase.ok
    upload = base.ProductionTestCase.upload
    remote_plane = base.ProductionTestCase.remote_plane
    report = base.ProductionTestCase.report
    stored = base.ProductionTestCase.stored
    run_ticks = base.ProductionTestCase.run_ticks
    window = base.ProductionTestCase.window

    def setUp(self):
        self.setUp_base()
        runtime_residue.OBSERVED.clear()
        self.addCleanup(runtime_residue.OBSERVED.clear)
        patcher = patch.dict(runtime_residue.SETTINGS, {"graceSeconds": 0})
        patcher.start()
        self.addCleanup(patcher.stop)

    def deploy(self, version="1.2.3", environment="dev", headers=None):
        secrets = {"DB_PASSWORD": SECRET} if environment == "dev" else {"DB_PASSWORD": SECRET, "API_KEY": SECRET}
        item = self.ok(self.client.post("/api/deployments", headers=headers or {}, json={
            "packageId": f"orders:{version}", "environment": environment, "dataPlaneId": "remote", "namespace": "orders", "secrets": secrets}))
        self.ok(self.client.post(f"/api/deployments/{item['id']}/start", headers=headers or {}))
        self.report(item["id"], "HEALTHY")
        return item

    def pipeline(self, *stages):
        return self.ok(self.client.put("/api/production/promotion-pipeline", json={"stages": list(stages)}))

    @staticmethod
    def stage(name, environment, approvals=0, **extra):
        return {"name": name, "environment": environment, "requiredApprovals": approvals, "allowSelfApproval": True,
                "requireSourceHealthy": True, "requireNoFiringAlerts": False,
                "rollout": {"strategy": "all-at-once", "bakeSeconds": 0, "healthTimeoutSeconds": 300}, **extra}

    def release(self, codes=(200,), headers=None, **payload):
        body = {"packageId": "orders:1.2.4", "environment": "dev", "strategy": "all-at-once", "bakeSeconds": 0, **payload}
        response = self.client.post("/api/releases", json=body, headers=headers or {})
        self.assertIn(response.status_code, codes, response.text)
        return response.json()

    def get_release(self, release_id, wait=0):
        return self.ok(self.client.get(f"/api/releases/{release_id}?waitSeconds={wait}"))

    def finish_rollout(self, deployment_ids):
        """Drive a rollout: upgrade, report HEALTHY for the new generation, pass the gates."""
        self.run_ticks(2)
        for deployment_id in deployment_ids:
            self.report(deployment_id, "HEALTHY")
        self.run_ticks(3)


class ReleaseApiTests(DeliveryTestCase):
    def test_release_upgrades_running_deployments_with_a_rollout_and_reports_ci_status(self):
        self.remote_plane()
        self.upload("1.2.3")
        item = self.deploy()
        self.upload("1.2.4")
        self.pipeline(self.stage("production", "production", 1))  # dev is not a pipeline stage: direct rollout
        committed = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
        created = self.release(idempotencyKey="build-42", source={"repository": "org/orders", "commit": "abc123", "committedAt": committed,
                                                                   "runUrl": "https://ci.example.test/run/42"})
        self.assertEqual(created["mode"], "rollout")
        self.assertEqual(created["status"], "IN_PROGRESS")
        self.assertEqual(created["ci"], {"done": False, "success": False, "exitCode": None})
        self.assertEqual(created["deploymentIds"], [item["id"]])
        self.assertNotIn("runAs", created)
        self.finish_rollout([item["id"]])
        final = self.get_release(created["id"])
        self.assertEqual(final["status"], "SUCCEEDED", final)
        self.assertEqual(final["ci"], {"done": True, "success": True, "exitCode": 0})
        self.assertEqual(self.stored(item["id"])["packageId"], "orders:1.2.4")
        actions = [event["action"] for event in main.read_json(main.AUDIT_FILE, [])]
        self.assertIn("release.create", actions)
        self.assertIn("release.succeeded", actions)
        # A retried CI step returns the same release; reusing the key for another version is refused.
        again = self.release(idempotencyKey="build-42", source={"commit": "abc123"})
        self.assertTrue(again["replayed"])
        self.assertEqual(again["id"], created["id"])
        self.release(codes=(409,), packageId="orders:1.2.3", idempotencyKey="build-42")
        # The same version again is a no-op that succeeds at once.
        noop = self.release()
        self.assertEqual((noop["mode"], noop["status"]), ("noop", "SUCCEEDED"))
        listed = self.ok(self.client.get("/api/releases?environment=dev"))
        self.assertEqual({value["id"] for value in listed}, {created["id"], noop["id"]})

    def test_promotion_stage_requires_approval_then_executes_automatically(self):
        self.remote_plane()
        self.upload("1.2.3")
        dev = self.deploy()
        prod = self.deploy(environment="production")
        self.upload("1.2.4")
        self.pipeline(self.stage("dev", "dev", 0), self.stage("production", "production", 1))
        to_dev = self.release()
        self.assertEqual(to_dev["mode"], "promotion")
        self.assertEqual(to_dev["status"], "IN_PROGRESS")  # 0 approvals: executed on creation
        self.finish_rollout([dev["id"]])
        self.assertEqual(self.get_release(to_dev["id"])["status"], "SUCCEEDED")
        to_prod = self.release(environment="production")
        self.assertEqual((to_prod["mode"], to_prod["status"]), ("promotion", "PENDING_APPROVAL"))
        self.assertEqual(to_prod["approvals"], {"received": 0, "required": 1})
        self.ok(self.client.post(f"/api/production/promotions/{to_prod['promotionId']}/approve", json={"comment": "ok"}))
        self.assertEqual(self.get_release(to_prod["id"])["status"], "IN_PROGRESS")
        self.finish_rollout([prod["id"]])
        final = self.get_release(to_prod["id"])
        self.assertEqual(final["status"], "SUCCEEDED", final)
        self.assertEqual(self.stored(prod["id"])["packageId"], "orders:1.2.4")

    def test_rejected_promotion_fails_the_release_and_cancel_withdraws_a_pending_one(self):
        self.remote_plane()
        self.upload("1.2.3")
        self.deploy(environment="production")
        self.upload("1.2.4")
        self.pipeline(self.stage("production", "production", 1, requireSourceHealthy=False))
        pending = self.release(environment="production")
        self.assertEqual(pending["status"], "PENDING_APPROVAL")
        self.ok(self.client.post(f"/api/production/promotions/{pending['promotionId']}/reject", json={"comment": "not today"}))
        rejected = self.get_release(pending["id"])
        self.assertEqual(rejected["status"], "REJECTED")
        self.assertEqual(rejected["ci"]["exitCode"], 1)
        again = self.release(environment="production")
        cancelled = self.ok(self.client.post(f"/api/releases/{again['id']}/cancel", json={"comment": "superseded"}))
        self.assertEqual(cancelled["status"], "CANCELLED")
        promotion = self.ok(self.client.get(f"/api/production/promotions/{again['promotionId']}"))
        self.assertEqual(promotion["status"], "CANCELLED")
        self.assertEqual(self.client.post(f"/api/releases/{again['id']}/cancel").status_code, 409)

    def test_cancel_aborts_the_rollout_with_rollback(self):
        self.remote_plane()
        self.upload("1.2.3")
        item = self.deploy()
        self.upload("1.2.4")
        self.pipeline(self.stage("production", "production", 1))
        created = self.release()
        self.run_ticks(2)  # upgraded, baking
        self.ok(self.client.post(f"/api/releases/{created['id']}/cancel", json={"comment": "bad build", "rollback": True}))
        self.run_ticks(3)
        final = self.get_release(created["id"])
        self.assertEqual(final["status"], "CANCELLED", final)
        self.assertEqual(self.stored(item["id"])["packageId"], "orders:1.2.3")

    def test_first_deployment_is_created_started_and_succeeds_when_healthy_without_storing_secrets(self):
        self.remote_plane()
        self.upload("1.2.3")
        self.pipeline(self.stage("production", "production", 1))
        refused = self.client.post("/api/releases", json={"packageId": "orders:1.2.3", "environment": "dev"})
        self.assertEqual(refused.status_code, 409)
        self.assertIn("not deployed", refused.json()["detail"])
        planned = self.ok(self.client.post("/api/releases/plan", json={"packageId": "orders:1.2.3", "environment": "dev",
                                                                       "create": {"dataPlaneId": "remote", "namespace": "orders"}}))
        self.assertEqual((planned["mode"], planned["problems"]), ("create", []))
        created = self.release(packageId="orders:1.2.3", create={"dataPlaneId": "remote", "namespace": "orders",
                                                                 "secrets": {"DB_PASSWORD": SECRET}})
        self.assertEqual((created["mode"], created["status"]), ("create", "IN_PROGRESS"))
        self.assertNotIn(SECRET, json.dumps(created))
        deployment_id = created["deploymentIds"][0]
        self.assertEqual(self.stored(deployment_id)["state"], "RUNNING")
        self.report(deployment_id, "HEALTHY")
        final = self.get_release(created["id"])
        self.assertEqual(final["status"], "SUCCEEDED", final)
        self.assertNotIn(SECRET, (main.DATA_DIR / "production" / releases.RELEASES_FILE).read_text())

    def test_first_deployment_into_an_approval_stage_needs_the_technology_team(self):
        self.remote_plane()
        self.upload("1.2.3")
        self.pipeline(self.stage("production", "production", 2))
        main.write_json(main.TEAMS_FILE, [*main.read_json(main.TEAMS_FILE, []), {
            "id": "payments", "name": "Payments", "kind": "delivery", "status": "ACTIVE", "controlPlaneAccess": False,
            "namespaceScopes": []}])
        identity = {"name": "ci", "teamId": "payments", "controlPlaneAccess": False, "roles": ["Application Manager"]}
        payload = releases.ReleaseRequest(packageId="orders:1.2.3", environment="production",
                                          create=releases.CreateTarget(dataPlaneId="remote", namespace="orders"))
        with patch.object(main, "package_inventory", lambda: [{**value, "teamId": "payments"} for value in main.read_json(main.PACKAGES_FILE, [])]):
            proposal = releases.plan(identity, "payments", payload)
        self.assertEqual(proposal["mode"], "create")
        self.assertTrue(any("needs approval" in problem for problem in proposal["problems"]))

    def test_change_freeze_blocks_releases_unless_the_technology_team_overrides(self):
        self.remote_plane()
        self.upload("1.2.3")
        self.deploy()
        self.upload("1.2.4")
        self.pipeline(self.stage("production", "production", 1))
        self.window(freezeChanges=True)
        frozen = self.client.post("/api/releases", json={"packageId": "orders:1.2.4", "environment": "dev"})
        self.assertEqual(frozen.status_code, 423, frozen.text)
        overridden = self.client.post("/api/releases", json={"packageId": "orders:1.2.4", "environment": "dev"},
                                      headers={"X-MINA-Freeze-Override": "INC-7 hotfix"})
        self.assertEqual(overridden.status_code, 200, overridden.text)
        self.assertIn("release.freeze-override", [event["action"] for event in main.read_json(main.AUDIT_FILE, [])])

    def test_protected_environment_refuses_direct_releases(self):
        self.remote_plane()
        self.upload("1.2.3")
        self.deploy()
        self.upload("1.2.4")
        self.pipeline(self.stage("production", "production", 1))
        self.ok(self.client.put("/api/change-control/policy", json={"protectedEnvironments": ["dev"], "enforceDirectChanges": True}))
        refused = self.client.post("/api/releases", json={"packageId": "orders:1.2.4", "environment": "dev"})
        self.assertEqual(refused.status_code, 409)
        self.assertIn("protected", refused.json()["detail"])

    def test_service_account_scopes_apply_per_environment(self):
        self.remote_plane()
        self.upload("1.2.3")
        self.deploy()
        self.deploy(environment="production")
        self.upload("1.2.4")
        self.pipeline(self.stage("production", "production", 1))
        account = self.ok(self.client.post("/api/governance/service-accounts", json={
            "name": "github-actions", "scopes": ["read"], "environmentScopes": {"dev": ["deploy"]}}))
        headers = {"X-Control-Plane-Key": account["token"], "X-Admin-Key": ""}
        denied = self.client.post("/api/releases", headers=headers, json={"packageId": "orders:1.2.4", "environment": "production"})
        self.assertEqual(denied.status_code, 403, denied.text)
        allowed = self.client.post("/api/releases", headers=headers, json={"packageId": "orders:1.2.4", "environment": "dev",
                                                                            "bakeSeconds": 0})
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertEqual(self.client.get(f"/api/releases/{allowed.json()['id']}", headers=headers).status_code, 200)
        plan = self.client.post("/api/releases/plan", headers=headers, json={"packageId": "orders:1.2.4", "environment": "production"})
        self.assertEqual(plan.status_code, 200, plan.text)
        self.assertEqual(plan.json()["mode"], "promotion")
        self.assertNotIn(account["token"], json.dumps(self.client.get("/api/releases").json()))

    def test_wait_seconds_long_polls_until_done_or_timeout(self):
        self.remote_plane()
        self.upload("1.2.3")
        self.deploy()
        self.upload("1.2.4")
        self.pipeline(self.stage("production", "production", 1))
        created = self.release()
        started = time.monotonic()
        body = self.get_release(created["id"], wait=1)
        self.assertGreaterEqual(time.monotonic() - started, 0.9)
        self.assertEqual(body["status"], "IN_PROGRESS")
        self.assertEqual(self.client.get("/api/releases/missing").status_code, 404)

    def test_runner_tick_hook_syncs_releases(self):
        self.assertIn(releases.sync, production.TICK_HOOKS)
        self.remote_plane()
        self.upload("1.2.3")
        item = self.deploy()
        self.upload("1.2.4")
        self.pipeline(self.stage("production", "production", 1))
        created = self.release()
        self.finish_rollout([item["id"]])  # production.runner_tick runs the hooks
        self.assertEqual(releases.find(created["id"])["status"], "SUCCEEDED")


class RuntimeResidueTests(DeliveryTestCase):
    def residue(self):
        return self.ok(self.client.get("/api/delivery/runtime-residue"))

    def test_stop_not_applied_is_detected_force_stopped_and_cleared_by_the_agent(self):
        self.remote_plane()
        self.upload("1.2.3")
        item = self.deploy()
        generation = self.stored(item["id"])["runtimeGeneration"]
        self.ok(self.client.post(f"/api/deployments/{item['id']}/stop"))
        # The agent keeps reporting a live worker: the report is ignored but recorded.
        self.ok(self.client.post(f"/api/data-planes/remote/agent/deployments/{item['id']}/report", headers=self.agent, json={
            "state": "RUNNING", "runtimeGeneration": generation, "instances": [{"id": "w-1", "state": "RUNNING", "pid": 4242}]}))
        self.assertEqual(self.stored(item["id"])["state"], "STOPPED")
        found = self.residue()
        finding = next(value for value in found["findings"] if value["deploymentId"] == item["id"])
        self.assertEqual((finding["kind"], finding["severity"], finding["action"]), ("stop-not-applied", "critical", "force-stop"))
        self.assertEqual(finding["workers"][0]["pid"], 4242)
        self.ok(self.client.post(f"/api/delivery/runtime-residue/{item['id']}/force-stop", json={"comment": "hung worker"}))
        listing = self.ok(self.client.get("/api/data-planes/remote/agent/deployments", headers=self.agent))
        self.assertTrue(next(value for value in listing if value["id"] == item["id"])["forceStop"])
        self.ok(self.client.post(f"/api/data-planes/remote/agent/deployments/{item['id']}/report", headers=self.agent, json={
            "state": "STOPPED", "instances": []}))
        self.assertEqual([value for value in self.residue()["findings"] if value["deploymentId"] == item["id"]], [])
        self.assertIn("runtime-residue.force-stop", [event["action"] for event in main.read_json(main.AUDIT_FILE, [])])

    def test_short_lived_contradictions_stay_below_the_grace_period(self):
        self.remote_plane()
        self.upload("1.2.3")
        item = self.deploy()
        self.ok(self.client.post(f"/api/deployments/{item['id']}/stop"))
        self.ok(self.client.post(f"/api/data-planes/remote/agent/deployments/{item['id']}/report", headers=self.agent, json={
            "state": "RUNNING", "instances": [{"id": "w-1", "state": "RUNNING"}]}))
        with patch.dict(runtime_residue.SETTINGS, {"graceSeconds": 3600}):
            self.assertEqual(self.residue()["count"], 0)
        self.assertEqual(self.residue()["count"], 1)

    def test_reports_for_deleted_deployments_are_flagged_and_can_be_dismissed(self):
        self.remote_plane()
        response = self.client.post("/api/data-planes/remote/agent/deployments/ghost-1/report", headers=self.agent,
                                    json={"state": "RUNNING", "instances": [{"id": "ghost-w", "state": "RUNNING"}]})
        self.assertEqual(response.status_code, 404)
        finding = next(value for value in self.residue()["findings"] if value["deploymentId"] == "ghost-1")
        self.assertEqual((finding["kind"], finding["action"], finding["dataPlaneId"]), ("unknown-deployment", "dismiss", "remote"))
        self.ok(self.client.post("/api/delivery/runtime-residue/ghost-1/dismiss"))
        self.assertEqual(self.residue()["count"], 0)

    def test_stale_instance_records_are_cleared(self):
        self.remote_plane()
        self.upload("1.2.3")
        item = self.deploy()
        self.ok(self.client.post(f"/api/deployments/{item['id']}/stop"))
        records = main.read_json(main.DEPLOYMENTS_FILE, [])
        for value in records:
            if value["id"] == item["id"]:
                value.update(instances=[{"id": "w-1", "state": "RUNNING"}], message="Application stopped")
        main.write_json(main.DEPLOYMENTS_FILE, records)
        with patch.dict(runtime_residue.SETTINGS, {"graceSeconds": 3600}):  # a stop the agent has not confirmed yet
            self.assertEqual(self.residue()["count"], 0)
        finding = next(value for value in self.residue()["findings"] if value["deploymentId"] == item["id"])
        self.assertEqual(finding["kind"], "stale-instance-records")
        cleared = self.ok(self.client.post(f"/api/delivery/runtime-residue/{item['id']}/clear"))
        self.assertEqual(cleared["cleared"], 1)
        self.assertEqual(self.residue()["count"], 0)
        self.assertEqual(self.client.post(f"/api/delivery/runtime-residue/{item['id']}/clear").json()["cleared"], 0)

    def test_running_deployments_are_not_force_stopped_here(self):
        self.remote_plane()
        self.upload("1.2.3")
        item = self.deploy()
        self.assertEqual(self.client.post(f"/api/delivery/runtime-residue/{item['id']}/force-stop").status_code, 409)
        self.assertEqual(self.client.post("/api/delivery/runtime-residue/missing/force-stop").status_code, 404)

    def test_local_worker_alive_after_stop_is_found_and_killed(self):
        self.upload("1.2.3")
        item = self.ok(self.client.post("/api/deployments", json={"packageId": "orders:1.2.3", "environment": "dev",
                                                                  "dataPlaneId": "localhost", "secrets": {"DB_PASSWORD": SECRET}}))
        self.ok(self.client.post(f"/api/deployments/{item['id']}/start"))
        running = self.stored(item["id"])
        self.assertTrue(running["instances"])
        # Simulate a lost stop: the record says STOPPED while the worker process is still alive.
        records = main.read_json(main.DEPLOYMENTS_FILE, [])
        for value in records:
            if value["id"] == item["id"]:
                value["state"] = "STOPPED"
        main.write_json(main.DEPLOYMENTS_FILE, records)
        finding = next(value for value in self.residue()["findings"] if value["deploymentId"] == item["id"])
        self.assertEqual((finding["kind"], finding["severity"]), ("local-workers-alive", "critical"))
        result = self.ok(self.client.post(f"/api/delivery/runtime-residue/{item['id']}/force-stop"))
        self.assertEqual(result["detail"], "Local workers killed")
        self.assertFalse(any(main.instance_running(worker) for worker in self.stored(item["id"])["instances"]))
        self.assertEqual([value for value in self.residue()["findings"] if value["deploymentId"] == item["id"]], [])

    def test_alert_rule_fires_on_runtime_residue(self):
        self.remote_plane()
        self.upload("1.2.3")
        item = self.deploy()
        rule = self.ok(self.client.post("/api/production/alert-rules", json={"name": "Residue", "metric": "runtime-residue"}))
        self.assertEqual(rule["targetKind"], "residue")
        self.ok(self.client.post(f"/api/deployments/{item['id']}/stop"))
        # The stopped deployment is no longer in the active inventory, so the series follows the finding.
        self.ok(self.client.post(f"/api/data-planes/remote/agent/deployments/{item['id']}/report", headers=self.agent, json={
            "state": "RUNNING", "instances": [{"id": "w-1", "state": "RUNNING"}]}))
        self.ok(self.client.post("/api/production/alert-rules/evaluate"))
        incidents = self.ok(self.client.get("/api/production/alert-incidents"))
        self.assertTrue(any(value["metric"] == "runtime-residue" and value["status"] == "FIRING" for value in incidents), incidents)


class DeliveryMetricsTests(DeliveryTestCase):
    def test_changes_failures_and_restores_from_revision_history(self):
        main.record_revision("deployment", "d1", "application.deploy", {"packageId": "orders:1.0", "environment": "production"},
                             actor="ci", team_id="technology-team")
        main.record_revision("deployment", "d1", "deployment.configuration", {"packageId": "orders:1.0", "environment": "production", "instances": 2},
                             actor="ci", team_id="technology-team")  # configuration only: not a change
        main.record_revision("deployment", "d1", "deployment.configuration", {"packageId": "orders:1.1", "environment": "production"},
                             actor="ci", team_id="technology-team")
        main.record_revision("deployment", "d1", "deployment.configuration", {"packageId": "orders:1.0", "environment": "production"},
                             actor="ci", team_id="technology-team")  # rollback of 1.1
        main.record_revision("deployment", "d1", "deployment.configuration", {"packageId": "orders:1.2", "environment": "production"},
                             actor="ci", team_id="technology-team")
        main.record_revision("deployment", "d2", "application.deploy", {"packageId": "orders:1.2", "environment": "dev"},
                             actor="ci", team_id="technology-team")
        main.record_revision("deployment", "d2", "deployment.revert", {"environment": "dev"}, actor="ops", team_id="technology-team")
        data = self.ok(self.client.get("/api/delivery/metrics?days=7"))
        production_env = data["environments"]["production"]
        self.assertEqual(production_env["deployments"], 3)
        self.assertEqual(production_env["failedChanges"], 1)
        self.assertEqual(production_env["changeFailureRatePercent"], 33.33)
        self.assertEqual(production_env["timeToRestoreHours"]["samples"], 1)
        self.assertEqual(data["environments"]["dev"]["failedChanges"], 1)
        self.assertEqual(data["overall"]["deployments"], 4)
        self.assertEqual(sum(week["deployments"] for week in data["weekly"]), 4)
        self.assertEqual(len(data["recent"]), 4)
        only = self.ok(self.client.get("/api/delivery/metrics?environment=dev"))
        self.assertEqual(list(only["environments"]), ["dev"])

    def test_lead_time_uses_the_ci_commit_time_and_bands_follow_dora(self):
        self.upload("1.2.3")
        committed = datetime.now(timezone.utc) - timedelta(hours=10)
        releases.store({"id": "r-1", "teamId": "technology-team", "packageId": "orders:1.2.3", "environment": "dev",
                        "status": "SUCCEEDED", "source": {"committedAt": committed.isoformat()}})
        main.record_revision("deployment", "d1", "application.deploy", {"packageId": "orders:1.2.3", "environment": "dev"},
                             actor="ci", team_id="technology-team")
        data = self.ok(self.client.get("/api/delivery/metrics?days=1"))
        lead = data["environments"]["dev"]["leadTimeHours"]["median"]
        self.assertTrue(9.9 <= lead <= 10.1, lead)
        self.assertEqual(data["environments"]["dev"]["bands"]["leadTimeHours"], "elite")
        self.assertEqual(delivery_metrics.band("leadTimeHours", 30), "high")
        self.assertEqual(delivery_metrics.band("changeFailureRatePercent", 5), "elite")
        self.assertEqual(delivery_metrics.band("changeFailureRatePercent", 40), "low")
        self.assertEqual(delivery_metrics.band("timeToRestoreHours", 0.5), "elite")
        self.assertEqual(delivery_metrics.band("deploymentFrequency", 1 / 10), "medium")
        self.assertIsNone(delivery_metrics.band("timeToRestoreHours", None))

    def test_delivery_teams_see_only_their_own_metrics(self):
        main.record_revision("deployment", "d1", "application.deploy", {"packageId": "orders:1.0", "environment": "dev"},
                             actor="ci", team_id="payments")
        main.record_revision("deployment", "d2", "application.deploy", {"packageId": "orders:1.0", "environment": "dev"},
                             actor="ci", team_id="technology-team")
        identity = {"name": "x", "teamId": "payments", "controlPlaneAccess": False, "roles": ["Application Viewer"]}
        self.assertEqual(delivery_metrics.report(identity)["overall"]["deployments"], 1)
        with self.assertRaises(HTTPException) as raised:
            delivery_metrics.report(identity, team_id="technology-team")
        self.assertEqual(raised.exception.status_code, 403)


class PackageRetentionTests(DeliveryTestCase):
    def prepare(self):
        self.remote_plane()
        for version in ("1.0.1", "1.0.2", "1.0.3", "1.0.4"):
            self.upload(version)
        packages = main.read_json(main.PACKAGES_FILE, [])
        base_time = datetime.now(timezone.utc) - timedelta(days=60)
        for index, package in enumerate(sorted(packages, key=lambda value: value["version"])):
            package["receivedAt"] = (base_time + timedelta(days=index)).isoformat()
        main.write_json(main.PACKAGES_FILE, packages)
        self.deploy("1.0.2")
        self.ok(self.client.put("/api/delivery/package-retention", json={"keepVersions": 1, "minAgeDays": 0}))

    def test_preview_keeps_newest_used_and_pinned_versions(self):
        self.prepare()
        preview = self.ok(self.client.get("/api/delivery/package-retention"))
        self.assertEqual(sorted(row["packageId"] for row in preview["candidates"]), ["orders:1.0.1", "orders:1.0.3"])
        reasons = {row["packageId"]: row["reason"] for row in preview["kept"]}
        self.assertIn("newest", reasons["orders:1.0.4"])
        self.assertIn("used by deployment", reasons["orders:1.0.2"])
        self.ok(self.client.put("/api/delivery/package-retention", json={"keepVersions": 1, "minAgeDays": 0,
                                                                         "pinned": ["technology-team/orders:1.0.3"]}))
        preview = self.ok(self.client.get("/api/delivery/package-retention"))
        self.assertEqual([row["packageId"] for row in preview["candidates"]], ["orders:1.0.1"])
        self.assertEqual(self.client.put("/api/delivery/package-retention", json={"pinned": ["orders:1.0.3"]}).status_code, 422)

    def test_apply_is_a_dry_run_by_default_and_deletes_when_asked(self):
        self.prepare()
        dry = self.ok(self.client.post("/api/delivery/package-retention/apply", json={}))
        self.assertTrue(dry["dryRun"])
        self.assertEqual(len(dry["wouldDelete"]), 2)
        self.assertEqual(len(main.package_inventory()), 4)
        applied = self.ok(self.client.post("/api/delivery/package-retention/apply", json={"dryRun": False, "packageIds": ["orders:1.0.1"]}))
        self.assertEqual([row["packageId"] for row in applied["deleted"]], ["orders:1.0.1"])
        self.assertEqual(sorted(value["packageId"] for value in main.package_inventory()), ["orders:1.0.2", "orders:1.0.3", "orders:1.0.4"])
        actions = [event["action"] for event in main.read_json(main.AUDIT_FILE, [])]
        self.assertIn("package.delete", actions)
        self.assertIn("package-retention.apply", actions)

    def test_rollback_target_of_a_running_deployment_is_protected(self):
        self.prepare()
        item = self.stored(next(value["id"] for value in main.read_json(main.DEPLOYMENTS_FILE, [])))
        rollouts_payload = {"targetPackageId": "orders:1.0.4", "deploymentIds": [item["id"]], "strategy": "all-at-once", "bakeSeconds": 0}
        self.ok(self.client.post("/api/production/rollouts", json=rollouts_payload))
        self.run_ticks(2)
        self.report(item["id"], "HEALTHY")
        self.run_ticks(3)
        self.assertEqual(self.stored(item["id"])["packageId"], "orders:1.0.4")
        reasons = {row["packageId"]: row["reason"] for row in self.ok(self.client.get("/api/delivery/package-retention"))["kept"]}
        self.assertIn("orders:1.0.2", reasons)


class PrometheusTests(DeliveryTestCase):
    def test_exposition_format_and_no_secrets(self):
        self.remote_plane()
        self.upload("1.2.3")
        item = self.deploy()
        response = self.client.get("/api/metrics/prometheus")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.headers["content-type"].startswith("text/plain; version=0.0.4"))
        text = response.text
        self.assertIn("# TYPE mina_deployments gauge", text)
        self.assertIn('mina_deployments{environment="dev",state="RUNNING"} 1', text)
        self.assertIn(f'deployment_id="{item["id"]}"', text)
        self.assertIn("mina_deployment_healthy{", text)
        self.assertIn('mina_data_plane_online{data_plane="remote"', text)
        self.assertIn("mina_http_requests_total ", text)
        self.assertIn('mina_releases{status="SUCCEEDED"} 0', text)
        self.assertNotIn(SECRET, text)
        self.assertNotIn("admin-test-key", text)
        for line in text.splitlines():
            if line and not line.startswith("#"):
                name_and_labels, _, value = line.rpartition(" ")
                float(value)
                self.assertRegex(name_and_labels, r"^[a-z_]+(\{.*\})?$")

    def test_label_values_are_escaped(self):
        self.assertEqual(prometheus_export.escape('a"b\\c\nd'), 'a\\"b\\\\c\\nd')
        out = prometheus_export.Exposition()
        out.metric("x_total", "counter", "help", 1.5, {"l": 'q"'})
        self.assertEqual(out.text(), '# HELP x_total help\n# TYPE x_total counter\nx_total{l="q\\""} 1.5\n')

    def test_delivery_team_scrape_excludes_platform_metrics(self):
        identity = {"name": "scraper", "teamId": "payments", "controlPlaneAccess": False, "roles": ["Application Viewer"]}
        text = prometheus_export.render(identity)
        self.assertIn("mina_control_plane_info", text)
        self.assertNotIn("mina_data_plane_online", text)
        self.assertNotIn("mina_http_requests_total", text)

    def test_overview(self):
        overview = self.ok(self.client.get("/api/delivery/overview"))
        self.assertEqual(overview["releases"]["open"], 0)
        self.assertEqual(overview["runtimeResidue"]["findings"], 0)


if __name__ == "__main__":
    unittest.main()
