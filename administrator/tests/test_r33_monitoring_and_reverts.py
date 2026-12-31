"""Round 33: numbers of busy stores, complete revisions, capacity of a revert, a profile saved during a rollout."""
import random
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from administrator.app import activity_metrics, capacity, main
from administrator.app import prod_common as pc
from administrator.tests.test_r17_reliability import ReliabilityTestCase

URL = "/api/monitoring/applications"


class Base(ReliabilityTestCase):
    def timings(self, deployment_id, rows):
        """rows: (run, activity, seconds ago, duration, failed)"""
        path, now = main.metrics_path(), datetime.now(timezone.utc)
        activity_metrics.set_enabled(path, deployment_id, True, (now - timedelta(days=3)).isoformat(timespec="microseconds"))
        events = [{"kind": "activity", "time": (now - timedelta(seconds=ago)).isoformat(), "taskId": "main", "activityId": activity,
                   "activityName": activity, "activityType": "log", "operation": "log", "correlationId": run,
                   "level": "ERROR" if failed else "INFO", "durationMs": duration} for run, activity, ago, duration, failed in rows]
        activity_metrics.ingest(path, deployment_id, {"source": "s", "instance": "i", "start": 0, "end": 10, "events": events})

    def remote(self):
        self.plane()
        self.upload("orders")
        return self.deploy("orders")["id"]

    def local(self):
        self.upload("orders")
        return self.ok(self.client.post("/api/deployments", json={"packageId": "orders:1.0.0", "environment": "dev", "machine": "localhost",
                                                                  "instances": 1, "secrets": {}}))["id"]

    def newest(self, deployment_id):
        return self.ok(self.client.get(f"/api/revisions/deployment/{deployment_id}"))[0]

    def revert(self, deployment_id, revision):
        return self.client.post(f"/api/deployments/{deployment_id}/revert", json={"revision": revision})

    def configure(self, deployment_id, **values):
        return self.client.put(f"/api/deployments/{deployment_id}/configuration", json=values)


class Numbers(Base):
    def test_the_store_counts_as_the_loaded_rows(self):
        self.remote()
        draw, now = random.Random(3), datetime.now(timezone.utc)
        with activity_metrics.database(main.metrics_path()) as connection:
            connection.executemany(
                "INSERT INTO timings (deployment,time,instance,task,activity,name,type,operation,correlation,failed,duration) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [(f"d{draw.randrange(4)}", (now - timedelta(seconds=draw.randrange(5000))).isoformat(timespec="microseconds"), "i", "main", "a", "A",
                  "log", "log", draw.choice(["", f"c{draw.randrange(60)}"]), int(draw.random() < .1), draw.randrange(1, 900) / 3) for _ in range(700)])
        ids, since = ["d0", "d1", "d2", "d3", "none"], pc.window_since(3600)
        rows = capacity.job_rows(ids, since)
        each, overall = capacity.counted_totals(ids, since)
        self.assertEqual(overall, capacity.summarize(rows))
        for key in ids:
            with self.subTest(key):
                self.assertEqual(each[key], capacity.summarize([row for row in rows if row[0] == key]))
        self.assertEqual(capacity.counted_totals([], since), ({}, capacity.summarize([])))

    def test_an_existing_store_gets_the_new_index(self):
        path = main.metrics_path()
        with activity_metrics.database(path) as connection:
            connection.execute("DROP INDEX timings_jobs")
            connection.execute("CREATE INDEX timings_deployment_time ON timings (deployment, time)")
        activity_metrics._initialized.discard(path)
        with activity_metrics.database(path) as connection:
            names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        self.assertIn("timings_jobs", names)
        self.assertNotIn("timings_deployment_time", names)

    def test_totals_hold_the_activities_that_are_not_listed(self):
        deployment = self.remote()
        self.timings(deployment, [(f"r{n % 3}", f"a{n}", 300 - n, 10, False) for n in range(250)])
        view = self.ok(self.client.get(f"{URL}/{deployment}"))
        self.assertEqual((len(view["activities"]), view["activitiesTruncated"]), (200, True))
        self.assertEqual((view["totals"]["activities"], view["totals"]["activityTimeMs"]), (250, 2500))

    def test_a_long_run_counts_every_activity(self):
        deployment = self.remote()
        self.timings(deployment, [("LONG", "first", 1800, 1, True)] + [(f"q{n // 200}", "x", 1500 - n * .2, 1, False) for n in range(5200)]
                     + [("LONG", "last", 1, 1, False)])
        runs = self.ok(self.client.get(f"{URL}/{deployment}"))["runs"]
        self.assertEqual((runs[0]["correlationId"], runs[0]["activities"], runs[0]["failed"]), ("LONG", 2, True))
        self.assertAlmostEqual(runs[0]["elapsedMs"], 1_799_001, delta=5)
        self.assertEqual({run["activities"] for run in runs[1:]}, {200})  # also of the oldest listed run


