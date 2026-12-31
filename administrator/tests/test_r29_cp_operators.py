"""Round 29: two operators at once, freezes limited to a machine or application, restarts of the server, honest answers.

Every test was seen failing before the fix it belongs to."""
import threading
from datetime import timedelta
from unittest.mock import patch

from administrator.app import change_requests, main, prod_common as pc, promotions, runtime_commands
from administrator.tests.test_cp_feature_runtime_ops import RuntimeOpsTestCase
from administrator.tests.test_final_cp_runtime_ops import stored
from administrator.tests.test_r28_cp_permissions import PermissionCase


class FreezeTests(PermissionCase):
    def bulk(self, ids, action="restart"):
        return self.client.post("/api/deployments/bulk", headers=self.manager, json={"action": action, "deploymentIds": ids})

    def calendar(self, **scope):
        now = pc.utcnow()
        self.ok(self.client.post("/api/change-control/freeze-calendar", json={
            "name": "Year end", "kind": "dates", "startsAt": (now - timedelta(days=1)).isoformat(),
            "endsAt": (now + timedelta(days=1)).isoformat(), **scope}))

    def test_a_freeze_of_one_application_also_stops_a_bulk_action(self):
        now, ident = pc.utcnow(), self.item["id"]
        self.ok(self.client.post("/api/production/maintenance-windows", json={
            "name": "Freeze", "startsAt": (now - timedelta(minutes=1)).isoformat(), "endsAt": (now + timedelta(hours=1)).isoformat(),
            "freezeChanges": True, "deploymentIds": [ident]}))
        self.assertEqual(self.client.post(f"/api/deployments/{ident}/restart", headers=self.manager).status_code, 423)
        for action in ("start", "restart", "undeploy"):
            self.assertEqual(self.bulk([ident], action).status_code, 423, action)

    def test_a_repeated_id_does_not_hide_a_frozen_application(self):
        self.calendar(dataPlaneIds=["remote"])
        self.assertEqual(self.bulk(["x"] * 500 + [self.item["id"]]).status_code, 423)

    def test_a_new_application_cannot_go_to_a_frozen_machine_under_any_field_name(self):
        self.calendar(dataPlaneIds=["remote"])
        body = {"packageId": "secretapp:1.0.0", "environment": "dev", "namespace": "team-a", "teamId": "delivery-a"}
        for field in ("dataPlaneId", "machine"):
            response = self.client.post("/api/deployments", headers=self.manager, json={**body, field: "remote"})
            self.assertEqual(response.status_code, 423, field)

    def test_an_application_cannot_be_moved_onto_a_frozen_machine(self):
        self.ok(self.client.post("/api/data-planes", json={"id": "second", "name": "second", "type": "agent", "namespaces": ["team-a"],
                                                           "provisionRuntime": True}))
        self.calendar(dataPlaneIds=["second"])
        response = self.client.post(f"/api/deployments/{self.item['id']}/move", json={"dataPlaneId": "second", "namespace": "team-a"})
        self.assertEqual(response.status_code, 423)


