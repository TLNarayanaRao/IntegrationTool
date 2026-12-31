"""Notifications of a channel that does not answer: kept, sent later, bounded, and shown to operators.

Network calls go only to stub servers bound to 127.0.0.1 inside the test.
"""
import json
import smtplib
import threading
import time
import unittest
from datetime import timedelta
from unittest.mock import patch

from administrator.app import alert_rules, main, notifications
from administrator.app import prod_common as pc
from administrator.tests.test_production_runtime import ProductionTestCase, StubHttp

EMOJI = "Bestellung \U0001F339 \U0001F600 ❤️ \U0001F468‍\U0001F469‍\U0001F467 \U0001F1E9\U0001F1EA é"


class NotificationCase(ProductionTestCase):
    def setUp(self):
        super().setUp()
        self.http = StubHttp()
        self.addCleanup(self.http.close)
        self.forget()
        self.addCleanup(self.forget)
        patcher = patch.dict(notifications.SETTINGS, {"attempts": 1, "retrySeconds": 30.0, "maxRetrySeconds": 300.0, "keepHours": 72.0})
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def forget():
        notifications._OUTAGES.clear()
        notifications._LIVE.clear()

    def channel(self, kind="webhook", **extra):
        return self.ok(self.client.post("/api/production/notification-channels", json={
            "name": f"Ops {kind}", "type": kind, "url": self.http.url + "/hook", "events": sorted(notifications.EVENT_KINDS), **extra}))

    def send(self, title, severity="warning", **extra):
        ids = notifications.enqueue(None, {"kind": "alert", "severity": severity, "title": title, "text": "", "fields": {}, **extra})
        self.assertTrue(notifications.drain(20))
        return ids

    def down(self, count=1000):
        self.http.codes = [503] * count

    def up(self, channel=None):
        self.http.codes = []
        for channel_id in list(notifications._OUTAGES):
            notifications.try_again_now(channel_id)

    def log(self):
        return {row["title"]: row for row in self.ok(self.client.get("/api/production/notification-deliveries?limit=500"))}

    def states(self):
        return {title: row["status"] for title, row in self.log().items()}

    def bodies(self):
        return [json.loads(request["body"]) for request in self.http.requests]

    def team_headers(self):
        self.remote_plane()
        team = self.ok(self.client.post("/api/teams", json={"id": "payments", "name": "Payments",
                                                           "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "orders"}],
                                                           "initialAccessKey": {"name": "ci", "roles": ["Application Manager"]}}))
        return {"X-Admin-Key": team["initialAccessKey"]["token"]}

    def actions(self):
        return [entry["action"] for entry in main.read_json(main.AUDIT_FILE, [])]