class Reverts(Base):
    def test_a_revert_revision_is_complete(self):
        deployment = self.local()
        on = self.ok(self.configure(deployment, restartOnFailure=True, redeploy=False))["revision"]
        self.ok(self.configure(deployment, restartOnFailure=False, redeploy=False))
        self.ok(self.revert(deployment, on))
        reverted = self.newest(deployment)
        self.assertEqual((reverted["snapshot"]["restartOnFailure"], reverted["snapshot"]["packageId"]), (True, "orders:1.0.0"))
        self.ok(self.configure(deployment, restartOnFailure=False, redeploy=False))
        self.ok(self.revert(deployment, reverted["revision"]))
        self.assertIs(self.stored(deployment)["restartOnFailure"], True)

    def test_a_stopped_starter_stays_stopped(self):
        deployment = self.remote()
        self.upload("orders", version="1.1.0")
        self.ok(self.client.post(f"/api/deployments/{deployment}/starters/main/stop"))
        stopped = self.newest(deployment)["revision"]
        self.ok(self.client.post(f"/api/deployments/{deployment}/starters/main/start"))
        main.record_revision("deployment", deployment, "deployment.configuration", {"packageId": "orders:1.1.0", "environment": "dev", "instances": 1},
                             actor="t", team_id=main.TECHNOLOGY_TEAM_ID)
        upgrade = self.newest(deployment)["revision"]
        self.ok(self.revert(deployment, upgrade))
        self.ok(self.revert(deployment, stopped))
        latest = self.newest(deployment)["revision"]
        self.assertEqual(self.ok(self.client.get(f"/api/deployments/{deployment}/compare"))["changes"], {})
        self.ok(self.revert(deployment, upgrade))
        self.ok(self.revert(deployment, latest))
        self.assertEqual(self.stored(deployment)["starterStates"], {"main": "STOPPED"})

    def test_a_revert_needs_free_slots_on_a_remote_machine(self):
        self.remote()
        deployment = self.ok(self.client.get("/api/deployments"))[0]["id"]
        self.assertEqual(self.ok(self.client.get("/api/deployments"))[0]["id"], deployment)
        big = self.ok(self.configure(deployment, instances=2))["revision"]
        self.ok(self.configure(deployment, instances=1))
        with patch.object(main, "check_machine_capacity", side_effect=main.HTTPException(409, "Requested instances exceed available machine slots")) as check:
            self.assertEqual(self.revert(deployment, big).status_code, 409)
        self.assertEqual((check.call_args.args[2], check.call_args.kwargs), (2, {"reserved_by_deployment": 1}))
        self.assertEqual(self.stored(deployment)["desiredInstances"], 1)
        self.ok(self.revert(deployment, big))

    def test_no_rolling_revert_to_a_version_without_health_checks(self):
        with patch.object(main, "deployment_health", return_value={"status": "HEALTHY"}), patch.object(main, "instance_running", return_value=True):
            item = {"state": "RUNNING", "machine": "localhost", "desiredInstances": 1, "instances": [{}]}
            self.assertTrue(main.rolling_revert_applicable(item, 1))
            self.assertTrue(main.rolling_revert_applicable(item, 1, True))
            self.assertFalse(main.rolling_revert_applicable(item, 1, False))


class ProfileDuringAnUpdate(Base):
    def save(self, environment="dev"):
        self.ok(self.client.put(f"/api/packages/orders/1.0.0/environments/{environment}", json={"values": [{"key": "URL", "value": "new"}], "redeploy": False}))

    def test_the_redeploy_stays_pending(self):
        for during in (True, False):
            with self.subTest(during=during):
                deployment = self.local()
                original = main.terminate_instances

                def stop(item, *args, **kwargs):
                    if during and saved == [0]:
                        saved[0] = 1
                        self.save()
                    return original(item, *args, **kwargs)
                saved = [0]
                self.ok(self.client.post(f"/api/deployments/{deployment}/start"))
                with patch.object(main, "terminate_instances", stop):
                    answer = self.ok(self.client.post(f"/api/deployments/{deployment}/restart"))
                stored = self.stored(deployment)
                self.client.post(f"/api/deployments/{deployment}/stop")
                self.assertEqual((bool(answer.get("configurationPending")), bool(stored.get("configurationPending"))), (during, during))


if __name__ == "__main__":
    unittest.main()