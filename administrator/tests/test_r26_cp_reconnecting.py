"""A starter that lost its connection is visible in the application list, the detail, the metrics and the alert rules."""
import threading
import time
import unittest
from datetime import timedelta
from unittest.mock import patch

from administrator.app import alert_rules, failed_jobs, ops_common
from administrator.app import prod_common as pc
from administrator.tests.test_cp_feature_runtime_ops import RuntimeOpsTestCase


def instance(name="i1", waiting="reconnecting", **starters):
    return {"instanceId": name, "starters": {"orders": {"paused": False, "waitingFor": waiting}, **starters}}


class ReconnectingTests(RuntimeOpsTestCase):
    def setUp(self):
        super().setUp()
        self.agent_headers = self.remote_plane()
        self.item = self.deployment()
        stored = pc.core().read_json(pc.core().DEPLOYMENTS_FILE, [])
        for value in stored:
            value["state"] = "RUNNING"
        pc.core().write_json(pc.core().DEPLOYMENTS_FILE, stored)
        self.clock = [time.monotonic()]
        patcher = patch.object(ops_common.time, "monotonic", side_effect=lambda: self.clock[0])
        patcher.start()
        self.addCleanup(patcher.stop)

    def status(self, *instances, after=0):
        self.clock[0] += after
        ops_common.record_status(self.item["id"], "remote", list(instances))

    def listed(self):
        return next(value for value in self.ok(self.client.get("/api/deployments")) if value["id"] == self.item["id"])

    def test_the_list_and_the_detail_say_how_long_the_connection_is_lost(self):
        self.status(instance(waiting=None))
        self.assertNotIn("reconnecting", self.listed())
        self.status(instance(), after=10)
        for _ in range(9):
            self.status(instance(), after=10)
        for item in (self.listed(), self.ok(self.client.get(f"/api/deployments/{self.item['id']}"))):
            [row] = item["reconnecting"]
            self.assertEqual((row["taskId"], row["seconds"], row["atLeast"], row["instances"]), ("orders", 90, False, 1))

    def test_a_connection_lost_before_the_first_status_is_marked_as_at_least(self):
        self.status(instance())
        self.assertTrue(self.listed()["reconnecting"][0]["atLeast"])
        self.status(instance(), after=300)
        row = self.listed()["reconnecting"][0]
        self.assertEqual((row["seconds"], row["atLeast"]), (0, True), "nobody knows what happened in the silence")

    def test_a_short_return_starts_the_time_again(self):
        self.status(instance())
        self.status(instance(), after=30)
        self.status(instance(waiting=None), after=10)
        self.assertNotIn("reconnecting", self.listed())
        self.status(instance(), after=10)
        self.assertEqual((self.listed()["reconnecting"][0]["seconds"], self.listed()["reconnecting"][0]["atLeast"]), (0, False))

    def test_other_reasons_to_wait_are_not_a_lost_connection(self):
        for reason in ("paused", "capacity", None):
            self.status(instance(waiting=reason))
            self.assertNotIn("reconnecting", self.listed())

    def test_several_instances_are_counted_and_the_longest_comes_first(self):
        self.status(instance(waiting=None))
        self.status(instance("i1", None, nightly={"waitingFor": "reconnecting"}), after=10)
        self.status(instance("i1", nightly={"waitingFor": "reconnecting"}), instance("i2"), after=10)
        self.assertEqual([(row["taskId"], row["instances"]) for row in self.listed()["reconnecting"]], [("nightly", 1), ("orders", 2)])

    def test_an_old_status_and_a_stopped_application_show_nothing(self):
        self.status(instance())
        self.assertTrue(ops_common.reconnecting({"id": self.item["id"], "state": "RUNNING"}))
        self.assertEqual(ops_common.reconnecting({"id": self.item["id"], "state": "STOPPED"}), [])
        self.clock[0] += 181
        self.assertNotIn("reconnecting", self.listed())

    def test_the_runtime_pages_show_it_and_internal_values_stay_inside(self):
        self.status(instance())
        self.assertEqual(self.ok(self.client.get("/api/runtime-ops/overview"))["reconnectingStarters"], 1)
        self.assertNotIn("links", ops_common.status_of(self.item["id"]))
        self.assertNotIn("receivedMonotonic", ops_common.status_of(self.item["id"]))

    def test_an_alert_rule_can_watch_the_time_without_connection(self):
        self.status(instance(waiting=None))
        self.status(instance(), after=10)
        for _ in range(8):
            self.status(instance(), after=40)
        rule = {"name": "Connection lost", "metric": "starter-disconnected"}
        value = self.ok(self.client.post("/api/production/alert-rules/preview", json=rule))
        self.assertEqual((value["threshold"], value["breaches"], value["items"][0]["value"]), (300, 1, 320))
        self.ok(self.client.post("/api/production/alert-rules", json=rule))
        alert_rules.evaluate()
        incidents = pc.load(alert_rules.INCIDENTS_FILE, [])
        self.assertEqual([row["status"] for row in incidents], ["FIRING"])
        self.status(instance(waiting=None), after=10)
        alert_rules.evaluate()
        self.assertEqual(pc.load(alert_rules.INCIDENTS_FILE, [])[0]["status"], "RESOLVED")

    def restart(self, seconds=20):
        """What a restart of the Control Plane leaves: the files, not the memory."""
        path = pc.data_path(ops_common.name(ops_common.LOST_FILE))
        if path.exists():
            stored = pc.core().read_json(path, {})
            stored["seenAt"] = pc.stamp(pc.utcnow() - timedelta(seconds=seconds))
            stored["deployments"] = {key: {task: pc.stamp(pc.parse_time(since) - timedelta(seconds=400)) for task, since in value.items()}
                                     for key, value in stored["deployments"].items()}
            pc.core().write_json(path, stored)
        ops_common.clear_status()

    def test_a_restart_of_the_control_plane_does_not_start_the_time_again(self):
        self.status(instance(waiting=None))
        self.status(instance(), after=10)
        self.restart()
        self.assertNotIn("reconnecting", self.listed())
        self.status(instance())
        [row] = self.listed()["reconnecting"]
        self.assertGreaterEqual(row["seconds"], 399)
        self.assertFalse(row["atLeast"])

    def test_a_long_stop_of_the_control_plane_does_not_claim_an_old_time(self):
        self.status(instance(waiting=None))
        self.status(instance(), after=10)
        self.restart(seconds=3600)
        self.status(instance())
        [row] = self.listed()["reconnecting"]
        self.assertEqual((row["seconds"], row["atLeast"]), (0, True))

    def test_a_connection_that_is_back_after_the_restart_is_forgotten(self):
        self.status(instance(waiting=None))
        self.status(instance(), after=10)
        self.restart()
        self.status(instance(waiting=None))
        self.assertEqual(pc.load(ops_common.name(ops_common.LOST_FILE), {})["deployments"], {})
        ops_common.clear_status()
        self.status(instance())
        self.assertTrue(self.listed()["reconnecting"][0]["atLeast"])

    def test_the_file_is_written_when_something_changes_not_with_every_report(self):
        with patch.object(ops_common, "save", wraps=ops_common.save) as written:
            for _ in range(20):
                self.status(instance(waiting=None), after=5)
            self.assertEqual(written.call_count, 0)
            for _ in range(20):
                self.status(instance(), after=5)
            self.assertEqual(written.call_count, 1)
            for _ in range(10):
                self.status(instance(), after=5)
            self.assertEqual(written.call_count, 2)
            self.status(instance(waiting=None), after=5)
            self.assertEqual(written.call_count, 3)

    def test_a_file_that_cannot_be_written_or_is_damaged_does_not_stop_the_status(self):
        with patch.object(ops_common, "save", side_effect=OSError("disk full")):
            self.status(instance())
        self.assertEqual(len(self.listed()["reconnecting"]), 1)
        for damage in ([], {"seenAt": 5}, {"seenAt": pc.stamp(), "deployments": []},
                       {"seenAt": pc.stamp(), "deployments": {self.item["id"]: {"orders": "never"}}}):
            with self.subTest(damage):
                pc.core().write_json(pc.data_path(ops_common.name(ops_common.LOST_FILE)), damage)
                ops_common.clear_status()
                self.status(instance())
                self.assertTrue(self.listed()["reconnecting"][0]["atLeast"])

    def test_an_alert_stays_open_over_a_restart_and_closes_when_the_application_stops(self):
        self.ok(self.client.post("/api/production/alert-rules", json={"name": "Lost", "metric": "starter-disconnected", "threshold": 5}))
        self.status(instance(waiting=None))
        self.status(instance(), after=10)
        self.status(instance(), after=10)
        alert_rules.evaluate()
        self.restart()
        alert_rules.evaluate()
        self.assertEqual([row["status"] for row in pc.load(alert_rules.INCIDENTS_FILE, [])], ["FIRING"], "nothing is known yet")
        self.status(instance())
        alert_rules.evaluate()
        self.assertEqual([row["status"] for row in pc.load(alert_rules.INCIDENTS_FILE, [])], ["FIRING"])
        stored = pc.core().read_json(pc.core().DEPLOYMENTS_FILE, [])
        stored[0]["state"] = "STOPPED"
        pc.core().write_json(pc.core().DEPLOYMENTS_FILE, stored)
        alert_rules.evaluate()
        self.assertEqual([row["status"] for row in pc.load(alert_rules.INCIDENTS_FILE, [])], ["RESOLVED"])

    def test_reports_from_many_threads_leave_one_true_picture(self):
        ids = [f"d{index}" for index in range(8)]

        def work(deployment_id):
            for turn in range(20):
                ops_common.record_status(deployment_id, "remote", [instance(waiting="reconnecting" if turn % 2 or deployment_id < "d4" else None)])
        threads = [threading.Thread(target=work, args=(value,)) for value in ids]
        [thread.start() for thread in threads]
        [thread.join(30) for thread in threads]
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(sorted(pc.load(ops_common.name(ops_common.LOST_FILE), {})["deployments"]), ids)

    def test_another_team_does_not_see_it(self):
        self.status(instance())
        headers = self.team("payments")
        self.assertEqual(self.ok(self.client.get("/api/deployments", headers=headers)), [])
        self.assertIn(self.client.get(f"/api/deployments/{self.item['id']}", headers=headers).status_code, (403, 404))