class OutageTests(NotificationCase):
    def test_messages_of_an_outage_arrive_later_once_and_in_order(self):
        self.channel()
        self.down()
        for index in range(4):
            self.send(f"alert {index}")
        self.assertEqual(set(self.states().values()), {"WAITING"})
        self.up()
        self.http.requests.clear()
        self.assertEqual(notifications.retry_waiting(), {"delivered": 4, "waiting": 0})
        self.assertEqual([body["title"] for body in self.bodies()], [f"alert {index}" for index in range(4)])
        self.assertEqual(notifications.retry_waiting(), {"delivered": 0, "waiting": 0})
        self.assertEqual(len(self.http.requests), 4)
        self.assertEqual(set(self.states().values()), {"DELIVERED"})

    def test_while_the_channel_is_down_only_the_oldest_message_is_tried(self):
        self.channel()
        self.down()
        for index in range(5):
            self.send(f"alert {index}")
        self.assertEqual(len(self.http.requests), 1, "later messages do not knock on a closed door")
        notifications.retry_waiting()
        self.assertEqual(len(self.http.requests), 1, "the pause is kept")
        for channel_id in list(notifications._OUTAGES):
            notifications.try_again_now(channel_id)
        notifications.retry_waiting()
        self.assertEqual([body["title"] for body in self.bodies()], ["alert 0", "alert 0"])

    def test_the_pause_grows_up_to_its_limit(self):
        for expected in (30, 60, 120, 240, 300, 300):
            notifications._note_failure("c", "down")
            value = notifications.outage("c")
            self.assertAlmostEqual(value["next"] - value["tried"], expected, delta=1)

    def test_a_message_keeps_every_character_while_it_waits(self):
        self.channel()
        self.down()
        self.send(EMOJI, text=EMOJI, fields={EMOJI: EMOJI})
        self.up()
        self.http.requests.clear()
        notifications.retry_waiting()
        body = self.bodies()[0]
        self.assertEqual((body["title"], body["text"], body["fields"][EMOJI]), (EMOJI, EMOJI, EMOJI))

    def test_a_restart_does_not_lose_what_was_not_sent(self):
        channel = self.channel()
        event = {"kind": "alert", "severity": "warning", "title": "before restart", "text": "", "fields": {}}
        base = {"channelId": channel["id"], "channelName": "Ops", "channelType": "webhook", "severity": "warning", "attempts": 0,
                "queuedAt": pc.stamp()}
        for status in ("QUEUED", "RETRYING", "WAITING"):
            notifications.record_delivery({**base, "id": status, "title": status, "status": status, "event": {**event, "title": status}})
        notifications.record_delivery({**base, "id": "old", "title": "old format", "status": "QUEUED"})
        self.assertEqual(notifications.recover(), 3)
        notifications.retry_waiting()
        self.assertEqual(sorted(body["title"] for body in self.bodies()), ["QUEUED", "RETRYING", "WAITING"])
        self.assertEqual(self.states()["old format"], "FAILED")

    def test_the_background_loop_sends_what_waits_after_a_start(self):
        channel = self.channel()
        notifications.record_delivery({"id": "w", "channelId": channel["id"], "title": "w", "severity": "info", "status": "QUEUED", "attempts": 0,
                                       "queuedAt": pc.stamp(), "event": {"kind": "alert", "title": "w", "severity": "info"}})
        self.addCleanup(notifications.stop)
        notifications.start()
        deadline = time.monotonic() + 10
        while self.states()["w"] != "DELIVERED" and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(self.states()["w"], "DELIVERED")
        notifications.stop()
        self.assertFalse(notifications._RETRY["thread"].is_alive())

    def test_reminders_about_one_problem_wait_once(self):
        self.channel()
        self.down()
        for index in range(3):
            self.send(f"reminder {index}", alert={"ruleId": "r", "targetId": "t", "phase": "repeat"})
        self.send("other target", alert={"ruleId": "r", "targetId": "u", "phase": "repeat"})
        self.send("resolved", alert={"ruleId": "r", "targetId": "t", "phase": "resolved", "severity": "warning"})
        self.assertEqual(self.states(), {"reminder 0": "SKIPPED", "reminder 1": "SKIPPED", "reminder 2": "WAITING",
                                         "other target": "WAITING", "resolved": "WAITING"})

    def test_a_full_waiting_list_gives_up_the_least_severe_first(self):
        self.channel()
        self.down()
        with patch.object(notifications, "MAX_WAITING", 3):
            self.send("critical old", "critical")
            self.send("info", "info")
            self.send("warning", "warning")
            self.send("critical new", "critical")
            self.assertEqual(self.states(), {"critical old": "WAITING", "info": "DROPPED", "warning": "WAITING", "critical new": "WAITING"})
            self.send("late info", "info")
            self.assertEqual(self.states()["late info"], "DROPPED", "it must not push out an alert")

    def test_messages_older_than_the_limit_expire(self):
        channel = self.channel()
        old = pc.stamp(pc.utcnow() - timedelta(hours=73))
        notifications.record_delivery({"id": "x", "channelId": channel["id"], "title": "x", "severity": "info", "status": "WAITING",
                                       "queuedAt": old, "event": {"kind": "alert", "title": "x"}})
        notifications.retry_waiting()
        self.assertEqual((self.states()["x"], self.http.requests), ("EXPIRED", []))

    def test_waiting_messages_are_never_pushed_out_of_the_log(self):
        self.channel()
        self.down()
        self.send("keep me")
        with patch.object(notifications, "DELIVERY_LIMIT", 10):
            for index in range(30):
                notifications.record_delivery({"id": f"d{index}", "channelId": "other", "title": f"d{index}", "status": "DELIVERED"})
            values = pc.load(notifications.DELIVERIES_FILE, [])
        self.assertEqual(len(values), 11)
        self.assertEqual(values[0]["title"], "keep me")

    def test_passes_at_the_same_time_send_nothing_twice(self):
        self.channel()
        self.down()
        for index in range(5):
            self.send(f"alert {index}")
        self.up()
        self.http.requests.clear()
        threads = [threading.Thread(target=notifications.retry_waiting) for _ in range(6)]
        [thread.start() for thread in threads]
        [thread.join(20) for thread in threads]
        self.assertEqual(len(self.http.requests), 5)

    def test_one_dead_channel_does_not_hold_up_another(self):
        good = StubHttp()
        self.addCleanup(good.close)
        self.channel()
        self.ok(self.client.post("/api/production/notification-channels", json={"name": "Good", "type": "webhook", "url": good.url, "events": ["alert"]}))
        self.down()
        self.send("both")
        self.assertEqual(len(good.requests), 1)
        self.assertEqual(sorted(value["status"] for value in pc.load(notifications.DELIVERIES_FILE, [])), ["DELIVERED", "WAITING"])

    def test_a_refused_message_does_not_block_the_ones_behind_it(self):
        self.channel()
        self.down()
        for index in range(3):
            self.send(f"alert {index}")
        self.up()
        self.http.codes = [400]
        notifications.retry_waiting()
        self.assertEqual(self.states(), {"alert 0": "FAILED", "alert 1": "DELIVERED", "alert 2": "DELIVERED"})

    def test_a_deleted_or_switched_off_channel_ends_the_waiting(self):
        for name, change in (("deleted", lambda item: self.client.delete(f"/api/production/notification-channels/{item['id']}")),
                             ("switched off", lambda item: self.client.put(f"/api/production/notification-channels/{item['id']}/subscriptions",
                                                                           json={"events": ["alert"], "enabled": False}))):
            with self.subTest(name):
                item = self.channel()
                self.down()
                self.send(name)
                self.ok(change(item))
                self.up()
                notifications.retry_waiting()
                self.assertEqual(self.states()[name], "FAILED")
                self.assertIn(name, self.log()[name]["error"])

    def test_a_test_notification_never_waits(self):
        item = self.channel()
        self.down()
        self.send("alert")
        before = len(self.http.requests)
        self.ok(self.client.post(f"/api/production/notification-channels/{item['id']}/test"))
        notifications.drain(20)
        self.assertEqual(len(self.http.requests), before + 1, "tried at once although the channel is down")
        self.assertEqual(self.states()["MINA test notification"], "FAILED")

    def test_a_successful_test_releases_the_waiting_messages(self):
        item = self.channel()
        self.down()
        self.send("alert")
        self.http.codes = []
        self.ok(self.client.post(f"/api/production/notification-channels/{item['id']}/test"))
        notifications.drain(20)
        self.assertIsNone(notifications.outage(item["id"]))
        self.assertEqual(notifications.retry_waiting()["delivered"], 1)

    def test_a_full_queue_keeps_the_message(self):
        self.channel()
        with patch.object(notifications._QUEUE, "put_nowait", side_effect=notifications.queue.Full):
            self.send("burst")
        self.assertEqual(self.states()["burst"], "WAITING")
        notifications.retry_waiting()
        self.assertEqual(self.states()["burst"], "DELIVERED")


