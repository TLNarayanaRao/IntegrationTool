"""Round 32: revert to a start revision, configurationPending after a restart, automatic recovery that never gave up."""
import unittest

from administrator.app import main
from administrator.tests import test_r18_operations_desk as desk
from administrator.tests.test_r17_reliability import ReliabilityTestCase


class Recovery(desk.DeskTestCase):
    policy = desk.RecoveryTests.policy
    results = desk.RecoveryTests.results

    def setUp(self):
        desk.DeskTestCase.setUp(self)
        self.restarts, self.health = [], "UNHEALTHY"
        real = main.lifecycle

        def lifecycle(deployment_id, action, request, *args, **kwargs):
            if action == "restart":
                self.restarts.append(deployment_id)
                return {"id": deployment_id}
            return real(deployment_id, action, request, *args, **kwargs)
        for target, name, value in ((main, "lifecycle", lifecycle), (desk.auto_recovery.pc, "utcnow", lambda: self.clock),
                                    (main, "deployment_health", lambda item: {"status": self.health, "message": "worker exited"})):
            patcher = desk.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def unhealthy(self, hours, **policy):
        self.policy(self.app(), unhealthySeconds=120, **policy)
        seen = []
        for _ in range(int(hours * 240)):
            seen += self.results()
            self.later(15)
        return seen

    def test_waits_longer_than_the_window_do_not_restart_for_ever(self):
        for policy in ({"maxAttempts": 5, "windowMinutes": 5, "backoffSeconds": 60}, {"maxAttempts": 3, "windowMinutes": 5, "backoffSeconds": 900}):
            with self.subTest(policy):
                seen = self.unhealthy(3, **policy)
                self.assertEqual(seen[:policy["maxAttempts"] + 1], ["RESTARTED"] * policy["maxAttempts"] + ["GAVE_UP"])
                self.setUp()

    def test_after_giving_up_it_tries_again_when_the_window_has_passed(self):
        self.assertEqual(self.unhealthy(1.7, maxAttempts=2, windowMinutes=60, backoffSeconds=30), (["RESTARTED"] * 2 + ["GAVE_UP"]) * 2)

    def test_a_healthy_period_starts_a_new_count(self):
        self.policy(self.app(), maxAttempts=1, windowMinutes=5)
        self.results(); self.later(61)
        self.assertEqual(self.results(), ["RESTARTED"])
        self.health = "HEALTHY"
        self.assertEqual(self.results(), ["RECOVERED"])
        self.later(301)
        self.health = "UNHEALTHY"
        self.results(); self.later(61)
        self.assertEqual(self.results(), ["RESTARTED"])


class Revert(ReliabilityTestCase):
    def local(self):
        item = self.ok(self.client.post("/api/deployments", json={"packageId": "orders:1.0.0", "environment": "dev", "machine": "localhost",
                                                                  "instances": 1, "secrets": {}}))
        self.ok(self.client.post(f"/api/deployments/{item['id']}/start"))
        return item["id"]

    def test_a_start_revision_brings_back_its_version_and_starters(self):
        self.plane(); self.upload("orders"); self.upload("orders", version="1.1.0")
        deployment_id = self.deploy("orders")["id"]
        self.ok(self.client.post(f"/api/deployments/{deployment_id}/starters/main/stop"))
        history = self.ok(self.client.get(f"/api/revisions/deployment/{deployment_id}"))
        started = next(value["revision"] for value in history if value["action"] == "deployment.start")
        stopped = next(value["revision"] for value in history if value["action"] == "starter.stop")
        self.ok(self.client.post(f"/api/deployments/{deployment_id}/starters/main/start"))
        main.record_revision("deployment", deployment_id, "deployment.configuration", {"packageId": "orders:1.1.0", "environment": "dev", "instances": 1},
                             actor="test", team_id=main.TECHNOLOGY_TEAM_ID)
        newest = self.ok(self.client.get(f"/api/revisions/deployment/{deployment_id}"))[0]["revision"]
        for revision, package, starter in ((newest, "orders:1.1.0", "STARTED"), (started, "orders:1.0.0", "STARTED"),
                                           (newest, "orders:1.1.0", "STARTED"), (stopped, "orders:1.0.0", "STOPPED")):
            with self.subTest(revision):
                self.ok(self.client.post(f"/api/deployments/{deployment_id}/revert", json={"revision": revision}))
                stored = self.stored(deployment_id)
                self.assertEqual((stored["packageId"], stored["starterStates"]["main"]), (package, starter))

    def test_workers_that_started_again_have_no_pending_configuration(self):
        self.upload("orders")
        deployment_id = self.local()
        path = f"/api/deployments/{deployment_id}"
        first = self.ok(self.client.put(f"{path}/configuration", json={"instances": 1, "redeploy": True}))["revision"]
        for name, call in (("starter", lambda: self.client.post(f"{path}/starters/main/start")),
                           ("revert", lambda: self.client.post(f"{path}/revert", json={"revision": first}))):
            with self.subTest(name):
                self.ok(self.client.put(f"{path}/configuration", json={"instances": 2, "redeploy": False}))
                self.assertTrue(self.stored(deployment_id)["configurationPending"])
                self.ok(call())
                self.assertNotIn("configurationPending", self.stored(deployment_id))
                self.ok(self.client.put(f"{path}/configuration", json={"instances": 1, "redeploy": True}))
        self.ok(self.client.post(f"{path}/stop"))


if __name__ == "__main__":
    unittest.main()
