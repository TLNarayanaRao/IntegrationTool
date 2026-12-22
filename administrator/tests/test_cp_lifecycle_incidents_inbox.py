"""Control Plane: notification event kinds, freeze exemptions, drift reconcile of
live deployments, expiry renewal, lifecycle notification events, incident
lifecycle (assign, notes, manual resolve, what changed) and the approvals inbox."""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from administrator.app import (alert_rules, approvals_inbox, change_control, insight_reports, lifecycle_events, main,
                               maintenance, notifications, prod_common, releases)
from administrator.tests.test_production_runtime import ProductionTestCase, StubHttp

ALICE = {"principalId": "p-alice", "name": "Alice", "teamId": "technology-team", "controlPlaneAccess": True, "roles": ["Owner"]}


def as_identity(identity):
    return patch.object(main, "technology_identity", lambda identity=identity: dict(identity))


class EventTestCase(ProductionTestCase):
    def setUp(self):
        super().setUp()
        self.http = StubHttp()
        self.addCleanup(self.http.close)
        lifecycle_events._LAST["run"] = 0.0

    def channel(self, name, events, **extra):
        return self.ok(self.client.post("/api/production/notification-channels", json={
            "name": name, "type": "webhook", "url": f"{self.http.url}/{name}", "events": events, **extra}))

    def received(self, name=None):
        notifications.drain(10)
        return [json.loads(item["body"]) for item in self.http.requests if name is None or item["path"] == f"/{name}"]

    def production_change(self):
        item = self.deploy(environment="production")
        return item, self.ok(self.client.post("/api/change-control/requests", json={
            "title": "Restart orders", "ticket": "CHG-7", "actions": [{"deploymentId": item["id"], "action": "restart"}]}))


class EventKindTests(EventTestCase):
    def test_change_release_and_approval_kinds_are_subscribable_and_reach_only_subscribers(self):
        self.remote_plane()
        self.upload()
        self.channel("changes", ["change", "approval"])
        self.channel("alerts", ["alert"])
        # A channel saved before the new kinds existed keeps exactly its list.
        legacy = self.channel("legacy", ["alert", "rollout", "promotion", "test", "backup"])
        _, change = self.production_change()
        self.assertEqual(change["status"], "PENDING_APPROVAL")
        kinds = sorted(value["kind"] for value in self.received("changes"))
        self.assertEqual(kinds, ["approval", "change"])
        approval = next(value for value in self.received("changes") if value["kind"] == "approval")
        self.assertEqual(approval["approval"], {"type": "change", "id": change["id"], "teamId": "technology-team"})
        self.assertEqual(self.received("alerts"), [])
        self.assertEqual(self.received("legacy"), [])
        self.assertEqual(self.ok(self.client.get("/api/production/notification-channels"))[-1]["events"], legacy["events"])
        # New channels default to every kind that existed (plus change/release/report), not the opt-in lifecycle kinds.
        default = self.ok(self.client.post("/api/production/notification-channels", json={"name": "d", "type": "slack", "url": self.http.url + "/d"}))
        self.assertEqual(set(default["events"]), notifications.DEFAULT_EVENTS)
        self.assertNotIn("deployment", default["events"])
        bad = self.client.post("/api/production/notification-channels", json={"name": "x", "type": "slack", "url": self.http.url, "events": ["nope"]})
        self.assertEqual(bad.status_code, 422)
        kinds = {value["kind"] for value in self.ok(self.client.get("/api/production/notification-event-kinds"))}
        self.assertTrue({"change", "release", "report", "deployment", "drift", "approval", "expiry", "agent"} <= kinds)

    def test_subscriptions_can_change_without_secrets(self):
        channel = self.channel("hook", ["alert"], signingSecret="keep-me")
        updated = self.ok(self.client.put(f"/api/production/notification-channels/{channel['id']}/subscriptions",
                                          json={"events": ["deployment", "agent"], "minSeverity": "warning"}))
        self.assertEqual((updated["events"], updated["minSeverity"], updated["config"]["signed"]), (["agent", "deployment"], "warning", True))
        self.assertEqual(self.client.put(f"/api/production/notification-channels/{channel['id']}/subscriptions",
                                         json={"events": ["bogus"]}).status_code, 422)
        self.assertEqual(self.client.put("/api/production/notification-channels/missing/subscriptions", json={"events": []}).status_code, 404)
        self.assertIn("notification.channel.subscriptions", [value["action"] for value in main.read_json(main.AUDIT_FILE, [])])

    def test_scheduled_report_reaches_named_enabled_channels_only(self):
        alerts_only = self.channel("named", ["alert"])
        disabled = self.channel("off", ["report"], enabled=False)
        insight_reports.generate({"id": "s1", "name": "Weekly", "teamId": "technology-team", "technology": True,
                                  "channelIds": [alerts_only["id"], disabled["id"]]}, trigger="manual", by="test")
        self.assertEqual([value["kind"] for value in self.received("named")], ["report"])
        self.assertEqual(self.received("off"), [])


