"""Rules that must hold however a change, an alert or a backup reaches the Control Plane."""
import io
import json
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from administrator.app import (alert_rules, auto_recovery, change_control, cp_backup, main, notifications, oncall, prod_common as pc,
                               promotions, releases, rollouts)
from administrator.tests import test_production_runtime as base
from administrator.tests.test_r17_reliability import ReliabilityTestCase


def iso(**delta):
    return (datetime.now(timezone.utc) + timedelta(**delta)).isoformat()


class Case(ReliabilityTestCase):
    def setUp(self):
        super().setUp()
        self.plane()
        self.upload("orders")

    def moved(self):
        """A deployment that ran in production once and was moved to dev."""
        item = self.deploy("orders", environment="production")
        revision = max(value["revision"] for value in main.read_json(main.REVISIONS_FILE, []) if value.get("assetId") == item["id"])
        self.ok(self.client.put(f"/api/deployments/{item['id']}/configuration", json={"environment": "dev", "redeploy": True}))
        self.assertEqual(self.stored(item["id"])["environment"], "dev")
        return item, revision

    def enforce(self):
        policy = self.ok(self.client.get("/api/change-control/policy"))
        self.ok(self.client.put("/api/change-control/policy", json={**policy, "enforceDirectChanges": True}))

    def freeze(self, *environments):
        return self.ok(self.client.post("/api/change-control/freeze-calendar", json={
            "name": "Year end", "kind": "dates", "startsAt": iso(minutes=-1), "endsAt": iso(hours=5), "environments": list(environments)}))

    def webhook(self, **extra):
        self.http = self.http or base.StubHttp()
        return self.ok(self.client.post("/api/production/notification-channels", json={
            "name": "c", "type": "webhook", "url": self.http.url, **extra}))["id"]

    def titles(self):
        notifications.drain(10)
        return [json.loads(value["body"])["title"].split(":")[0] for value in self.http.requests]


class ProtectedEnvironmentTests(Case):
    def test_a_revert_into_a_protected_or_frozen_environment_is_refused(self):
        item, revision = self.moved()
        path = f"/api/deployments/{item['id']}/revert"
        self.enforce()
        self.assertEqual(self.client.post(path, json={"revision": revision}).status_code, 428)
        self.freeze("production")
        self.assertEqual(self.client.post(path, json={"revision": revision}).status_code, 423)
        self.assertEqual(self.stored(item["id"])["environment"], "dev")
        headers = {"X-MINA-Freeze-Override": "incident", "X-MINA-Change-Override": "incident"}
        self.ok(self.client.post(path, json={"revision": revision}, headers=headers))
        self.assertEqual(self.stored(item["id"])["environment"], "production")

    def request(self, item, **action):
        return self.ok(self.client.post("/api/change-control/requests", json={
            "title": "c", "ticket": "CHG-1", "actions": [{"deploymentId": item["id"], **action}]}))

    def test_a_change_request_into_production_needs_the_approvals_of_production(self):
        item, revision = self.moved()
        self.enforce()
        change = self.request(item, action="revert", revision=revision)
        self.assertEqual((change["status"], change["protected"], change["requiredApprovals"]), ("PENDING_APPROVAL", True, 2))
        # Once approved it runs, although direct changes are enforced.
        values = pc.load("change-requests.json", [])
        values[0].update(status="APPROVED", approvals=[{"decision": "approve", "name": name} for name in ("a", "b")])
        pc.save("change-requests.json", values)
        done = self.ok(self.client.post(f"/api/change-control/requests/{change['id']}/execute", json={}))
        self.assertEqual(done["status"], "COMPLETED", done["results"])
        self.assertEqual(self.stored(item["id"])["environment"], "production")

    def test_a_frozen_target_blocks_the_change_request(self):
        item, revision = self.moved()
        self.freeze("production")
        plan = self.ok(self.client.post("/api/change-control/plan", json={"actions": [
            {"deploymentId": item["id"], "action": "revert", "revision": revision}]}))
        self.assertFalse(plan["actions"][0]["eligible"])
        self.assertEqual(plan["actions"][0]["freeze"]["name"], "Year end")

    def test_an_approval_for_dev_does_not_cover_production(self):
        item = self.deploy("orders")
        change = self.request(item, action="restart")
        self.assertEqual(change["status"], "APPROVED")
        self.ok(self.client.put(f"/api/deployments/{item['id']}/configuration", json={"environment": "production", "redeploy": True}))
        self.report(item["id"], "HEALTHY")
        done = self.ok(self.client.post(f"/api/change-control/requests/{change['id']}/execute", json={}))
        self.assertEqual(done["status"], "FAILED")
        self.assertIn("0 of 2 approvals", done["results"][0]["detail"])