class SummaryTests(NotificationCase):
    def backlog(self, kind, count):
        item = self.channel(kind)
        for index in range(count):
            notifications.record_delivery({"id": f"{kind}{index}", "channelId": item["id"], "title": f"alert {index}", "status": "WAITING",
                                           "severity": "critical" if index == 2 else "info", "queuedAt": pc.stamp(),
                                           "event": {"kind": "alert", "severity": "info", "title": f"alert {index}", "text": "", "fields": {}}})

    def test_a_long_backlog_of_a_chat_channel_is_one_message(self):
        for kind in ("slack", "teams"):
            with self.subTest(kind):
                self.http.requests.clear()
                self.backlog(kind, 12)
                notifications.retry_waiting()
                self.assertEqual(len(self.http.requests), 1)
                text = json.dumps(self.bodies()[0])
                self.assertIn("12 notifications", text)
                self.assertIn("CRITICAL", text)
                self.assertTrue(all(f"alert {index}" in text for index in range(12)))

    def test_a_short_backlog_and_a_webhook_get_every_message(self):
        for kind, count in (("slack", 5), ("webhook", 12)):
            with self.subTest(kind):
                self.http.requests.clear()
                self.backlog(kind, count)
                notifications.retry_waiting()
                self.assertEqual(len(self.http.requests), count)

    def test_a_late_message_says_when_it_happened(self):
        event = {"kind": "alert", "title": "x", "fields": {"a": 1}}
        early = {"event": event, "queuedAt": pc.stamp()}
        late = {"event": event, "queuedAt": pc.stamp(pc.utcnow() - timedelta(minutes=5))}
        self.assertEqual(notifications.late_event(early), event)
        self.assertEqual(notifications.late_event(late)["fields"], {"a": 1, "Happened at": late["queuedAt"]})
        self.assertEqual(event["fields"], {"a": 1}, "the stored event is unchanged")