class FreezeTests(EventTestCase):
    def test_bulk_stop_and_revert_are_allowed_during_a_freeze_but_bulk_restart_is_not(self):
        self.remote_plane()
        self.upload()
        item = self.deploy()
        self.window(freezeChanges=True, suppressAlerts=False)
        restart = self.client.post("/api/deployments/bulk", json={"action": "restart", "deploymentIds": [item["id"]]})
        self.assertEqual(restart.status_code, 423, restart.text)
        stopped = self.ok(self.client.post("/api/deployments/bulk", json={"action": "stop", "deploymentIds": [item["id"]]}))
        self.assertEqual(stopped["results"][0]["state"], "STOPPED")
        revert = self.client.post(f"/api/deployments/{item['id']}/revert", json={"revision": 1})
        self.assertNotEqual(revert.status_code, 423, revert.text)
        self.assertEqual(self.client.post(f"/api/deployments/{item['id']}/start").status_code, 423)

    def test_freeze_target_rules(self):
        self.assertIsNone(maintenance.freeze_target("POST", "/api/deployments/d1/revert"))
        self.assertEqual(maintenance.freeze_target("POST", "/api/deployments/bulk"), {"global": True, "bulk": True})
        self.assertIsNone(maintenance.freeze_target("POST", "/api/deployments/bulk", {"action": "stop"}))
        self.assertEqual(maintenance.freeze_target("POST", "/api/deployments/bulk", {"action": "undeploy"}), {"global": True, "bulk": True})
        # Change control still governs a direct revert (it can move a deployment into a protected environment).
        self.assertEqual(maintenance.freeze_target("POST", "/api/deployments/d1/revert", exempt=maintenance.POLICY_EXEMPT_ACTIONS),
                         {"deploymentId": "d1"})
        self.assertIsNone(change_control.request_scopes("POST", "/api/deployments/bulk", {"action": "stop", "deploymentIds": ["x"]}))


class DriftReconcileTests(EventTestCase):
    def test_reconcile_redeploys_a_degraded_deployment_with_pending_configuration(self):
        self.remote_plane()
        self.upload()
        item = self.deploy()
        self.ok(self.client.put(f"/api/deployments/{item['id']}/configuration", json={"instances": 2, "redeploy": False}))
        deployments = main.read_json(main.DEPLOYMENTS_FILE, [])
        next(value for value in deployments if value["id"] == item["id"])["state"] = "DEGRADED"
        main.write_json(main.DEPLOYMENTS_FILE, deployments)
        before = self.stored(item["id"])["runtimeGeneration"]
        result = self.ok(self.client.post(f"/api/production/drift/{item['id']}/reconcile"))
        self.assertEqual(result["action"], "redeploy")
        self.assertNotIn("configurationPending", self.stored(item["id"]))
        self.assertNotEqual(self.stored(item["id"])["runtimeGeneration"], before, "the pending configuration was applied")
        self.assertEqual(self.stored(item["id"])["desiredInstances"], 2)


class ExpiryTests(EventTestCase):
    def test_tracked_items_can_be_renewed_and_service_accounts_are_tracked(self):
        soon = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat()
        tracked = self.ok(self.client.post("/api/production/expiry", json={"name": "Partner API key", "kind": "api-key", "expiresAt": soon}))
        self.assertEqual(tracked["status"], "EXPIRING")
        later = (datetime.now(timezone.utc) + timedelta(days=200)).isoformat()
        renewed = self.ok(self.client.put(f"/api/production/expiry/{tracked['id']}", json={
            "name": "Partner API key", "kind": "api-key", "expiresAt": later, "owner": "integration team"}))
        self.assertEqual((renewed["status"], renewed["owner"], renewed["previousExpiresAt"]), ("OK", "integration team", tracked["expiresAt"]))
        edited = self.ok(self.client.put(f"/api/production/expiry/{tracked['id']}", json={"name": "Renamed", "kind": "api-key"}))
        self.assertEqual((edited["name"], edited["expiresAt"]), ("Renamed", renewed["expiresAt"]))
        actions = [value["action"] for value in main.read_json(main.AUDIT_FILE, [])]
        self.assertIn("expiry.renew", actions)
        self.assertIn("expiry.update", actions)
        self.assertEqual(self.client.put("/api/production/expiry/missing", json={"name": "x"}).status_code, 404)
        self.assertEqual(self.client.put("/api/production/expiry/token:abc", json={"name": "x"}).status_code, 409)
        account = self.ok(self.client.post("/api/governance/service-accounts", json={"name": "ci-bot", "expiresInDays": 5}))["account"]
        listed = {value["id"]: value for value in self.ok(self.client.get("/api/production/expiry"))}
        entry = listed[f"service-account:{account['id']}"]
        self.assertEqual((entry["source"], entry["status"], entry["kind"]), ("service-account", "EXPIRING", "api-key"))
        self.assertEqual(self.client.put(f"/api/production/expiry/service-account:{account['id']}", json={"name": "x"}).status_code, 409)