class TwoOperatorsTests(PermissionCase):
    def test_two_equal_promotions_at_once_give_one(self):
        codes, original, barrier = [], promotions.run_checks, threading.Barrier(2)

        def together(value):
            output = original(value)
            try:
                barrier.wait(5)
            except threading.BrokenBarrierError:
                pass
            return output

        def ask():
            codes.append(self.client.post("/api/production/promotions", headers=self.manager,
                                          json={"packageId": "secretapp:1.0.0", "toStage": "dev"}).status_code)
        with patch.object(promotions, "run_checks", together):
            threads = [threading.Thread(target=ask) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual((sorted(codes), len(promotions.promotions())), ([200, 409], 1))

    def test_changes_that_waited_for_the_server_run_in_their_planned_order(self):
        ran, now, names = [], pc.utcnow(), {}
        for title, hours in (("second", 2), ("first", 1)):
            value = self.ok(self.client.post("/api/change-control/requests", headers=self.manager, json={
                "title": title, "actions": [{"action": "restart", "deploymentId": self.item["id"]}],
                "scheduledFor": (now + timedelta(hours=hours)).isoformat()}))
            names[value["id"]] = title
        with patch.object(pc, "utcnow", lambda: now + timedelta(hours=3)), \
                patch.object(change_requests, "execute", lambda ident, *_, **__: ran.append(names[ident])):
            change_requests.tick()
        self.assertEqual(ran, ["first", "second"])


class HonestAnswerTests(PermissionCase):
    def test_a_worker_shows_its_real_state_and_cannot_be_suspended(self):
        ident, values = self.item["id"], main.read_json(main.DEPLOYMENTS_FILE, [])
        next(value for value in values if value["id"] == ident)["instances"] = [{"id": "w1", "state": "RUNNING"}]
        main.write_json(main.DEPLOYMENTS_FILE, values)
        for action in ("suspend", "resume"):
            response = self.client.post(f"/api/deployments/{ident}/instances/w1/{action}")
            self.assertEqual(response.status_code, 409)
            self.assertIn("Pause the application's intake", response.json()["detail"])
        next(value for value in values if value["id"] == ident)["instances"][0]["state"] = "FAILED"
        main.write_json(main.DEPLOYMENTS_FILE, values)
        rows = self.ok(self.client.get("/api/operator/process-instances"))
        self.assertEqual([row["status"] for row in rows if row["id"] == "w1"], ["FAILED"])

    def test_the_id_of_a_deleted_team_is_refused_with_the_reason(self):
        self.ok(self.client.delete("/api/teams/delivery-b"))
        response = self.client.post("/api/teams", json={"id": "delivery-b", "name": "Delivery B", "namespaceScopes": [
            {"dataPlaneId": "remote", "namespace": "team-b"}]})
        self.assertEqual(response.status_code, 409)
        self.assertIn("deleted team", response.json()["detail"])

    def test_an_expiry_past_the_last_year_is_refused(self):
        response = self.client.post("/api/teams/delivery-a/tokens", json={"name": "k", "expiresAt": "9999-12-31T23:59:59-14:00"})
        self.assertEqual(response.status_code, 400)

    def test_a_damaged_file_is_copied_once(self):
        main.TEAMS_FILE.write_text("{broken", encoding="utf-8")
        for _ in range(4):
            self.client.get("/api/packages")
        self.assertEqual(len(list(main.DATA_DIR.glob("teams.json.corrupt-*"))), 1)

    def test_half_an_emoji_in_a_refused_request_is_answered(self):
        response = self.client.post("/api/runtime-ops/failed-jobs/replay", content=(
            '{"deploymentId": "%s", "jobIds": ["\\ud83d"], "reason": "again"}' % self.item["id"]).encode(),
            headers={"Content-Type": "application/json"})
        self.assertEqual(response.status_code, 404, response.text)
        self.assertIn("Failed jobs not found", response.json()["detail"])


class CompareEnvironmentsTests(PermissionCase):
    def test_the_secret_store_is_read_once_for_all_applications(self):
        for _ in range(6):
            self.deploy("secretapp", namespace="team-a", headers=self.manager)
        original, reads = main.read_json, []

        def counting(path, *args):
            reads.append(path)
            return original(path, *args)
        with patch.object(main, "read_json", counting):
            result = self.ok(self.client.get("/api/change-control/compare/environments", params={"packageId": "secretapp:1.0.0", "teamId": "delivery-a"}))
        self.assertIn(self.item["id"], str(result))
        self.assertLessEqual(reads.count(main.SECRETS_FILE), 2)


class MovedCommandTests(RuntimeOpsTestCase):
    def test_a_command_does_not_run_on_the_machine_the_application_left(self):
        self.remote_plane()
        item = self.deployment()
        command = runtime_commands.enqueue(pc.deployment(item["id"]), {"taskId": "orders", "mode": "task", "inputEncoding": "json"}, {},
                                           identity=main.technology_identity(), reason="test", origin={"kind": "run-now", "id": "orders"})
        values = main.read_json(main.DEPLOYMENTS_FILE, [])
        next(value for value in values if value["id"] == item["id"]).update(dataPlaneId="other", machine="other")
        main.write_json(main.DEPLOYMENTS_FILE, values)
        self.assertEqual(runtime_commands.deliver("remote"), [])
        self.assertEqual(stored(command["id"])["status"], "CANCELLED")
        self.assertIn("moved to another machine", stored(command["id"])["result"]["message"])