class MailAnswerTests(unittest.TestCase):
    def outcome(self, error):
        channel = {"type": "email", "config": {"smtpHost": "127.0.0.1", "smtpPort": 1, "smtpSecurity": "none", "fromAddress": "a@x", "toAddresses": ["b@x"]}}
        with patch.object(smtplib, "SMTP", side_effect=error), self.assertRaises(notifications.DeliveryError) as caught:
            notifications.send_email(channel, {}, {"title": "x"})
        return caught.exception.retryable

    def test_try_again_later_answers_are_retried_and_final_ones_are_not(self):
        for error, retryable in ((smtplib.SMTPRecipientsRefused({"b@x": (451, b"greylisted")}), True),
                                 (smtplib.SMTPRecipientsRefused({"b@x": (550, b"unknown")}), False),
                                 (smtplib.SMTPAuthenticationError(454, b"later"), True), (smtplib.SMTPAuthenticationError(535, b"no"), False),
                                 (smtplib.SMTPDataError(452, b"full"), True), (smtplib.SMTPDataError(554, b"spam"), False),
                                 (ConnectionRefusedError(), True), (smtplib.SMTPServerDisconnected("x"), True)):
            with self.subTest(error=repr(error)):
                self.assertEqual(self.outcome(error), retryable)


class ApiTests(NotificationCase):
    def test_the_channel_list_shows_what_waits(self):
        item = self.channel()
        self.down()
        self.send("one")
        self.send("two")
        shown = self.ok(self.client.get("/api/production/notification-channels"))[0]["delivery"]
        self.assertEqual((shown["waiting"], shown["error"]), (2, "HTTP 503"))
        self.assertTrue(shown["waitingSince"] and shown["nextAttemptAt"])
        self.assertEqual(self.ok(self.client.get("/api/production/overview"))["notificationsWaiting"], 2)
        self.up()
        self.assertEqual(self.ok(self.client.post(f"/api/production/notification-channels/{item['id']}/retry"))["waiting"], 0)
        shown = self.ok(self.client.get("/api/production/notification-channels"))[0]["delivery"]
        self.assertEqual(shown["waiting"], 0)
        self.assertTrue(shown["lastDeliveredAt"])
        self.assertIn("notification.channel.retry", self.actions())

    def test_the_stored_message_is_not_part_of_the_delivery_list(self):
        self.channel()
        self.down()
        self.send("one", text="INNER-TEXT")
        response = self.client.get("/api/production/notification-deliveries")
        self.assertNotIn("INNER-TEXT", response.text)
        self.assertNotIn('"event"', response.text)

    def test_a_given_up_message_can_be_sent_again_once(self):
        self.channel()
        self.http.codes = [400]
        [identifier] = self.send("wrong")
        self.assertTrue(self.log()["wrong"]["canResend"])
        url = f"/api/production/notification-deliveries/{identifier}/resend"
        self.assertEqual(self.ok(self.client.post(url))["status"], "DELIVERED")
        self.assertEqual(self.client.post(url).status_code, 409)
        self.assertEqual(self.client.post("/api/production/notification-deliveries/none/resend").status_code, 404)
        self.assertEqual(self.actions().count("notification.resend"), 1)

    def test_sending_again_needs_a_channel_that_is_on(self):
        item = self.channel()
        self.http.codes = [400]
        [identifier] = self.send("wrong")
        self.ok(self.client.put(f"/api/production/notification-channels/{item['id']}/subscriptions", json={"events": ["alert"], "enabled": False}))
        self.assertEqual(self.client.post(f"/api/production/notification-deliveries/{identifier}/resend").status_code, 409)

    def test_delivery_teams_can_neither_retry_nor_send_again(self):
        headers = self.team_headers()
        item = self.channel()
        self.http.codes = [400]
        [identifier] = self.send("wrong")
        count = len(self.http.requests)
        for url in (f"notification-channels/{item['id']}/retry", f"notification-deliveries/{identifier}/resend", "alert-rules/preview"):
            with self.subTest(url):
                body = {"name": "x", "metric": "deployment-failed"} if "preview" in url else None
                self.assertEqual(self.client.post(f"/api/production/{url}", headers=headers, json=body).status_code, 403)
        self.assertEqual(len(self.http.requests), count)
        self.assertNotIn("notificationsWaiting", self.client.get("/api/production/overview", headers=headers).json())

    def test_correcting_the_address_sends_the_waiting_messages(self):
        item = self.channel()
        self.down()
        self.send("one")
        other = StubHttp()
        self.addCleanup(other.close)
        self.ok(self.client.put(f"/api/production/notification-channels/{item['id']}", json={
            "name": "Ops", "type": "webhook", "url": other.url, "events": ["alert"]}))
        notifications.retry_waiting()
        self.assertEqual((len(other.requests), self.states()["one"]), (1, "DELIVERED"))

    def test_saving_a_channel_without_its_address_keeps_the_address_and_secret(self):
        item = self.channel(signingSecret="scratch")
        self.ok(self.client.put(f"/api/production/notification-channels/{item['id']}", json={
            "name": "Renamed", "type": "webhook", "events": ["alert"], "url": None, "signingSecret": None}))
        self.send("one")
        self.assertIn("x-mina-signature", self.http.requests[0]["headers"])

    def test_the_metrics_show_how_many_messages_wait(self):
        self.channel()
        self.down()
        self.send("one")
        from administrator.app import prometheus_export
        text = prometheus_export.render({"teamId": main.TECHNOLOGY_TEAM_ID, "name": "admin", "controlPlaneAccess": True})
        self.assertRegex(str(text), r"mina_notifications_waiting 1(\.0)?\b")