class SharedReadTests(RuntimeOpsTestCase):
    """Lists read shared state once; every deployment must still get its own values."""

    def many(self, count=30):
        self.remote_plane()
        first = self.deployment()
        stored = pc.core().read_json(pc.core().DEPLOYMENTS_FILE, [])
        base = next(value for value in stored if value["id"] == first["id"])
        rows = [{**base, "id": f"dep-{index}", "application": f"App {index}", "state": "RUNNING",
                 "starterStates": {"orders": "STOPPED"} if index % 2 else {}} for index in range(count)]
        pc.core().write_json(pc.core().DEPLOYMENTS_FILE, rows)
        return rows

    def test_deployments_of_one_package_keep_their_own_starter_state(self):
        self.many(4)
        for value in self.ok(self.client.get("/api/runtime-ops/intake")):
            odd = int(value["deploymentId"][-1]) % 2
            states = {row["taskId"]: row["state"] for row in value["starters"]}
            self.assertEqual(states, {"orders": "STOPPED" if odd else "STARTED", "nightly": "STARTED", "api": "STARTED"})
            self.assertEqual({row["taskId"]: row["name"] for row in value["starters"]}["orders"], "Orders")

    def test_the_list_and_the_detail_of_intake_and_schedules_agree(self):
        self.many(3)
        for page in ("intake", "schedules"):
            for value in self.ok(self.client.get(f"/api/runtime-ops/{page}")):
                detail = self.ok(self.client.get(f"/api/runtime-ops/{page}/{value['deploymentId']}"))
                for row in (value, detail):
                    row.pop("time", None)
                    row.pop("agentLastSeenSeconds", None)
                self.assertEqual(value, detail)

    def test_the_failed_job_list_looks_only_into_stores_that_exist(self):
        rows = self.many()
        failed_jobs.save_jobs("dep-7", [{"id": "j", "deploymentId": "dep-7", "taskId": "orders", "status": "NEW", "kind": "message",
                                         "receivedAt": pc.stamp(), "fault": {"message": "\U0001F494 \U0001F339"}}])
        with patch.object(failed_jobs, "jobs", wraps=failed_jobs.jobs) as read:
            value = self.ok(self.client.get("/api/runtime-ops/failed-jobs", params={"q": "\U0001F494"}))
        self.assertEqual((value["total"], read.call_count, len(rows)), (1, 1, 30))

    def test_the_application_list_keeps_emojis_and_half_emojis(self):
        rows = self.many(2)
        rows[0]["application"], rows[1]["note"] = "Rose \U0001F339 \U0001F468\u200D\U0001F469\u200D\U0001F467 é", "x"
        pc.core().write_json(pc.core().DEPLOYMENTS_FILE, rows)
        [package] = self.ok(self.client.get("/api/applications"))
        self.assertEqual(sorted(value["application"] for value in package["deployments"]), sorted(value["application"] for value in rows))
        self.assertEqual(package["deploymentCount"], 2)


if __name__ == "__main__":
    unittest.main()