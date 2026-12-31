"""API management, runtime residue, timer schedules and maintenance windows.

State lives in a temporary data folder; agents are simulated with calls to the test client.
"""
import csv
import hashlib
import io
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import HTTPException

from administrator.app import alert_rules, api_management, delivery_metrics, main, maintenance, runtime_residue, schedules
from administrator.app import prod_common as pc
from administrator.tests import test_administrator as base
from administrator.tests.test_r12_observe_insight import TECH, InsightTestCase, now_iso
from administrator.tests.test_r15_api_management import ApiManagementTests, listener_package
from administrator.tests.test_r20_cp_governance import RealmCase, quiet_client

UTC = timezone.utc
API = "/api/api-management"


class ApiCase(unittest.TestCase):
    setUp = base.AdministratorTests.setUp
    tearDown = base.AdministratorTests.tearDown
    deploy = ApiManagementTests.deploy
    remote_plane = ApiManagementTests.remote_plane
    catalog = ApiManagementTests.catalog
    api = ApiManagementTests.api
    consumer_with_key = ApiManagementTests.consumer_with_key

    def create(self, kind, status=200, headers=None, **fields):
        response = self.client.post(f"{API}/{kind}", json=fields, headers=headers or {})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()


class ConsumerTests(ApiCase):
    def test_a_rename_cannot_duplicate_another_consumer(self):
        self.create("consumers", name="Partner")
        other = self.create("consumers", name="Shop")
        self.create("consumers", 409, name="PARTNER")
        same = self.client.put(f"{API}/consumers/{other['id']}", json={"name": "shop"})
        self.assertEqual(same.status_code, 200)
        # Fixed bug: update_consumer has no duplicate check, create_consumer has one.
        self.assertEqual(self.client.put(f"{API}/consumers/{other['id']}", json={"name": "partner"}).status_code, 409)

    def test_blank_names_are_refused(self):
        for kind in ("consumers", "plans"):
            with self.subTest(kind=kind):
                # Fixed bug: min_length counts the spaces, then the name is stored as "".
                self.assertEqual(self.client.post(f"{API}/{kind}", json={"name": "   "}).status_code, 422)

    def test_an_expired_key_does_not_protect_its_plan_and_consumer(self):
        plan, consumer, issued = self.consumer_with_key()
        values = api_management.store()
        values["keys"][0]["expiresAt"] = now_iso(-60)
        api_management.save_store(values)
        listed = self.client.get(f"{API}/consumers").json()[0]["keys"][0]
        self.assertEqual(listed["status"], "EXPIRED")
        # Fixed bug: the stored status stays ACTIVE, so an expired key still blocks deleting its plan.
        self.assertEqual(self.client.delete(f"{API}/plans/{plan['id']}").status_code, 200)

    def test_an_expired_key_can_be_deleted_and_does_not_protect_its_consumer(self):
        plan, consumer, issued = self.consumer_with_key()
        path = f"{API}/consumers/{consumer['id']}"
        self.assertEqual(self.client.delete(path).status_code, 409)  # active keys do
        second = self.client.post(f"{path}/keys", json={"planId": plan["id"]}).json()["key"]
        values = api_management.store()
        for key in values["keys"]:
            key["expiresAt"] = now_iso(-60)
        api_management.save_store(values)
        self.assertEqual(self.client.delete(f"{API}/keys/{second['id']}").status_code, 200)
        self.assertEqual(self.client.delete(path).status_code, 200)
        self.assertEqual((api_management.store()["consumers"], api_management.store()["keys"]), ([], []))

    def test_updates_cannot_blank_a_name(self):
        for kind in ("consumers", "plans"):
            item = self.create(kind, name="kept")
            with self.subTest(kind=kind):
                self.assertEqual(self.client.put(f"{API}/{kind}/{item['id']}", json={"name": " \t"}).status_code, 422)
                self.assertEqual(api_management.store()[kind][0]["name"], "kept")

    def test_duplicates_stored_earlier_stay_editable(self):
        values = api_management.store()
        values["consumers"] = [{"id": key, "teamId": TECH, "name": "Same", "status": "ACTIVE"} for key in ("c1", "c2")]
        api_management.save_store(values)
        self.assertEqual(self.client.put(f"{API}/consumers/c1", json={"name": "Same", "contact": "ops"}).status_code, 200)

    def test_limits_are_validated_and_split_over_instances(self):
        for fields in ({"ratePerMinute": -1}, {"dailyQuota": 1.5}, {"ratePerMinute": 10**7}):
            with self.subTest(fields=fields):
                self.create("plans", 422, name="p", **fields)
        for limit, instances, expected in ((None, 3, None), (0, 3, 0), (1, 3, 1), (10, 3, 4), (9, 3, 3)):
            with self.subTest(limit=limit, instances=instances):
                self.assertEqual(api_management.per_instance(limit, instances), expected)

    def test_unknown_records_answer_404(self):
        for method, path, body in (("PUT", "plans/x", {"name": "n"}), ("DELETE", "plans/x", None), ("PUT", "consumers/x", {"name": "n"}),
                                   ("DELETE", "consumers/x", None), ("POST", "consumers/x/suspend", None), ("POST", "consumers/x/keys", {}),
                                   ("POST", "keys/x/revoke", None), ("DELETE", "keys/x", None), ("GET", "catalog/x", None),
                                   ("GET", "deployments/x/openapi", None), ("GET", "deployments/x/policy", None)):
            with self.subTest(method=method, path=path):
                self.assertEqual(self.client.request(method, f"{API}/{path}", json=body).status_code, 404)

    def test_key_applicability(self):
        moment = pc.utcnow()
        key = {"status": "ACTIVE", "teamId": TECH, "consumerId": "c", "expiresAt": now_iso(60), "environments": ["dev"]}
        item, consumers = {"teamId": TECH, "environment": "dev"}, {"c": {"status": "ACTIVE"}}
        self.assertTrue(api_management.key_applies(key, item, consumers, moment))
        for change in ({"status": "REVOKED"}, {"teamId": "other"}, {"consumerId": "gone"}, {"expiresAt": now_iso(-1)}, {"environments": ["production"]}):
            with self.subTest(change=change):
                self.assertFalse(api_management.key_applies({**key, **change}, item, consumers, moment))
        self.assertFalse(api_management.key_applies(key, item, {"c": {"status": "SUSPENDED"}}, moment))

    def test_a_key_for_one_api_never_becomes_a_key_for_all(self):
        self.deploy()
        orders = self.api("GET /v1/orders/{id}")
        self.consumer_with_key(apiIds=[orders["id"]])
        item = main.read_json(main.DEPLOYMENTS_FILE, [])[0]
        routes = [route for route in api_management.deployment_routes(item) if route["id"] != orders["id"]]
        self.assertIsNone(api_management.policy_for(item, routes=routes))  # its only API is gone

    def test_retirement_follows_the_sunset_date(self):
        moment = datetime(2026, 1, 2, tzinfo=UTC)
        for state, sunset, retire, expected in (("active", None, False, "active"), ("deprecated", "2026-01-01T00:00:00Z", False, "deprecated"),
                                                ("deprecated", "2026-01-01T00:00:00Z", True, "retired"), ("deprecated", "2026-01-02T00:00:00Z", True, "retired"),
                                                ("deprecated", "2026-01-03T00:00:00Z", True, "deprecated"), ("retired", None, False, "retired")):
            with self.subTest(state=state, sunset=sunset, retire=retire):
                self.assertEqual(api_management.effective_state({"state": state, "sunsetAt": sunset, "retireAtSunset": retire}, moment), expected)

    def test_viewers_cannot_change_and_never_see_the_policy(self):
        self.client.post("/api/data-planes", json={"id": "remote", "name": "Remote", "type": "agent", "namespaces": ["team-a"]})
        self.client.post("/api/teams", json={"id": "a", "name": "A", "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "team-a"}]})
        viewer = self.client.post("/api/teams/a/tokens", json={"name": "v", "principalId": "v", "roles": ["Application Viewer"]}).json()
        headers = {"X-Control-Plane-Key": viewer["token"]}
        self.create("consumers", 403, headers, name="x")
        self.create("plans", 403, headers, name="x")
        item = self.deploy()
        self.assertEqual(self.client.get(f"{API}/deployments/{item['id']}/policy", headers=headers).status_code, 404)

    def test_a_port_that_is_not_a_decimal_number_does_not_break_the_catalog(self):
        self.deploy()
        listener = {"taskId": "t", "taskName": "T", "starter": True, "activityId": "a", "type": "http_listener", "config": {"path": "/x"}}
        for port, shown in (("8085", True), ("0", False), ("70000", False), ("abc", False), ("\u00b2", False)):
            with self.subTest(port=port), patch.object(api_management, "package_listeners", return_value=[
                    {**listener, "config": {"path": "/x", "port": port}}]):
                # Fixed bug: "\u00b2".isdigit() is True but int() refuses it: the whole catalog answers 500.
                response = quiet_client().get(f"{API}/catalog")
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(all(entry["endpoints"][0]["baseUrl"] is not None for entry in response.json()["apis"]), shown)


class UsageTests(ApiCase):
    def setUp(self):
        base.AdministratorTests.setUp(self)
        self.agent = {"X-Control-Plane-Key": self.remote_plane()}
        self.item = self.deploy(plane="remote")
        self.endpoint = f"/api/data-planes/remote/agent/deployments/{self.item['id']}/api-usage"

    def document(self, calls=4, **row):
        return {"format": "mina-api-usage", "version": 1, "deploymentId": self.item["id"], "to": main.now(),
                "rows": [{"route": "GET /v1/orders/{id}", "calls": calls, "ok": calls, **row}]}

    def totals(self, **query):
        return self.client.get(f"{API}/usage", params=query).json()["totals"]

    def test_a_rejected_upload_stores_nothing(self):
        batch = [self.document(), {"format": "mina-api-usage", "rows": "damaged"}]
        for _ in range(3):  # the agent keeps its files and sends them again after an error
            response = self.client.post(self.endpoint, headers=self.agent, json={"files": batch})
        # Fixed bug: files before the damaged one are stored although the answer is 422, so every retry counts them again.
        self.assertEqual(self.totals()["calls"], 0 if response.status_code == 422 else 12, response.text)

    def test_forged_and_absurd_values_are_bounded(self):
        rows = [{"calls": -5}, {"calls": True}, {"calls": "9"}, {"calls": 10**30}, {"route": "GET <x>", "calls": 7}, {"consumerId": "a b", "calls": 7}]
        for row in rows:
            api_management.ingest(self.document(**{"calls": 1, **row}), self.item["id"])
        self.assertEqual(self.totals()["calls"], 10**9)

    def test_only_the_own_agent_can_report(self):
        for headers, status in (({}, 403), ({"X-Control-Plane-Key": "mina-agent_x"}, 401)):
            with self.subTest(status=status):
                self.assertEqual(self.client.post(self.endpoint, headers=headers, json={"files": []}).status_code, status)
        other = self.endpoint.replace(self.item["id"], "unknown")
        self.assertEqual(self.client.post(other, headers=self.agent, json={"files": []}).status_code, 404)

    def test_window_and_filters(self):
        api_management.ingest(self.document(3), self.item["id"])
        api_management.ingest({**self.document(5), "to": (pc.utcnow() - timedelta(hours=30)).isoformat()}, self.item["id"])
        self.assertEqual((self.totals(hours=24)["calls"], self.totals(hours=48)["calls"], self.totals(hours=0)["calls"]), (3, 8, 3))
        self.assertEqual((self.totals(consumerId="")["calls"], self.totals(consumerId="none")["calls"], self.totals(apiId="none")["calls"]), (3, 0, 0))

    def test_averages_use_only_timed_calls(self):
        api_management.ingest(self.document(10, latencySumMs=100.0, latencyMaxMs=60.0, timedCalls=4), self.item["id"])
        api_management.ingest(self.document(10, latencySumMs=20.0, latencyMaxMs=20.0, timedCalls=1), self.item["id"])
        row, = self.client.get(f"{API}/usage").json()["rows"]
        self.assertEqual((row["calls"], row["averageMs"], row["maxMs"], row["errorRatePercent"]), (20, 24.0, 60.0, 0.0))

    def test_csv_matches_the_json_and_is_formula_safe(self):
        api_management.ingest(self.document(2), self.item["id"])
        values = api_management.store()
        values["consumers"].append({"id": "c1", "teamId": TECH, "name": "=cmd()", "status": "ACTIVE"})
        api_management.save_store(values)
        api_management.ingest(self.document(3, consumerId="c1"), self.item["id"])
        rows = list(csv.DictReader(io.StringIO(self.client.get(f"{API}/usage.csv").text)))
        self.assertEqual({row["consumer"]: row["calls"] for row in rows}, {"'=cmd()": "3", "anonymous": "2"})

    def test_stored_keys_are_hashes(self):
        _, _, issued = self.consumer_with_key()
        key, = api_management.store()["keys"]
        self.assertEqual(key["hash"], hashlib.sha256(issued.json()["value"].encode()).hexdigest())
        self.assertNotIn(issued.json()["value"], str(key))


class ResidueTests(InsightTestCase):
    def setUp(self):
        super().setUp()
        self.manager, self.viewer = self.team()
        runtime_residue.OBSERVED.clear()
        self.addCleanup(runtime_residue.OBSERVED.clear)
        patcher = patch.dict(runtime_residue.SETTINGS, {"graceSeconds": 0})
        patcher.start()
        self.addCleanup(patcher.stop)

    def record(self, identifier, team="payments", **fields):
        self.deployment(identifier, "orders", team)
        values = main.read_json(main.DEPLOYMENTS_FILE, [])
        values[-1].update(updatedAt=now_iso(-600), **fields)
        main.write_json(main.DEPLOYMENTS_FILE, values)
        return values[-1]

    def observe(self, item, **payload):
        runtime_residue.on_report("remote", item["id"], item, {"state": "RUNNING", "instances": [{"id": "w1", "state": "RUNNING", "pid": 7}], **payload}, False)

    def kinds(self, headers=None):
        return {row["deploymentId"]: row["kind"] for row in self.client.get("/api/delivery/runtime-residue", headers=headers or {}).json()["findings"]}

    def test_classification_by_stored_state(self):
        for state, kind in (("STOPPED", "stop-not-applied"), ("UNDEPLOYED", "stop-not-applied"), ("RUNNING", "previous-generation")):
            self.observe(self.record(state.lower(), state=state))
        runtime_residue.on_report("remote", "deleted", None, {"state": "RUNNING"}, False)
        self.assertEqual(self.kinds(), {"stopped": "stop-not-applied", "undeployed": "stop-not-applied", "running": "previous-generation",
                                        "deleted": "unknown-deployment"})

    def test_confirmation_or_acceptance_ends_the_observation(self):
        item = self.record("dep", state="STOPPED")
        self.observe(item)
        self.observe(item, state="STOPPED", instances=[])
        self.assertEqual(self.kinds(), {})
        self.observe(item)
        runtime_residue.on_report("remote", "dep", item, {}, True)
        self.assertEqual(self.kinds(), {})

    def test_grace_period_and_expiry(self):
        item = self.record("dep", state="STOPPED")
        with patch.dict(runtime_residue.SETTINGS, {"graceSeconds": 60}):
            self.observe(item)
            self.assertEqual(self.kinds(), {})
            entry = runtime_residue.OBSERVED[("remote", "dep")]
            entry["firstSeen"] -= 61
            self.assertEqual(self.kinds(), {"dep": "stop-not-applied"})
            entry["lastSeen"] -= runtime_residue.expiry_seconds() + 1
            self.assertEqual(self.kinds(), {})
        self.assertEqual(runtime_residue.OBSERVED, {})

    def test_observations_are_bounded(self):
        item = self.record("dep", state="STOPPED")
        with patch.object(runtime_residue, "MAX_OBSERVED", 3):
            for index in range(6):
                with patch.object(runtime_residue.time, "time", return_value=time.time() + index):
                    self.observe({**item, "id": f"d{index}"})
        self.assertEqual(sorted(key[1] for key in runtime_residue.OBSERVED), ["d3", "d4", "d5"])

    def test_teams_and_roles(self):
        self.observe(self.record("mine", state="STOPPED"))
        self.observe(self.record("theirs", TECH, state="STOPPED"))
        self.assertEqual(self.kinds(self.viewer), {"mine": "stop-not-applied"})
        for action in ("force-stop", "clear", "dismiss", "restart"):
            for headers, identifier, status in ((self.viewer, "mine", 403), (self.manager, "theirs", 404)):
                with self.subTest(action=action, status=status):
                    response = self.client.post(f"/api/delivery/runtime-residue/{identifier}/{action}", headers=headers)
                    self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(self.client.post("/api/delivery/runtime-residue/mine/dismiss", headers=self.manager).json()["dismissed"], 1)
        self.assertEqual(self.kinds(), {"theirs": "stop-not-applied"})

    def test_force_stop_and_clear_need_a_deployment_that_is_not_running(self):
        self.record("live", state="RUNNING")
        self.record("off", state="STOPPED", instances=[{"id": "w", "state": "RUNNING"}, {"id": "x", "state": "FAILED"}])
        for action in ("force-stop", "clear"):
            self.assertEqual(self.client.post(f"/api/delivery/runtime-residue/live/{action}").status_code, 409)
        self.assertEqual(self.client.post("/api/delivery/runtime-residue/off/restart").status_code, 409)
        self.assertEqual(self.client.post("/api/delivery/runtime-residue/off/clear").json()["cleared"], 1)
        self.assertEqual([worker["state"] for worker in pc.deployment("off")["instances"]], ["STOPPED", "FAILED"])
        self.ok(self.client.post("/api/delivery/runtime-residue/off/force-stop"))
        self.assertIs(pc.deployment("off")["forceStop"], True)

    def test_an_unconfirmed_stop_is_reported_after_five_minutes(self):
        self.record("dep", state="STOPPED", message="Stop requested by ann")
        self.assertEqual(self.kinds(), {"dep": "stop-unconfirmed"})
        self.record("new", state="STOPPED", message="Stop requested by ann")
        values = main.read_json(main.DEPLOYMENTS_FILE, [])
        values[-1]["updatedAt"] = now_iso(-240)
        main.write_json(main.DEPLOYMENTS_FILE, values)
        self.assertEqual(self.kinds(), {"dep": "stop-unconfirmed"})


class MultiTeamResidueTests(RealmCase):
    def test_findings_of_every_team_of_a_directory_user(self):
        headers = self.two_teams()
        findings = [{"severity": "critical", "teamId": team, "deploymentId": team} for team in ("delivery-a", "delivery-b", "technology-team")]
        with patch.object(runtime_residue, "findings", return_value=findings):
            rows = self.client.get("/api/delivery/runtime-residue", headers=headers).json()["findings"]
        # Fixed bug: visible_findings uses the active team only although reads span all of the user's teams.
        self.assertEqual([row["teamId"] for row in rows], ["delivery-a", "delivery-b"])

    def test_delivery_metrics_of_the_other_own_team(self):
        headers = self.two_teams()
        self.assertEqual(self.client.get("/api/delivery/metrics", headers=headers, params={"teamId": "technology-team"}).status_code, 403)
        for team in ("delivery-a", "delivery-b"):
            with self.subTest(team=team):
                # Fixed bug: delivery_metrics.report allows the active team only.
                self.assertEqual(self.client.get("/api/delivery/metrics", headers=headers, params={"teamId": team}).status_code, 200)


    def test_delivery_metrics_cover_every_own_team_unless_narrowed(self):
        headers = self.two_teams()
        event = {"packageId": "p:1", "environment": "dev", "application": "p", "first": True, "failed": False, "restoredAt": None, "failure": None}
        events = [{**event, "teamId": team, "deploymentId": team, "time": pc.utcnow() - timedelta(hours=1)} for team in ("delivery-a", "delivery-b", TECH)]
        incidents = [{"teamId": team, "status": "FIRING"} for team in ("delivery-a", "delivery-b", TECH)]
        pc.save(alert_rules.INCIDENTS_FILE, incidents)
        with patch.object(delivery_metrics, "change_events", return_value=events):
            for extra, params, count, team in (({}, {}, 2, None), ({"X-Mina-Team": "delivery-b"}, {}, 1, "delivery-b"),
                                               ({}, {"teamId": "delivery-a"}, 1, "delivery-a")):
                with self.subTest(extra=extra, params=params):
                    data = self.client.get("/api/delivery/metrics", headers={**headers, **extra}, params=params).json()
                    self.assertEqual((data["overall"]["deployments"], data["incidents"]["open"], data["teamId"]), (count, count, team))
            data = self.client.get("/api/delivery/metrics").json()
            self.assertEqual((data["overall"]["deployments"], data["incidents"]["open"], data["teamId"]), (3, 3, None))


class ScheduleTests(InsightTestCase):
    ONCE = {"name": "Close", "type": "once"}

    def setUp(self):
        super().setUp()
        self.package("orders")
        self.item = self.deployment("dep", "orders")

    def blackout(self, **fields):
        return self.client.post("/api/runtime-ops/schedules/dep/blackouts", json={**self.ONCE, "startsAt": now_iso(60), "endsAt": now_iso(120), **fields})

    def test_long_expired_windows_do_not_use_up_the_limit(self):
        old = [{"id": str(index), "name": "old", "type": "once", "startsAt": now_iso(-40 * 86400), "endsAt": now_iso(-39 * 86400)}
               for index in range(schedules.MAX_BLACKOUTS)]
        schedules.oc.save(schedules.SCHEDULES_FILE, {"dep": {"starters": {}, "blackouts": old, "pauseDuringMaintenance": False}})
        # Fixed bug: _update prunes expired windows after the change, so the limit check still counts them (409 on every attempt).
        self.assertEqual(self.blackout().status_code, 200)

    def test_a_window_in_the_past_is_not_silently_dropped(self):
        response = self.blackout(startsAt=now_iso(-20 * 86400), endsAt=now_iso(-19 * 86400))
        # Fixed bug: it answers 200 and audits the creation, but the window is pruned in the same call.
        self.assertTrue(response.status_code == 422 or response.json()["blackouts"], response.text)

    def test_the_limit_holds_for_current_windows(self):
        with patch.object(schedules, "MAX_BLACKOUTS", 2):
            self.assertEqual([self.blackout().status_code for _ in range(3)], [200, 200, 409])
        self.assertEqual(len(schedules.document("dep")["blackouts"]), 2)

    def test_validation(self):
        daily = {"type": "daily", "dailyStart": "22:00", "dailyEnd": "02:00"}
        for fields, status in (({"endsAt": now_iso(30)}, 422), ({"endsAt": now_iso(40 * 86400)}, 422), ({"startsAt": "soon"}, 422), ({"type": "odd"}, 422),
                               ({**daily, "dailyEnd": "22:00"}, 422), ({**daily, "dailyStart": "24:00"}, 422), ({**daily, "days": []}, 422),
                               ({**daily, "days": [7]}, 422), ({"starterIds": ["none"]}, 404), ({"name": ""}, 422), ({"name": " "}, 422), (daily, 200)):
            with self.subTest(fields=fields):
                self.assertEqual(self.blackout(**fields).status_code, status)

    def test_daily_windows_cross_midnight(self):
        window = {"type": "daily", "dailyStart": "22:00", "dailyEnd": "02:00", "days": [0]}  # starts on Mondays only
        monday = datetime(2026, 6, 1, tzinfo=UTC)
        for hours, active in ((21.9, False), (22, True), (25.9, True), (26, False), (1, False), (46, False)):
            with self.subTest(hours=hours):
                self.assertEqual(schedules.occurrence(window, monday + timedelta(hours=hours)) is not None, active)
        start, end = schedules.next_occurrence(window, monday + timedelta(hours=26))
        self.assertEqual((start, end - start), (monday + timedelta(days=7, hours=22), timedelta(hours=4)))
        self.assertIsNone(schedules.next_occurrence({**window, "days": []}, monday))

    def test_a_blackout_pauses_the_listed_starters_only_while_it_lasts(self):
        self.ok(self.blackout(starterIds=["orders"]))
        self.assertEqual(schedules.paused_reasons(self.item), {})
        self.assertIn("orders", schedules.paused_reasons(self.item, pc.utcnow() + timedelta(seconds=90)))
        self.assertEqual(schedules.paused_reasons(self.item, pc.utcnow() + timedelta(seconds=130)), {})
        identifier = schedules.document("dep")["blackouts"][0]["id"]
        self.ok(self.client.delete(f"/api/runtime-ops/schedules/dep/blackouts/{identifier}"))
        self.assertEqual(self.client.delete(f"/api/runtime-ops/schedules/dep/blackouts/{identifier}").status_code, 404)

    def test_pause_and_resume(self):
        path = "/api/runtime-ops/schedules/dep/orders"
        self.ok(self.client.post(f"{path}/pause", json={"reason": "stock take"}))
        self.assertIn("orders", schedules.paused_reasons(self.item))
        self.assertEqual(self.client.post(f"{path}/resume", json={"reason": "  "}).status_code, 422)
        self.ok(self.client.post(f"{path}/resume", json={"reason": "finished"}))
        self.assertEqual(schedules.paused_reasons(self.item), {})
        self.assertEqual(self.client.post("/api/runtime-ops/schedules/dep/none/pause", json={"reason": "test"}).status_code, 404)

    def test_teams_and_roles(self):
        manager, viewer = self.team()
        self.package("orders", "payments")
        self.deployment("mine", "orders", "payments")
        for headers, deployment, status in ((viewer, "mine", 403), (manager, "dep", 404), (manager, "mine", 200)):
            with self.subTest(deployment=deployment, status=status):
                response = self.client.put(f"/api/runtime-ops/schedules/{deployment}/settings", headers=headers, json={"pauseDuringMaintenance": True})
                self.assertEqual(response.status_code, status, response.text)


class MaintenanceTests(InsightTestCase):
    PATH = "/api/production/maintenance-windows"

    def window(self, **fields):
        return self.client.post(self.PATH, json={"name": "W", "startsAt": now_iso(-60), "endsAt": now_iso(3600), **fields})

    def test_cancelling_twice_keeps_who_cancelled_first(self):
        window = self.ok(self.window())
        first = self.ok(self.client.post(f"{self.PATH}/{window['id']}/cancel"))
        again = self.client.post(f"{self.PATH}/{window['id']}/cancel")
        # Fixed bug: a second cancel answers 200 and overwrites cancelledAt and cancelledBy.
        self.assertEqual((again.status_code, maintenance.windows()[0]["cancelledAt"]), (409, first["cancelledAt"]))

    def test_validation(self):
        for fields, status in (({"endsAt": now_iso(-120)}, 422), ({"endsAt": now_iso(32 * 86400)}, 422), ({"startsAt": "now"}, 422), ({"name": ""}, 422), ({"name": " "}, 422),
                               ({"suppressAlerts": False}, 422), ({"dataPlaneIds": ["none"]}, 404), ({"deploymentIds": ["none"]}, 404)):
            with self.subTest(fields=fields):
                self.assertEqual(self.window(**fields).status_code, status)

    def test_scope_and_time(self):
        self.deployment("dep", "orders")
        self.remote_plane()
        self.ok(self.window(deploymentIds=["dep"], freezeChanges=True))
        self.ok(self.window(dataPlaneIds=["remote"], suppressAlerts=False, freezeChanges=True))
        self.ok(self.window(startsAt=now_iso(600)))
        self.assertTrue(maintenance.suppressing(deployment_id="dep"))
        self.assertFalse(maintenance.suppressing(plane_id="remote"))
        self.assertFalse(maintenance.suppressing(deployment_id="other"))
        self.assertTrue(maintenance.freezing(deployment_id="other", plane_id="remote"))
        self.assertFalse(maintenance.freezing(deployment_id="other", plane_id="localhost"))
        self.assertFalse(maintenance.freezing(global_only=True))

    def test_which_requests_a_freeze_covers(self):
        cases = (("GET", "/api/deployments/d", None), ("POST", "/api/deployments", {"global": True}), ("POST", "/api/deployments/preflight", None),
                 ("POST", "/api/deployments/d/stop", None), ("POST", "/api/deployments/d/kill", None), ("POST", "/api/deployments/d/revert", None),
                 ("POST", "/api/deployments/d/start", {"deploymentId": "d"}), ("DELETE", "/api/deployments/d", {"deploymentId": "d"}),
                 ("PUT", "/api/deployments/d/secrets", {"deploymentId": "d"}), ("PUT", "/api/packages/a/1/environments/dev", {"global": True}),
                 ("POST", "/api/production/promotions/p/execute", {"global": True}), ("POST", "/api/production/promotions/p/approve", None),
                 ("POST", "/api/governance/secrets/d/KEY/rollback", {"deploymentId": "d"}), ("POST", "/api/teams", None))
        for method, path, expected in cases:
            with self.subTest(method=method, path=path):
                self.assertEqual(maintenance.freeze_target(method, path), expected)
        self.assertIsNone(maintenance.freeze_target("POST", "/api/deployments/bulk", {"action": "stop"}))
        for body in ({"action": "start"}, {"action": "undeploy"}, None, ["stop"]):
            self.assertEqual(maintenance.freeze_target("POST", "/api/deployments/bulk", body), {"global": True, "bulk": True})

    def test_an_override_needs_the_technology_team_and_is_audited(self):
        manager, _ = self.team()
        self.deployment("mine", "orders", "payments")
        self.ok(self.window(freezeChanges=True))
        override = {"X-MINA-Freeze-Override": "urgent fix"}
        path = "/api/deployments/mine/restart"
        self.assertEqual(self.client.post(path, headers=manager).status_code, 423)
        self.assertEqual(self.client.post(path, headers={**manager, **override}).status_code, 423)
        self.assertEqual(self.client.post(path).status_code, 423)
        self.assertNotIn("freeze.override", self.audit_actions())
        self.assertNotEqual(self.client.post(path, headers=override).status_code, 423)
        self.assertIn("freeze.override", self.audit_actions())
        self.assertEqual(self.client.post(path, headers={"X-Admin-Key": "wrong"}).status_code, 401)

    def test_teams_see_no_foreign_ids(self):
        manager, _ = self.team()
        self.deployment("mine", "orders", "payments")
        self.deployment("theirs", "orders", plane="localhost")
        self.ok(self.window(name="both", deploymentIds=["mine", "theirs"]))
        self.ok(self.window(name="foreign", deploymentIds=["theirs"]))
        self.ok(self.window(name="global"))
        self.assertEqual([(row["name"], row["deploymentIds"]) for row in self.client.get(self.PATH, headers=manager).json()],
                         [("both", ["mine"]), ("global", [])])
        self.assertEqual(self.client.post(self.PATH, headers=manager, json={}).status_code, 422)
        self.assertEqual(self.client.post(self.PATH, headers=manager, json={"name": "x", "startsAt": now_iso(), "endsAt": now_iso(60)}).status_code, 403)

    def test_expired_windows_leave_the_default_list(self):
        pc.save(maintenance.WINDOWS_FILE, [{"id": "a", "name": "past", "startsAt": now_iso(-200), "endsAt": now_iso(-100)},
                                           {"id": "b", "name": "next", "startsAt": now_iso(100), "endsAt": now_iso(200)}])
        self.assertEqual([(row["name"], row["status"]) for row in self.client.get(self.PATH).json()], [("next", "SCHEDULED")])
        self.assertEqual(len(self.client.get(self.PATH, params={"includeExpired": True}).json()), 2)


class ReasonTests(unittest.TestCase):
    def test_reasons_are_trimmed_before_they_are_measured(self):
        for value in (None, "", "ab", "  a  "):
            with self.subTest(value=value), self.assertRaises(HTTPException):
                schedules.oc.require_reason(value)
        self.assertEqual(schedules.oc.require_reason(" abc "), "abc")


if __name__ == "__main__":
    unittest.main()