class PreviewTests(NotificationCase):
    def preview(self, **body):
        return self.ok(self.client.post("/api/production/alert-rules/preview", json={"name": "p", "metric": "deployment-failed", **body}))

    def deployments(self):
        main.write_json(main.DEPLOYMENTS_FILE, [
            {"id": "a", "application": EMOJI, "environment": "dev", "state": "FAILED", "teamId": "technology-team", "dataPlaneId": "localhost"},
            {"id": "b", "application": "Bravo", "environment": "production", "state": "STOPPED", "teamId": "technology-team", "dataPlaneId": "localhost"}])

    def test_a_preview_shows_who_would_alert_and_stores_nothing(self):
        self.deployments()
        self.channel()
        value = self.preview()
        self.assertEqual((value["targets"], value["breaches"], value["noData"]), (2, 1, 0))
        self.assertEqual([(row["name"], row["breach"]) for row in value["items"]], [(EMOJI, True), ("Bravo", False)])
        self.assertEqual(pc.load("alert-rules.json", []), [])
        notifications.drain(5)
        self.assertEqual(self.http.requests, [])

    def test_a_preview_follows_scope_and_limit_and_refuses_wrong_input(self):
        self.deployments()
        self.assertEqual(self.preview(environment="production")["breaches"], 0)
        self.assertEqual(self.preview(deploymentId="a")["targets"], 1)
        self.assertEqual(self.preview(operator="<", threshold=1)["breaches"], 1)
        self.assertEqual(self.preview(metric="error-rate")["noData"], 2)
        for body in ({"metric": "nonsense"}, {"name": ""}, {"threshold": "many"}):
            with self.subTest(body):
                self.assertEqual(self.client.post("/api/production/alert-rules/preview", json={"name": "p", "metric": "deployment-failed", **body}).status_code, 422)

    def test_a_preview_shows_at_most_100_rows_with_alerts_first(self):
        main.write_json(main.DEPLOYMENTS_FILE, [{"id": f"d{index}", "application": f"App {index:03}", "environment": "dev", "dataPlaneId": "localhost",
                                                 "teamId": "technology-team", "state": "FAILED" if index == 149 else "STOPPED"} for index in range(150)])
        value = self.preview()
        self.assertEqual((value["targets"], len(value["items"]), value["items"][0]["name"]), (150, 100, "App 149"))


