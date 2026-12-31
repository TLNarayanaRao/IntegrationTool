"""Round 32: Application Monitoring (starter tasks and execution times of each application, per delivery team)."""
import unittest
from datetime import datetime, timedelta, timezone

from administrator.app import activity_metrics, main, runtime_ops
from administrator.app import ops_common as oc
from administrator.tests.test_r17_reliability import ReliabilityTestCase

URL = "/api/monitoring/applications"


class MonitoringTests(ReliabilityTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(oc.clear_status)
        self.plane()

    def member(self, *roles):
        body = self.ok(self.client.post("/api/teams/delivery-a/tokens", json={"name": roles[0], "roles": list(roles)}))
        return {"X-Control-Plane-Key": body["token"]}

    def timings(self, deployment_id, rows):
        """(correlation, activity, duration, failed, seconds ago)"""
        path = main.metrics_path()
        activity_metrics.set_enabled(path, deployment_id, True, (datetime.now(timezone.utc) - timedelta(days=3)).isoformat(timespec="microseconds"))
        events = [{"kind": "activity", "time": (datetime.now(timezone.utc) - timedelta(seconds=ago)).isoformat(), "taskId": "main",
                   "activityId": activity, "activityName": activity.title(), "activityType": "log", "operation": "log", "correlationId": run,
                   "level": "ERROR" if failed else "INFO", "durationMs": duration} for run, activity, duration, failed, ago in rows]
        activity_metrics.ingest(path, deployment_id, {"source": "s", "instance": "i", "start": 0, "end": 10, "events": events})

    def test_execution_times_have_the_numbers_of_the_studio(self):
        self.upload("orders")
        item = self.deploy("orders")
        self.timings(item["id"], [("run-1", "map", value, False, 100 - value) for value in range(1, 21)]
                     + [("run-2", "send", 50, True, 5), ("old", "map", 900, False, 2 * 86400)])
        view = self.ok(self.client.get(f"{URL}/{item['id']}?window=24h"))
        by_id = {row["activityId"]: row for row in view["activities"]}
        self.assertEqual({key: by_id["map"][key] for key in ("count", "failed", "minMs", "averageMs", "p95Ms", "maxMs", "totalMs", "taskName")},
                         {"count": 20, "failed": 0, "minMs": 1, "averageMs": 10.5, "p95Ms": 19, "maxMs": 20, "totalMs": 210, "taskName": "Main"})
        self.assertEqual([row["activityId"] for row in view["activities"]], ["map", "send"])  # the slowest first
        self.assertEqual((view["totals"]["jobs"], view["totals"]["failed"], view["totals"]["activities"]), (2, 1, 21))
        self.assertEqual([(run["correlationId"], run["failed"], run["activities"]) for run in view["runs"]],
                         [("run-2", True, 1), ("run-1", False, 20)])
        self.assertAlmostEqual(view["runs"][1]["elapsedMs"], 19_001, delta=60)
        self.assertEqual((view["starters"][0]["jobs"]["jobs"], view["starters"][0]["jobs"]["failed"]), (2, 1))
        week = self.ok(self.client.get(f"{URL}/{item['id']}?window=7d"))
        self.assertEqual(week["totals"]["jobs"], 3)
        run = self.ok(self.client.get(f"{URL}/{item['id']}/run?correlationId=run-1"))
        self.assertEqual([len(run["activities"]), run["activities"][0]["durationMs"], run["activities"][0]["taskName"]], [20, 1, "Main"])
        self.assertEqual(self.client.get(f"{URL}/{item['id']}/run?correlationId=none").status_code, 404)
        self.assertEqual(self.client.get(f"{URL}/{item['id']}?window=5m").status_code, 422)
        row = self.ok(self.client.get(URL))["applications"][0]
        self.assertEqual((row["application"], row["starters"], row["startersStopped"], row["jobs"]["jobs"], row["metricsEnabled"]),
                         (item["application"], 1, 0, 2, True))

    def test_no_timings_is_an_empty_view_not_an_error(self):
        self.upload("orders")
        item = self.deploy("orders")
        view = self.ok(self.client.get(f"{URL}/{item['id']}"))
        self.assertEqual((view["metricsEnabled"], view["metricsSupported"], view["activities"], view["runs"], view["totals"]["jobs"]),
                         (False, True, [], [], 0))

    def test_a_team_sees_and_controls_only_its_own_applications(self):
        manager = self.team()
        self.upload("orders")
        foreign = self.deploy("orders")
        self.upload("billing", headers=manager)
        own = self.deploy("billing", namespace="team-a", headers=manager)
        self.assertEqual([row["id"] for row in self.ok(self.client.get(URL, headers=manager))["applications"]], [own["id"]])
        for path in (f"{URL}/{foreign['id']}", f"{URL}/{foreign['id']}/run?correlationId=x"):
            self.assertEqual(self.client.get(path, headers=manager).status_code, 404)
        self.assertEqual(self.client.post(f"/api/deployments/{foreign['id']}/starters/main/stop", headers=manager).status_code, 404)
        self.assertEqual(self.client.get(URL, headers={"X-Control-Plane-Key": "wrong"}).status_code, 401)

        view = self.ok(self.client.get(f"{URL}/{own['id']}", headers=manager))
        self.assertTrue(view["canManage"])
        self.ok(self.client.post(f"/api/deployments/{own['id']}/starters/main/stop", headers=manager))
        view = self.ok(self.client.get(f"{URL}/{own['id']}", headers=manager))
        self.assertEqual([(row["taskId"], row["name"], row["state"]) for row in view["starters"]], [("main", "Main", "STOPPED")])
        self.ok(self.client.post(f"/api/deployments/{own['id']}/starters/main/start", headers=manager))
        self.assertEqual(self.ok(self.client.get(f"{URL}/{own['id']}", headers=manager))["starters"][0]["state"], "STARTED")

        viewer = self.member("Application Viewer")
        self.assertFalse(self.ok(self.client.get(f"{URL}/{own['id']}", headers=viewer))["canManage"])
        self.assertEqual(self.client.post(f"/api/deployments/{own['id']}/starters/main/stop", headers=viewer).status_code, 403)

    def test_the_level_of_the_area_applications_decides(self):
        manager = self.team()
        self.upload("billing", headers=manager)
        own = self.deploy("billing", namespace="team-a", headers=manager)
        for level, status, manage in (("view", 200, False), ("none", 403, None)):
            teams = main.read_json(main.TEAMS_FILE, [])
            next(team for team in teams if team["id"] == "delivery-a")["sections"] = {"applications": level}
            main.write_json(main.TEAMS_FILE, teams)
            answer = self.client.get(f"{URL}/{own['id']}", headers=manager)
            self.assertEqual(answer.status_code, status, answer.text)
            if manage is not None:
                self.assertIs(answer.json()["canManage"], manage)
            self.assertEqual(self.client.post(f"/api/deployments/{own['id']}/starters/main/stop", headers=manager).status_code, 403)

    def test_live_state_of_the_engine(self):
        self.upload("orders")
        item = self.deploy("orders")
        status = runtime_ops.clean_status({"instanceId": "i", "starters": {"main": {"type": "timer", "inFlight": 2, "completed": 7, "failed": 1,
                                                                                    "nextRunAt": "2027-01-01T00:00:00+00:00"}}})
        self.assertEqual(status["starters"]["main"]["inFlight"], 2)
        second = {"instanceId": "i2", "starters": {"main": {"type": "timer", "inFlight": 1, "completed": 3, "lastJobAt": "2026-12-31T10:00:00+00:00"}}}
        self.ok(self.client.post(f"/api/data-planes/remote/agent/ops/deployments/{item['id']}/status", headers=self.agent, json={
            "instances": [{"instanceId": "i", "starters": status["starters"]}, second]}))
        live = self.ok(self.client.get(f"{URL}/{item['id']}"))["starters"][0]["live"]
        self.assertEqual((live["inFlight"], live["completed"], live["failed"], live["lastJobAt"], live["nextRunAt"]),
                         (3, 10, 1, "2026-12-31T10:00:00+00:00", "2027-01-01T00:00:00+00:00"))
        self.ok(self.client.post(f"/api/deployments/{item['id']}/stop"))
        view = self.ok(self.client.get(f"{URL}/{item['id']}"))
        self.assertEqual((view["starters"][0]["live"], [row["state"] for row in view["workers"]]), (None, ["STOPPING"]))


if __name__ == "__main__":
    unittest.main()