class FreezeTests(Case):
    def test_a_running_rollout_waits_for_a_calendar_freeze_unless_it_was_overridden(self):
        item = self.deploy("orders")
        self.assertIsNone(rollouts.freeze_for({}, item["id"]))
        self.freeze("dev")
        self.assertEqual(rollouts.freeze_for({}, item["id"])["name"], "Year end")
        self.assertIsNone(rollouts.freeze_for({"freezeOverriddenAt": iso()}, item["id"]))
        self.assertIsNotNone(rollouts.freeze_for({"freezeOverriddenAt": iso(hours=-2)}, item["id"]))

    def test_the_override_reaches_the_rollout(self):
        seen = []
        with patch.object(rollouts, "create", lambda *args, **kwargs: seen.append(pc.FREEZE_OVERRIDDEN.get()) or {}):
            item = self.deploy("orders")
            body = {"targetPackageId": "orders:9", "deploymentIds": [item["id"]]}
            self.ok(self.client.post("/api/production/rollouts", json=body))
            self.freeze("dev")
            self.assertEqual(self.client.post("/api/production/rollouts", json=body).status_code, 423)
            self.ok(self.client.post("/api/production/rollouts", json=body, headers={"X-MINA-Freeze-Override": "incident"}))
        self.assertEqual(seen, [False, True])
        self.assertFalse(pc.FREEZE_OVERRIDDEN.get())

    def test_automatic_recovery_waits_for_a_calendar_freeze(self):
        item = self.stored(self.deploy("orders")["id"])
        self.assertIsNone(auto_recovery._blocked(item))
        self.freeze("dev")
        self.assertIn("Year end", auto_recovery._blocked(item))

    def test_one_weekly_freeze_covers_the_weekend(self):
        body = {"name": "Weekend", "kind": "weekly", "days": [4], "start": "16:00", "end": "08:00", "endDay": 0}
        rule = self.ok(self.client.post("/api/change-control/freeze-calendar", json=body))
        self.assertIn("Fri 16:00-Mon 08:00", change_control.describe_rule(rule))
        friday = datetime(2026, 7, 3, tzinfo=timezone.utc)
        for hours, frozen in ((15.9, False), (16, True), (36, True), (60, True), (79.9, True), (80, False), (100, False)):
            moment = friday + timedelta(hours=hours)
            self.assertEqual(change_control.freeze_rule(environment="dev", plane_id="remote", moment=moment) is not None, frozen, moment)
        self.ok(self.client.post("/api/change-control/freeze-calendar", json={**body, "days": [5, 6], "start": "00:00", "end": "00:00", "endDay": None}))
        self.assertEqual(self.client.post("/api/change-control/freeze-calendar", json={**body, "end": "16:00", "endDay": None}).status_code, 422)


class AlertTests(Case):
    def window(self):
        return self.ok(self.client.post("/api/production/maintenance-windows", json={"name": "w", "startsAt": iso(minutes=-1), "endsAt": iso(hours=1)}))

    def cancel(self, window):
        self.ok(self.client.post(f"/api/production/maintenance-windows/{window['id']}/cancel"))

    def rule(self, channel):
        return self.ok(self.client.post("/api/production/alert-rules", json={
            "name": "Down", "metric": "deployment-unhealthy", "severity": "critical", "channelIds": [channel]}))

    def test_a_problem_that_outlives_the_window_is_reported_once(self):
        item = self.deploy("orders")
        self.rule(self.webhook())
        window = self.window()
        self.report(item["id"], "UNHEALTHY")
        alert_rules.evaluate()
        self.assertEqual(self.titles(), [])
        self.cancel(window)
        for _ in range(3):
            alert_rules.evaluate()
        self.assertEqual(self.titles(), ["FIRING"])

    def test_a_critical_channel_hears_that_the_problem_ended(self):
        item = self.deploy("orders")
        self.rule(self.webhook(minSeverity="critical"))
        for health in ("UNHEALTHY", "HEALTHY"):
            self.report(item["id"], health)
            alert_rules.evaluate()
        self.assertEqual(sorted(self.titles()), ["FIRING", "RESOLVED"])

    def test_on_call_is_paged_when_the_window_ends_and_not_by_a_disabled_policy(self):
        item, channel = self.deploy("orders"), self.webhook()
        levels = [{"afterMinutes": minutes, "targets": [{"type": "channel", "id": channel}]} for minutes in (0, 30)]
        policy = self.ok(self.client.post("/api/reliability/oncall/policies", json={"name": "P", "levels": levels}))
        window = self.window()
        self.incident(item["id"], minutes=45)
        self.assertEqual([oncall.escalate()["pages"] for _ in range(3)], [2, 0, 0], "a suppressed page is recorded once")
        self.cancel(window)
        self.assertEqual([oncall.escalate()["pages"] for _ in range(2)], [1, 0], "level 2 waits its 30 minutes from here")
        self.ok(self.client.put(f"/api/reliability/oncall/policies/{policy['id']}", json={"name": "P", "enabled": False, "levels": levels}))
        state = pc.load(oncall.STATE_FILE, {})
        for value in state.values():
            value["suppressedAt"] = iso(minutes=-40)
        pc.save(oncall.STATE_FILE, state)
        self.assertEqual(oncall.escalate()["pages"], 0)

    def test_values_that_are_not_numbers_are_refused(self):
        soft = TestClient(main.app, base_url="http://localhost", client=("127.0.0.1", 50001),
                          headers={"X-Admin-Key": "admin-test-key", "Content-Type": "application/json"}, raise_server_exceptions=False)
        for text in ('"Infinity"', "1e999", '"nan"'):
            response = soft.post("/api/production/alert-rules", content='{"name":"x","metric":"cpu-percent","threshold":%s}' % text)
            self.assertEqual(response.status_code, 422)
        self.assertEqual(self.ok(self.client.get("/api/production/alert-rules")), [])
        for body in ('{"name":"x","metric":"cpu-percent","windowSeconds":1e999}', '{"name":["\\ud800"],"metric":"cpu-percent"}'):
            self.assertEqual(soft.post("/api/production/alert-rules", content=body).status_code, 422, body)