class LifecycleEventTests(EventTestCase):
    def test_deployment_events_from_the_audit_trail(self):
        self.remote_plane()
        self.upload()
        self.channel("deploys", ["deployment"])
        self.channel("quiet", ["alert", "rollout"])
        item = self.deploy()
        self.ok(self.client.post(f"/api/deployments/{item['id']}/stop"))
        main.audit("deployment.start", item["id"], "failure", "runtime adapter failed", actor="ops")
        events = self.received("deploys")
        titles = [value["title"] for value in events]
        self.assertTrue(any(title.startswith("Deployment deployed:") for title in titles), titles)
        self.assertTrue(any(title.startswith("Deployment started:") for title in titles), titles)
        self.assertTrue(any(title.startswith("Deployment stopped:") for title in titles), titles)
        failed = next(value for value in events if "failed" in value["title"])
        self.assertEqual((failed["severity"], failed["deployment"]["outcome"]), ("critical", "failure"))
        self.assertEqual(failed["fields"]["Deployment"], item["id"])
        self.assertEqual(self.received("quiet"), [])

    def test_watchers_notify_expiry_agent_offline_and_new_drift_once(self):
        self.remote_plane()
        self.upload()
        item = self.deploy()
        self.channel("ops", ["expiry", "agent", "drift"])
        self.channel("alerts", ["alert"])
        self.ok(self.client.post("/api/production/expiry", json={"name": "TLS", "expiresAt": (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()}))
        self.ok(self.client.put(f"/api/deployments/{item['id']}/configuration", json={"instances": 2, "redeploy": False}))
        machines = main.read_json(main.MACHINES_FILE, [])
        for machine in machines:
            if machine["id"] == "remote":
                machine["lastHeartbeat"] = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        main.write_json(main.MACHINES_FILE, machines)
        summary = self.ok(self.client.post("/api/production/event-watch/tick"))
        self.assertEqual(summary, {"expiry": 1, "agent": 1, "drift": 1})
        kinds = sorted(value["kind"] for value in self.received("ops"))
        self.assertEqual(kinds, ["agent", "drift", "expiry"])
        drift_event = next(value for value in self.received("ops") if value["kind"] == "drift")
        self.assertIn("configuration-pending", drift_event["drift"]["findings"])
        # Nothing new: nothing is sent again.
        self.assertEqual(self.ok(self.client.post("/api/production/event-watch/tick")), {"expiry": 0, "agent": 0, "drift": 0})
        self.assertEqual(self.received("alerts"), [])
        # The agent comes back: one "back online" event.
        self.ok(self.client.post("/api/data-planes/remote/heartbeat", headers=self.agent, json={}))
        lifecycle_events.tick(force=True)
        back = [value for value in self.received("ops") if value["kind"] == "agent"]
        self.assertEqual([value["severity"] for value in back], ["warning", "info"])
        # Throttled when not forced.
        lifecycle_events._LAST["run"] = 10 ** 12
        self.assertIsNone(lifecycle_events.tick())

    def test_nothing_is_computed_without_a_subscriber(self):
        self.remote_plane()
        with patch.object(lifecycle_events, "watch_drift") as drift_watch, patch.object(lifecycle_events, "watch_agents") as agents:
            self.assertEqual(lifecycle_events.tick(force=True), {"expiry": 0, "agent": 0, "drift": 0})
        drift_watch.assert_not_called()
        agents.assert_not_called()


class IncidentLifecycleTests(EventTestCase):
    def firing(self):
        self.remote_plane()
        self.upload()
        item = self.deploy()
        alerts = self.channel("alerts", ["alert"])
        self.ok(self.client.post("/api/production/alert-rules", json={
            "name": "Unhealthy", "metric": "deployment-unhealthy", "severity": "critical", "channelIds": [alerts["id"]]}))
        self.report(item["id"], "UNHEALTHY")
        alert_rules.evaluate()
        return item, self.ok(self.client.get("/api/production/alert-incidents?status=FIRING"))[0]

    def test_assign_notes_what_changed_and_manual_resolve(self):
        item, incident = self.firing()
        base = f"/api/production/alert-incidents/{incident['id']}"
        assigned = self.ok(self.client.post(base + "/assign", json={"assignee": "Carol", "comment": "primary on call"}))
        self.assertEqual((assigned["assignee"], assigned["timeline"][-1]["kind"]), ("Carol", "assign"))
        self.ok(self.client.post(base + "/notes", json={"text": "Restarted the database"}))
        self.assertEqual(self.client.post(base + "/notes", json={"text": "   "}).status_code, 422)
        alert_rules.evaluate()  # an evaluation pass keeps what operators recorded
        stored = self.ok(self.client.get(base))
        self.assertEqual([entry["kind"] for entry in stored["timeline"]], ["assign", "note"])
        self.assertEqual(stored["assignee"], "Carol")
        changes = self.ok(self.client.get(base + "/changes"))
        actions = {(value["source"], value["action"]) for value in changes["changes"]}
        self.assertIn(("audit", "deployment.start"), actions)
        self.assertIn(("revision", "application.deploy"), actions)
        self.assertEqual(changes["deployments"][0]["id"], item["id"])
        self.assertEqual(self.client.post(base + "/resolve", json={"rootCause": ""}).status_code, 422)
        resolved = self.ok(self.client.post(base + "/resolve", json={"rootCause": "Connection pool exhausted", "comment": "pool raised"}))
        self.assertEqual((resolved["status"], resolved["rootCause"], resolved["resolution"]),
                         ("RESOLVED", "Connection pool exhausted", "Resolved manually"))
        self.assertTrue(resolved["resolvedBy"])
        self.assertEqual(resolved["timeline"][-1]["kind"], "resolve")
        phases = [value["alert"]["phase"] for value in self.received("alerts")]
        self.assertEqual(phases, ["firing", "resolved"])
        self.assertEqual(self.client.post(base + "/resolve", json={"rootCause": "again"}).status_code, 409)
        self.assertEqual(self.client.post(base + "/assign", json={"assignee": "Dan"}).status_code, 409)
        self.ok(self.client.post(base + "/notes", json={"text": "Post-incident review booked"}))
        # The breach continues: the next evaluation opens a new incident; the resolved one stays resolved.
        alert_rules.evaluate()
        incidents = {value["id"]: value for value in self.ok(self.client.get("/api/production/alert-incidents"))}
        self.assertEqual(incidents[incident["id"]]["status"], "RESOLVED")
        self.assertEqual(incidents[incident["id"]]["rootCause"], "Connection pool exhausted")
        self.assertEqual(sum(value["status"] == "FIRING" for value in incidents.values()), 1)
        actions = [value["action"] for value in main.read_json(main.AUDIT_FILE, [])]
        for action in ("alert-incident.assign", "alert-incident.note", "alert-incident.resolve"):
            self.assertIn(action, actions)

    def test_timeline_is_bounded_and_delivery_teams_are_refused(self):
        _, incident = self.firing()
        base = f"/api/production/alert-incidents/{incident['id']}"
        with patch.object(alert_rules, "TIMELINE_LIMIT", 3):
            for index in range(5):
                self.ok(self.client.post(base + "/notes", json={"text": f"note {index}"}))
        timeline = self.ok(self.client.get(base))["timeline"]
        self.assertEqual([entry["text"] for entry in timeline], ["note 2", "note 3", "note 4"])
        team = self.ok(self.client.post("/api/teams", json={"id": "payments", "name": "Payments",
                                                           "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "orders"}],
                                                           "initialAccessKey": {"name": "ci", "roles": ["Application Manager"]}}))
        token = {"X-Admin-Key": team["initialAccessKey"]["token"]}
        for path, body in (("/assign", {"assignee": "x"}), ("/notes", {"text": "x"}), ("/resolve", {"rootCause": "xyz"})):
            self.assertEqual(self.client.post(base + path, json=body, headers=token).status_code, 403, path)
        self.assertEqual(self.client.get(base + "/changes", headers=token).status_code, 403)
        self.assertEqual(self.client.get("/api/production/alert-incidents/missing/changes").status_code, 404)


class InboxTests(EventTestCase):
    def test_inbox_lists_only_what_the_caller_may_approve_and_links_the_actions(self):
        self.remote_plane()
        self.upload()
        _, change = self.production_change()
        # The requester (the owner key) cannot approve their own change.
        self.assertEqual(self.ok(self.client.get("/api/change-control/inbox"))["items"], [])
        with as_identity(ALICE):
            inbox = self.ok(self.client.get("/api/change-control/inbox"))
            self.assertEqual(inbox["counts"], {"change": 1})
            item = inbox["items"][0]
            self.assertEqual((item["type"], item["id"], item["requiredApprovals"]), ("change", change["id"], 2))
            self.ok(self.client.post(item["approvePath"], json={"comment": "ok"}))
            self.assertEqual(self.ok(self.client.get("/api/change-control/inbox"))["count"], 0, "already decided")
        self.ok(self.client.post("/api/teams", json={"id": "payments", "name": "Payments",
                                                     "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "orders"}]}))
        approver = {"X-Admin-Key": self.ok(self.client.post("/api/teams/payments/tokens", json={"name": "ann", "roles": ["Release Approver"]}))["token"]}
        self.assertEqual(self.ok(self.client.get("/api/change-control/inbox", headers=approver))["items"], [], "other team's change")

    def test_promotions_releases_and_rollout_waves(self):
        self.remote_plane()
        self.upload("1.2.3")
        self.upload("1.2.4")
        self.ok(self.client.put("/api/production/promotion-pipeline", json={"stages": [
            {"name": "dev", "environment": "dev", "requiredApprovals": 0},
            {"name": "prod", "environment": "production", "requiredApprovals": 1, "requireSourceHealthy": False,
             "rollout": {"strategy": "all-at-once", "bakeSeconds": 0}}]}))
        self.deploy("1.2.3", "production")
        promotion = self.ok(self.client.post("/api/production/promotions", json={"packageId": "orders:1.2.4", "toStage": "prod"}))
        self.assertEqual(promotion["status"], "PENDING_APPROVAL")
        prod_common.save(releases.RELEASES_FILE, [{"id": "rel-1", "status": "PENDING_APPROVAL", "promotionId": promotion["id"],
                                                    "packageId": "orders:1.2.4", "environment": "production", "teamId": "technology-team",
                                                    "source": {"commit": "abc123"}}])
        with as_identity(ALICE):
            items = self.ok(self.client.get("/api/change-control/inbox"))["items"]
            self.assertEqual([(value["type"], value["id"], value["promotionId"]) for value in items], [("release", "rel-1", promotion["id"])])
            self.assertEqual(items[0]["approvePath"], f"/api/production/promotions/{promotion['id']}/approve")
            self.assertEqual(items[0]["source"], "abc123")
            prod_common.save(releases.RELEASES_FILE, [])
            self.assertEqual(self.ok(self.client.get("/api/change-control/inbox"))["items"][0]["type"], "promotion")
            self.ok(self.client.post(items[0]["approvePath"], json={}))
            self.assertEqual(self.ok(self.client.get("/api/change-control/inbox"))["count"], 0)
        # Rollout waves waiting for a promote.
        second = self.deploy("1.2.3", "production")
        first = next(value for value in main.read_json(main.DEPLOYMENTS_FILE, []) if value["id"] != second["id"])
        rollout = self.ok(self.client.post("/api/production/rollouts", json={
            "targetPackageId": "orders:1.2.4", "deploymentIds": [first["id"], second["id"]], "strategy": "canary",
            "bakeSeconds": 0, "approvalBetweenWaves": True}))
        self.run_ticks()
        self.report(rollout["waves"][0]["deploymentIds"][0], "HEALTHY")
        self.run_ticks()
        items = self.ok(self.client.get("/api/change-control/inbox"))["items"]
        wave = next(value for value in items if value["type"] == "rollout")
        self.assertEqual((wave["id"], wave["approvePath"], wave["rejectLabel"]),
                         (rollout["id"], f"/api/production/rollouts/{rollout['id']}/promote", "Abort"))
        self.ok(self.client.post(wave["approvePath"], json={}))
        self.assertFalse(any(value["type"] == "rollout" for value in self.ok(self.client.get("/api/change-control/inbox"))["items"]))

    def test_viewers_get_an_empty_inbox(self):
        self.remote_plane()
        self.ok(self.client.post("/api/teams", json={"id": "payments", "name": "Payments",
                                                     "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "orders"}]}))
        viewer = {"X-Admin-Key": self.ok(self.client.post("/api/teams/payments/tokens", json={"name": "v", "roles": ["Application Viewer"]}))["token"]}
        inbox = self.ok(self.client.get("/api/change-control/inbox", headers=viewer))
        self.assertEqual((inbox["count"], inbox["items"], inbox["counts"]), (0, [], {}))
        self.assertEqual(approvals_inbox.rollout_items({"teamId": "payments", "roles": ["Application Viewer"]}), [])