class IncidentTests(NotificationCase):
    def setUp(self):
        super().setUp()
        self.failed("FAILED")

    def failed(self, state):
        main.write_json(main.DEPLOYMENTS_FILE, [{"id": "a", "application": "Orders", "environment": "dev", "state": state,
                                                 "teamId": "technology-team", "dataPlaneId": "localhost"}] if state else [])

    def rule(self, **extra):
        return self.ok(self.client.post("/api/production/alert-rules", json={"name": "Failed", "metric": "deployment-failed", **extra}))

    def change(self, rule, **extra):
        fields = {key: value for key, value in rule.items() if key in alert_rules.RuleRequest.model_fields}
        return self.ok(self.client.put(f"/api/production/alert-rules/{rule['id']}", json={**fields, **extra}))

    def phases(self):
        alert_rules.evaluate()
        self.assertTrue(notifications.drain(20))
        return [body["alert"]["phase"] for body in self.bodies()]

    def test_a_channel_added_later_hears_about_the_alert_that_is_firing_once(self):
        rule = self.rule()
        self.assertEqual(self.phases(), [])
        self.change(rule, channelIds=[self.channel()["id"]])
        self.assertEqual(self.phases(), ["firing"])
        self.assertEqual(self.phases(), ["firing"])

    def test_whoever_was_told_hears_the_end_when_the_rule_or_target_is_gone(self):
        for name, end in (("switched off", lambda rule: self.change(rule, enabled=False)),
                          ("deleted", lambda rule: self.ok(self.client.delete(f"/api/production/alert-rules/{rule['id']}"))),
                          ("target removed", lambda rule: self.failed(None))):
            with self.subTest(name):
                self.failed("FAILED")
                rule = self.rule(channelIds=[self.channel()["id"]])
                self.assertEqual(self.phases(), ["firing"])
                end(rule)
                self.assertEqual(self.phases(), ["firing", "resolved"])
                self.assertEqual(self.phases(), ["firing", "resolved"])
                self.client.delete(f"/api/production/alert-rules/{rule['id']}")
                for item in notifications.channels():
                    self.client.delete(f"/api/production/notification-channels/{item['id']}")
                alert_rules.evaluate()
                self.http.requests.clear()

    def test_a_rule_that_does_not_report_the_end_stays_silent_when_switched_off(self):
        rule = self.rule(channelIds=[self.channel()["id"]], notifyResolved=False)
        self.phases()
        self.change(rule, enabled=False)
        self.assertEqual(self.phases(), ["firing"])


class CsvApiTests(ProductionTestCase):
    def test_scripts_still_get_csv_without_a_byte_order_mark(self):
        main.audit("test.event", EMOJI)
        response = self.client.get("/api/production/audit-ledger/export?format=csv")
        self.assertTrue(response.content.startswith(b"seq,time,actor"))
        self.assertIn(EMOJI, response.content.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()