class RecordTests(Case):
    def test_a_backup_of_accepted_package_names_can_be_restored(self):
        folder = Path(main.PACKAGES_DIR) / "technology-team" / "orders" / "1.0.0+build 5"
        names = ("application/code/__init__.py", "application/my file.json", "application/a+b.jar", "application/\u00e9.txt", "application/.config")
        for name in names:
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text("x", encoding="utf-8")
        data = io.BytesIO()
        cp_backup.write_backup(data, True, "test")
        with zipfile.ZipFile(data) as archive:
            stored = [name for name in archive.namelist() if name != cp_backup.MANIFEST]
        for name in names:
            self.assertIn(f"packages/technology-team/orders/1.0.0+build 5/{name}", stored)
        self.assertEqual([name for name in stored if not cp_backup.safe_member(name)], [])
        for name in ("../x.json", "packages/../teams.json", "/teams.json", "packages\\x", "packages/C:/x", "other/x", "packages//x",
                     ".secret.key", "a b.json"):
            self.assertFalse(cp_backup.safe_member(name), name)

    def test_cancelling_a_release_stops_the_rollout_its_promotion_started(self):
        release = {"id": "r1", "mode": "promotion", "status": "PENDING_APPROVAL", "teamId": "technology-team", "promotionId": "p1", "rolloutId": None}
        calls = []
        operator = {"name": "o", "teamId": "technology-team", "controlPlaneAccess": True, "teamKind": "technology", "roles": ["Owner"]}
        with patch.object(releases, "find", lambda _: dict(release)), patch.object(releases, "store", calls.append), \
                patch.object(promotions, "promotions", lambda: [{"id": "p1", "status": "EXECUTING", "rolloutId": "ro1"}]), \
                patch.object(rollouts, "find", lambda _: {"id": "ro1", "status": "RUNNING"}), \
                patch.object(rollouts, "request_action", lambda *args: calls.append(args[:2])):
            releases.cancel("r1", releases.CancelRequest(), pc.service_request(operator))
        self.assertEqual(calls[0], ("ro1", "abort"))
        self.assertNotEqual(calls[1]["status"], "CANCELLED")

    def test_an_announced_maintenance_does_not_change_the_status_yet(self):
        self.deploy("orders")
        page = self.ok(self.client.post("/api/reliability/status-pages", json={"name": "Dev", "environment": "dev"}))
        notice = {"title": "Upgrade next week", "impact": "maintenance", "status": "scheduled"}
        self.ok(self.client.post(f"/api/reliability/status-pages/{page['id']}/notices", json=notice))
        self.assertEqual(self.ok(self.client.get(f"/api/reliability/status-pages/{page['id']}"))["status"], "operational")
        for body in ({"name": " "}, {"name": "x", "components": [{"name": "A", "applications": ["a"]}, {"name": "A ", "applications": ["b"]}]}):
            self.assertEqual(self.client.post("/api/reliability/status-pages", json={"environment": "dev", **body}).status_code, 422)

    def test_a_promotion_of_too_many_deployments_says_so(self):
        item = {**self.stored(self.deploy("orders")["id"]), "environment": "production", "packageId": "orders:0"}
        stage = next(value["name"] for value in promotions.pipeline()["stages"] if value["environment"] == "production")
        package = main.package_inventory()[0]["packageId"]
        with patch.object(rollouts, "MAX_DEPLOYMENTS", 0), patch.object(pc, "deployments", lambda: [item]):
            checks = promotions.run_checks({"toStage": stage, "teamId": "technology-team", "packageId": package})
        self.assertIn("at most 0", next(value for value in checks if value["check"] == "rollout-size")["detail"])


if __name__ == "__main__":
    unittest.main()
