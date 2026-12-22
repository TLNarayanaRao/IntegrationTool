"""R18 Control Plane features: search, automatic recovery, unusual behaviour, shift
logbook and handover, application ownership, and audit forwarding to a SIEM.

State lives in a temporary directory; network calls go only to stub servers on 127.0.0.1.
"""
import json
import socket
import threading
import unittest
from datetime import timedelta
from unittest.mock import patch

from administrator.app import (activity_metrics, audit_forwarding, auto_recovery, main, notifications, operations_desk,
                               production, prod_common as pc, traffic_watch)
from administrator.tests import test_production_runtime as base

URL = "/api/operations"


class DeskTestCase(unittest.TestCase):
    setUp_base = base.ProductionTestCase.setUp
    tearDown_base = base.ProductionTestCase.tearDown
    for name in ("ok", "stored", "upload", "deploy", "report", "window"):
        locals()[name] = getattr(base.ProductionTestCase, name)
    del name

    def setUp(self):
        self.setUp_base()
        self.sent = []
        patcher = patch.object(notifications, "notify", side_effect=lambda kind, title, **extra: self.sent.append((kind, title, extra)) or [])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.clock = pc.utcnow()

    def tearDown(self):
        self.tearDown_base()

    def app(self):
        self.remote_plane()
        self.upload()
        return self.deploy()

    def later(self, seconds):
        self.clock += timedelta(seconds=seconds)

    def remote_plane(self):
        body = self.ok(self.client.post("/api/data-planes", json={"id": "remote", "name": "remote", "type": "agent",
                                                                  "namespaces": ["orders", "team-a"], "provisionRuntime": True}))
        self.agent = {"X-Control-Plane-Key": body["agentKey"]}
        self.ok(self.client.post("/api/data-planes/remote/heartbeat", headers=self.agent, json={}))

    def team(self):
        body = self.ok(self.client.post("/api/teams", json={"id": "delivery-a", "name": "Delivery A", "initialAccessKey": {"name": "First key"},
                                                            "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "team-a"}]}))
        return {"X-Control-Plane-Key": body["initialAccessKey"]["token"]}

    def viewer(self):
        body = self.ok(self.client.post("/api/teams/delivery-a/tokens", json={"name": "Viewer", "roles": ["Application Viewer"]}))
        return {"X-Control-Plane-Key": body["token"]}

class RecoveryTests(DeskTestCase):
    def setUp(self):
        super().setUp()
        self.restarts, self.health = [], "UNHEALTHY"
        real = main.lifecycle

        def lifecycle(deployment_id, action, request, *args, **kwargs):
            if action == "restart":
                self.restarts.append(deployment_id)
                return {"id": deployment_id}
            return real(deployment_id, action, request, *args, **kwargs)
        for target, name, value in ((main, "lifecycle", lifecycle),
                                    (main, "deployment_health", lambda item: {"status": self.health, "message": "worker exited"}),
                                    (auto_recovery.pc, "utcnow", lambda: self.clock)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def policy(self, item, **extra):
        body = {"name": "Keep orders up", "deploymentId": item["id"], "unhealthySeconds": 60, "maxAttempts": 2, "windowMinutes": 60,
                "backoffSeconds": 30, **extra}
        return self.ok(self.client.post(f"{URL}/recovery/policies", json=body))

    def results(self):
        return [value["result"] for value in auto_recovery.evaluate()]

    def test_restarts_after_the_wait_backs_off_and_gives_up_once(self):
        item = self.app()
        self.policy(item)
        self.assertEqual(self.results(), [])  # only just seen
        self.later(59)
        self.assertEqual(self.results(), [])
        self.later(2)
        self.assertEqual(self.results(), ["RESTARTED"])
        self.later(20)
        self.assertEqual(self.results(), [])  # back-off
        self.later(61)
        self.assertEqual(self.results(), ["RESTARTED"])
        self.later(61)
        self.assertEqual(self.results(), ["GAVE_UP"])
        self.later(600)
        self.assertEqual(self.results(), [])
        self.assertEqual(self.restarts, [item["id"]] * 2)
        self.assertEqual([kind for kind, *_ in self.sent], ["recovery", "recovery", "alert"])
        view = self.ok(self.client.get(f"{URL}/recovery"))
        self.assertTrue(view["recovering"][0]["gaveUp"])
        actions = [value["action"] for value in main.read_json(main.AUDIT_FILE, [])]
        self.assertIn("recovery.gave_up", actions)
        self.assertEqual(actions.count("recovery.restarted"), 2)

    def test_recovered_application_is_reported_and_attempts_still_count(self):
        item = self.app()
        self.policy(item)
        self.results(); self.later(61)
        self.assertEqual(self.results(), ["RESTARTED"])
        self.health = "HEALTHY"
        self.assertEqual(self.results(), ["RECOVERED"])
        self.assertEqual(self.results(), [])
        self.health = "UNHEALTHY"
        self.results(); self.later(61)
        self.assertEqual(self.results(), ["RESTARTED"])
        self.health = "HEALTHY"; self.results(); self.health = "UNHEALTHY"
        self.results(); self.later(61)
        self.assertEqual(self.results(), ["GAVE_UP"])  # a crash loop does not restart for ever

    def test_stopped_applications_freezes_and_other_statuses_are_left_alone(self):
        item = self.app()
        self.policy(item)
        self.health = "DEGRADED"
        self.results(); self.later(120)
        self.assertEqual(self.results(), [])
        self.health = "UNHEALTHY"
        self.results(); self.later(61)
        window = self.window(freezeChanges=True)
        self.assertEqual(self.results(), [])
        self.assertIn("Release freeze", self.ok(self.client.get(f"{URL}/recovery"))["recovering"][0]["waiting"])
        self.ok(self.client.post(f"/api/production/maintenance-windows/{window['id']}/cancel"))
        values = main.read_json(main.DEPLOYMENTS_FILE, [])
        values[0]["state"] = "STOPPED"
        main.write_json(main.DEPLOYMENTS_FILE, values)
        self.assertEqual(self.results(), [])
        self.assertEqual(self.restarts, [])
        self.assertEqual(pc.load(auto_recovery.STATE_FILE, {}), {})

    def test_operator_stop_during_the_check_wins(self):
        item = self.app()
        self.policy(item)
        self.results(); self.later(61)
        with patch.object(auto_recovery.pc, "deployment", return_value={**self.stored(item["id"]), "state": "STOPPED"}):
            self.assertEqual(self.results(), [])
        self.assertEqual(self.restarts, [])

    def test_own_policy_overrides_the_environment_and_scope_rules(self):
        item = self.app()
        self.ok(self.client.post(f"{URL}/recovery/policies", json={"name": "All dev", "environment": "dev", "unhealthySeconds": 30}))
        own = self.policy(item, enabled=False)
        self.results(); self.later(100)
        self.assertEqual(self.results(), [])  # opted out
        self.ok(self.client.delete(f"{URL}/recovery/policies/{own['id']}"))
        self.results(); self.later(31)
        self.assertEqual(self.results(), ["RESTARTED"])
        for body in ({"name": "x"}, {"name": "x", "environment": "dev", "deploymentId": item["id"]}):
            self.assertEqual(self.client.post(f"{URL}/recovery/policies", json=body).status_code, 422)
        self.assertEqual(self.client.post(f"{URL}/recovery/policies", json={"name": "again", "environment": "dev"}).status_code, 409)

    def test_failed_restart_is_reported(self):
        item = self.app()
        self.policy(item)
        self.results(); self.later(61)
        with patch.object(main, "lifecycle", side_effect=main.HTTPException(409, "machine offline")):
            self.assertEqual(self.results(), ["FAILED"])
        self.assertIn("machine offline", auto_recovery.events()[-1]["detail"])

    def test_delivery_teams_only_see_and_manage_their_own(self):
        item = self.app()
        policy = self.policy(item)
        manager = self.team()
        self.assertEqual(self.ok(self.client.get(f"{URL}/recovery", headers=manager))["policies"], [])
        self.assertEqual(self.client.delete(f"{URL}/recovery/policies/{policy['id']}", headers=manager).status_code, 404)
        self.assertIn(self.client.post(f"{URL}/recovery/policies", headers=manager,
                                       json={"name": "x", "deploymentId": item["id"]}).status_code, (403, 404))
        self.assertEqual(self.client.post(f"{URL}/recovery/policies", headers=manager, json={"name": "x", "environment": "dev"}).status_code, 403)


class RecoveryLifecycleTests(DeskTestCase):
    def test_a_real_restart_goes_through_the_normal_lifecycle(self):
        item = self.app()
        self.report(item["id"], "UNHEALTHY")
        generation = self.stored(item["id"])["runtimeGeneration"]
        self.ok(self.client.post(f"{URL}/recovery/policies", json={"name": "Restart", "deploymentId": item["id"], "unhealthySeconds": 30}))
        auto_recovery.evaluate()
        with patch.object(auto_recovery.pc, "utcnow", lambda: self.clock + timedelta(seconds=40)):
            events = auto_recovery.evaluate()
        self.assertEqual([value["result"] for value in events], ["RESTARTED"], events)
        self.assertNotEqual(self.stored(item["id"])["runtimeGeneration"], generation)


class UnusualTests(DeskTestCase):
    def history(self, runs, failed=0, duration=20.0):
        return [{"day": day + 1, "runs": count, "failed": failed, "averageMs": duration if count else None} for day, count in enumerate(runs)]

    def kinds(self, runs, history, failed=0, duration=20.0):
        return [value["kind"] for value in traffic_watch.judge({"day": 0, "runs": runs, "failed": failed, "averageMs": duration}, history)[1]]

    def test_judgement(self):
        usual = self.history([100, 110, 95, 105, 100])
        self.assertEqual(self.kinds(98, usual), [])
        self.assertEqual(self.kinds(0, usual), ["SILENT"])
        self.assertEqual(self.kinds(20, usual), ["DROP"])
        self.assertEqual(self.kinds(400, usual), ["SPIKE"])
        self.assertEqual(self.kinds(100, usual, failed=30), ["ERRORS"])
        self.assertEqual(self.kinds(100, usual, duration=200.0), ["SLOW"])
        self.assertEqual(self.kinds(0, self.history([100, 0, 95, 105])), [])  # quiet days are part of the pattern
        self.assertEqual(self.kinds(400, self.history([100, 390, 95, 420, 105])), [])
        self.assertEqual(self.kinds(0, self.history([2, 3, 1, 2])), [])  # hardly used
        self.assertEqual(traffic_watch.judge({"day": 0, "runs": 0, "failed": 0, "averageMs": None}, self.history([100, 100])), (None, []))

    def seed(self, item, days):
        path = main.metrics_path()
        activity_metrics.set_enabled(path, item["id"], True, pc.stamp())
        with activity_metrics.database(path) as connection:
            connection.executemany(
                "INSERT INTO timings (deployment,time,instance,task,activity,name,type,operation,correlation,failed,duration) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [(item["id"], pc.metric_time(self.clock - timedelta(days=day, minutes=5, seconds=n)), "i", "main", "a", "A", "rest", "", "", 0, 10.0)
                 for day in days for n in range(20)])

    def test_silence_is_found_notified_once_and_can_be_marked_expected(self):
        item = self.app()
        self.seed(item, range(1, 16))
        self.assertEqual(traffic_watch.evaluate(), 1)
        traffic_watch.evaluate()
        self.assertEqual([(kind, extra["fields"]["Finding"]) for kind, _, extra in self.sent if kind == "anomaly"], [("anomaly", "SILENT")])
        row = self.ok(self.client.get(f"{URL}/unusual"))["applications"][0]
        self.assertEqual((row["status"], row["normal"]["runs"]), ("UNUSUAL", 20))
        self.ok(self.client.post(f"{URL}/unusual/{item['id']}/expected", json={"hours": 4, "reason": "Holiday"}))
        self.assertEqual(self.ok(self.client.get(f"{URL}/unusual"))["applications"][0]["status"], "MUTED")
        self.assertEqual(self.ok(self.client.get(f"{URL}/overview"))["unusual"], 0)
        traffic_watch.evaluate()
        self.assertTrue(self.ok(self.client.get(f"{URL}/unusual"))["applications"][0]["muted"])
        self.ok(self.client.delete(f"{URL}/unusual/{item['id']}/expected"))
        self.assertEqual(self.ok(self.client.get(f"{URL}/unusual"))["applications"][0]["status"], "UNUSUAL")

    def test_learning_and_not_collecting(self):
        item = self.app()
        traffic_watch.evaluate()
        self.assertEqual(len(self.ok(self.client.get(f"{URL}/unusual"))["notCollecting"]), 1)
        self.seed(item, [1])
        traffic_watch.evaluate()
        view = self.ok(self.client.get(f"{URL}/unusual"))
        self.assertEqual((view["applications"][0]["status"], view["notCollecting"]), ("LEARNING", []))
        self.assertEqual(self.ok(self.client.get(f"{URL}/unusual", headers=self.team()))["applications"], [])


class LogbookAndOwnerTests(DeskTestCase):
    def test_logbook_handover_and_team_isolation(self):
        item = self.app()
        note = self.ok(self.client.post(f"{URL}/logbook", json={"text": "Queue is slow", "deploymentId": item["id"], "followUp": True}))
        self.report(item["id"], "UNHEALTHY")
        self.ok(self.client.put(f"{URL}/owners", json={"application": "Orders", "teamId": item.get("teamId", main.TECHNOLOGY_TEAM_ID),
                                                       "owner": "Asha", "contact": "#orders", "tier": "1"}))
        view = self.ok(self.client.get(f"{URL}/handover?hours=12"))
        self.assertEqual([value["id"] for value in view["followUps"]], [note["id"]])
        self.assertEqual((view["attention"][0]["status"], view["attention"][0]["owner"]), ("UNHEALTHY", "Asha"))
        self.assertGreater(view["changeCount"], 0)
        manager, viewer = self.team(), self.viewer()
        self.assertEqual(self.ok(self.client.get(f"{URL}/logbook", headers=manager)), [])
        other = self.ok(self.client.get(f"{URL}/handover", headers=manager))
        self.assertEqual((other["attention"], other["followUps"], other["firing"], other["changeCount"]), ([], [], [], 0))
        self.assertEqual(self.client.post(f"{URL}/logbook/{note['id']}/done", headers=manager).status_code, 404)
        self.assertEqual(self.client.post(f"{URL}/logbook", json={"text": "x"}, headers=viewer).status_code, 403)
        self.ok(self.client.post(f"{URL}/logbook/{note['id']}/done"))
        self.assertEqual(self.client.post(f"{URL}/logbook/{note['id']}/done").status_code, 409)
        self.assertEqual(self.ok(self.client.get(f"{URL}/logbook?open=true")), [])
        self.assertEqual(len(self.ok(self.client.get(f"{URL}/logbook?q=queue"))), 1)

    def test_owners_validation_and_isolation(self):
        item = self.app()
        body = {"application": "Orders", "teamId": item.get("teamId", main.TECHNOLOGY_TEAM_ID), "owner": "Asha", "documentationUrl": "javascript:alert(1)"}
        self.assertEqual(self.client.put(f"{URL}/owners", json=body).status_code, 422)
        self.assertEqual(self.client.put(f"{URL}/owners", json={**body, "documentationUrl": "", "application": "nope"}).status_code, 404)
        self.assertEqual(self.ok(self.client.get(f"{URL}/owners"))[0]["missing"], ["owner", "contact", "tier"])
        manager = self.team()
        self.assertEqual(self.ok(self.client.get(f"{URL}/owners", headers=manager)), [])
        self.assertEqual(self.client.put(f"{URL}/owners", json={**body, "documentationUrl": ""}, headers=manager).status_code, 404)

    def test_search_finds_everything_visible_and_nothing_else(self):
        item = self.app()
        self.ok(self.client.put(f"{URL}/owners", json={"application": "Orders", "teamId": item.get("teamId", main.TECHNOLOGY_TEAM_ID), "owner": "Asha"}))
        self.ok(self.client.post(f"{URL}/logbook", json={"text": "Orders were late"}))

        def kinds(text, **extra):
            return [value["kind"] for value in self.ok(self.client.get(f"{URL}/search", params={"q": text}, **extra))["results"]]
        self.assertEqual(kinds("ORDERS"), ["deployment", "package", "logbook"])
        self.assertEqual(kinds("orders dev"), ["deployment"])
        self.assertEqual(kinds("asha"), ["deployment"])
        self.assertIn("machine", kinds("remote"))
        self.assertEqual(kinds("  "), [])
        self.assertEqual(kinds("orders", headers=self.team()), [])


class ForwardingTests(DeskTestCase):
    def setUp(self):
        super().setUp()
        self.http = base.StubHttp()
        self.addCleanup(self.http.close)

    def configure(self, **extra):
        return self.ok(self.client.put(f"{URL}/audit-forwarding", json={"type": "https", "url": self.http.url + "/audit", "authorization": "Bearer s3cret", **extra}))

    def test_forwards_new_events_once_and_resumes_after_an_outage(self):
        self.remote_plane()  # recorded before forwarding was set up
        saved = self.configure()
        self.assertNotIn("s3cret", json.dumps(saved) + self.client.get(f"{URL}/audit-forwarding").text
                         + (main.DATA_DIR / "production" / audit_forwarding.CONFIG_FILE).read_text())
        self.http.codes = [503]
        self.assertIn("503", audit_forwarding.forward()["error"])
        self.assertTrue(audit_forwarding.forward()["waiting"])  # back-off
        self.upload()
        result = self.ok(self.client.post(f"{URL}/audit-forwarding/send"))
        self.assertIsNone(result["error"])
        actions = [value["action"] for value in json.loads(self.http.requests[-1]["body"])]
        self.assertEqual(actions[0], "audit-forwarding.update")
        self.assertIn("package.upload", actions)
        self.assertEqual(self.http.requests[-1]["headers"]["authorization"], "Bearer s3cret")
        self.assertEqual(audit_forwarding.forward()["sent"], 0)

    def test_splunk_format(self):
        self.configure(type="splunk")
        audit_forwarding.forward()
        first = json.loads(self.http.requests[-1]["body"].splitlines()[0])
        self.assertEqual((first["sourcetype"], first["event"]["action"]), ("mina:audit", "audit-forwarding.update"))

    def test_credential_is_not_sent_to_a_changed_address(self):
        self.configure()
        body = {"type": "https", "url": "https://other.example.test/x"}
        self.assertEqual(self.client.put(f"{URL}/audit-forwarding", json=body).status_code, 422)
        self.ok(self.client.put(f"{URL}/audit-forwarding", json={**body, "url": self.http.url + "/new"}))  # same server keeps it
        for url in ("http://siem.example.test/x", "https://u:p@siem.example.test/x", "https://siem.example.test/x?token=1"):
            self.assertEqual(self.client.put(f"{URL}/audit-forwarding", json={**body, "url": url, "authorization": "x"}).status_code, 422, url)

    def test_syslog_tcp_frames_and_technology_only(self):
        server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(server.close)
        received = []

        def accept():
            connection, _ = server.accept()
            with connection:
                while chunk := connection.recv(65536):
                    received.append(chunk)
        thread = threading.Thread(target=accept, daemon=True)
        thread.start()
        self.ok(self.client.put(f"{URL}/audit-forwarding", json={"type": "syslog", "host": "127.0.0.1", "port": server.getsockname()[1], "protocol": "tcp"}))
        self.assertTrue(self.ok(self.client.post(f"{URL}/audit-forwarding/test"))["confirmed"])
        thread.join(5)
        length, _, message = b"".join(received).partition(b" ")
        self.assertEqual(int(length), len(message))
        self.assertTrue(message.startswith(b"<110>1 "), message[:40])
        self.assertIn(b"audit-forwarding.test", message)
        self.remote_plane()
        self.assertEqual(self.client.get(f"{URL}/audit-forwarding", headers=self.team()).status_code, 403)

    def test_a_line_break_cannot_forge_a_second_syslog_message(self):
        self.assertNotIn(b"\n", audit_forwarding.syslog_line({"id": "1", "action": "x", "detail": "a\n<110>1 forged", "outcome": "failure"}, "host"))


class HookTests(DeskTestCase):
    def test_hooks_are_installed_once_and_tick_is_technology_only(self):
        for hook in operations_desk.TICK_HOOKS:
            self.assertEqual(production.TICK_HOOKS.count(hook), 1)
        self.remote_plane()
        self.ok(self.client.post(f"{URL}/tick"))
        self.assertEqual(self.client.post(f"{URL}/tick", headers=self.team()).status_code, 403)


if __name__ == "__main__":
    unittest.main()
