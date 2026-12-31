"""Delivery metrics, release insight, scorecards, notification channels and Sandbox access.

State lives in a temporary data folder. Notifications go only to stub servers bound to
127.0.0.1 inside the test; incident services are replaced by a recorder.
"""
import hashlib
import hmac
import io
import json
import smtplib
import socketserver
import threading
import unittest
import zipfile
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from administrator.app import delivery_metrics, main, notifications, release_insight, sandbox_access, scorecards
from administrator.app import prod_common as pc
from administrator.tests.test_production_runtime import StubHttp, StubSmtp
from administrator.tests.test_r12_observe_insight import TECH, InsightTestCase, now_iso
from administrator.tests.test_r16_delivery import DeliveryTestCase
from administrator.tests.test_r20_cp_governance import quiet_client

HOUR = 3600


def archive(version, *, dev=(), production=(), tasks=("main",), secrets=("DB_PASSWORD",)):
    """A deployment package with chosen profile entries [(key, value, type)], tasks and secret names."""
    manifest = {"format": "mina-deployment", "formatVersion": 1, "artifact": "orders", "version": version, "applicationName": "Orders",
                "applicationId": "orders", "target": "on-prem", "environments": ["dev", "production"],
                "secretKeysByEnvironment": {"dev": list(secrets), "production": list(secrets)},
                "starterTaskIds": [tasks[0]], "includedTaskIds": list(tasks)}
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as target:
        target.writestr("manifest.json", json.dumps(manifest))
        target.writestr("application/project.json", json.dumps({"id": "orders", "properties": {"dev": [], "production": []}}))
        for task in tasks:
            target.writestr(f"application/tasks/{task}.json", json.dumps({
                "id": task, "name": task, "kind": "starter" if task == tasks[0] else "subtask", "activities": []}))
        for environment, entries in (("dev", dev), ("production", production)):
            target.writestr(f"environments/{environment}.json", json.dumps(
                [{"key": key, "value": value, "data_type": kind} for key, value, kind in entries]))
    return output.getvalue()


class DeliveryMetricTests(InsightTestCase):
    def history(self, *changes, deployment="dep", team=TECH):
        """changes: (seconds ago, package version or None for a revert)."""
        values = main.read_json(main.REVISIONS_FILE, [])
        for index, (offset, version) in enumerate(changes):
            values.append({"id": f"{deployment}-{index}", "revision": index + 1, "time": now_iso(-offset), "assetType": "deployment",
                           "assetId": deployment, "teamId": team, "actor": "ann",
                           "action": "deployment.revert" if version is None else "deployment.configuration" if index else "application.deploy",
                           "snapshot": {} if version is None else {"packageId": f"orders:{version}", "environment": "dev"}})
        main.write_json(main.REVISIONS_FILE, values)

    def events(self):
        return [(event["packageId"].partition(":")[2], event["failed"], event["failure"]) for event in delivery_metrics.change_events()]

    def metrics(self, headers=None, **query):
        return self.ok(self.client.get("/api/delivery/metrics", params=query, headers=headers or {}))

    def test_a_configuration_change_is_not_a_deployment(self):
        self.history((400, "1"), (300, "1"), (200, "2"), (100, "2"))
        self.assertEqual(self.events(), [("1", False, None), ("2", False, None)])

    def test_going_back_to_the_previous_version_is_a_failed_change(self):
        self.history((400, "1"), (300, "2"), (100, "1"))
        self.assertEqual(self.events(), [("1", False, None), ("2", True, "rolled back")])
        overall = self.metrics()["overall"]
        self.assertEqual((overall["deployments"], overall["failedChanges"], overall["changeFailureRatePercent"]), (2, 1, 50.0))
        self.assertEqual(overall["timeToRestoreHours"], {"median": round(200 / HOUR, 2), "samples": 1})

    def test_a_revert_marks_the_change_and_is_not_a_change(self):
        self.history((400, "1"), (300, "2"), (200, None), (199, "1"), (100, "3"))
        self.assertEqual(self.events(), [("1", False, None), ("2", True, "reverted"), ("3", False, None)])

    def test_releasing_a_version_again_after_its_rollback_is_a_new_change(self):
        self.history((400, "1"), (300, "2"), (200, "1"), (100, "2"))
        # Fixed bug: the second release of 2 looks like "back to the previous version" and is not counted at all.
        self.assertEqual([version for version, _, _ in self.events()], ["1", "2", "2"])

    def test_revisions_are_read_in_time_order_and_damaged_ones_skipped(self):
        self.history((400, "1"), (100, "3"), (200, "2"))
        values = main.read_json(main.REVISIONS_FILE, [])
        main.write_json(main.REVISIONS_FILE, [*values, {"assetType": "deployment", "assetId": "dep", "time": "never", "action": "application.deploy",
                                                        "snapshot": {"packageId": "orders:9"}}, {"assetType": "team", "assetId": "dep"}])
        self.assertEqual([version for version, _, _ in self.events()], ["1", "2", "3"])

    def test_the_window_and_filters(self):
        self.history((40 * 86400, "1"), (5 * 86400, "2"), (HOUR, "3"))
        for query, count in (({}, 2), ({"days": 2}, 1), ({"days": 365}, 3), ({"environment": "dev"}, 2), ({"environment": "qa"}, 0),
                             ({"application": "none"}, 0), ({"teamId": "none"}, 0)):
            with self.subTest(query=query):
                self.assertEqual(self.metrics(**query)["overall"]["deployments"], count)
        report = self.metrics(days=14)
        self.assertEqual([week["deployments"] for week in report["weekly"]], [0, 2])
        self.assertEqual((self.metrics(days=0)["days"], self.metrics(days=9999)["days"]), (1, 365))

    def test_teams_read_only_their_own_changes(self):
        manager, viewer = self.team()
        self.history((400, "1"), deployment="theirs")
        self.history((300, "1"), (200, "2"), deployment="mine", team="payments")
        self.assertEqual(self.metrics()["overall"]["deployments"], 3)
        for headers in (manager, viewer):
            report = self.metrics(headers)
            self.assertEqual({row["deploymentId"] for row in report["recent"]}, {"mine"})
            self.assertEqual(self.client.get("/api/delivery/metrics", params={"teamId": TECH}, headers=headers).status_code, 403)

    def test_bands(self):
        cases = (("deploymentFrequency", ((1, "elite"), (0.99, "high"), (1 / 7, "high"), (0.1, "medium"), (0.01, "low"), (None, None))),
                 ("leadTimeHours", ((0, "elite"), (24, "high"), (168, "high"), (169, "medium"), (721, "low"))),
                 ("changeFailureRatePercent", ((0, "elite"), (5, "elite"), (5.1, "high"), (15, "medium"), (16, "low"))),
                 ("timeToRestoreHours", ((0.9, "elite"), (1, "high"), (25, "medium"), (169, "low"))))
        for metric, values in cases:
            for value, expected in values:
                with self.subTest(metric=metric, value=value):
                    self.assertEqual(delivery_metrics.band(metric, value), expected)

    def test_median(self):
        for values, expected in (([], None), ([3], 3), ([5, 1, 3], 3), ([4, 1, 3, 2], 2.5)):
            with self.subTest(values=values):
                self.assertEqual(delivery_metrics._median(values), expected)

    def test_a_package_uploaded_after_the_change_gives_no_negative_lead_time(self):
        moment = pc.utcnow()
        event = {"teamId": TECH, "packageId": "p", "time": moment, "failed": False, "first": True}
        for start, samples in ((moment + timedelta(hours=1), 0), (moment - timedelta(hours=6), 1)):
            with self.subTest(samples=samples):
                lead = delivery_metrics.summarize([event], 30, {(TECH, "p"): start})["leadTimeHours"]
                self.assertEqual((lead["samples"], lead["median"]), (samples, 6.0 if samples else None))
        self.assertIsNone(delivery_metrics.summarize([], 30, {})["changeFailureRatePercent"])


class ReleaseInsightTests(InsightTestCase):
    BASE = "/api/change-control"

    def add(self, version, team=None, **content):
        self.ok(self.client.post("/api/packages" + (f"?teamId={team}" if team else ""),
                                 files={"file": (f"orders-{version}.mpkg", archive(version, **content), "application/zip")}))

    def diff(self, **query):
        return self.client.get(f"{self.BASE}/diff/packages", params=query)

    def test_a_package_diff_never_shows_secret_values(self):
        self.add("1.0.0", dev=[("db.password", "old-secret", "password"), ("url", "http://a", "string"), ("gone", "1", "string")])
        self.add("1.0.1", dev=[("db.password", "new-secret", "password"), ("url", "http://b", "string"), ("fresh", "2", "string")],
                 tasks=("main", "extra"), secrets=("DB_PASSWORD", "API_KEY"))
        response = self.diff(**{"from": "orders:1.0.0", "to": "orders:1.0.1"})
        body = self.ok(response)
        self.assertNotIn("old-secret", response.text)
        self.assertNotIn("new-secret", response.text)
        rows = {row["key"]: (row["change"], row["from"], row["to"]) for row in body["properties"]}
        self.assertEqual((rows["url"], rows["gone"], rows["fresh"]),
                         (("changed", "http://a", "http://b"), ("removed", "1", None), ("added", None, "2")))
        self.assertEqual([(task["id"], task["change"]) for task in body["tasks"]], [("extra", "added")])
        self.assertEqual({row["environment"]: row["added"] for row in body["secrets"]}, {"dev": ["API_KEY"], "production": ["API_KEY"]})

    def test_a_package_compared_with_itself_has_no_changes(self):
        self.add("1.0.0", dev=[("a", "1", "string")])
        summary = self.ok(self.diff(**{"from": "orders:1.0.0", "to": "orders:1.0.0"}))["summary"]
        self.assertEqual(set(summary.values()), {0})

    def test_diff_errors_and_team_isolation(self):
        manager, _ = self.team()
        self.add("1.0.0")
        self.assertEqual(self.diff(to="orders:1.0.0").status_code, 422)
        self.assertEqual(self.diff(**{"from": "orders:9.9.9", "to": "orders:1.0.0"}).status_code, 404)
        self.assertEqual(self.client.get(f"{self.BASE}/diff/packages", headers=manager,
                                         params={"from": "orders:1.0.0", "to": "orders:1.0.0"}).status_code, 404)
        self.add("1.0.0", team="payments")
        self.assertEqual(self.diff(**{"from": "orders:1.0.0", "to": "orders:1.0.0"}).status_code, 409)  # which team?

    def test_environment_comparison(self):
        self.add("1.0.0", dev=[("url", "http://dev", "string"), ("only", "1", "string"), ("same", "x", "string"), ("pw", "s3cret-dev", "password")],
                 production=[("url", " ", "string"), ("same", "x", "string"), ("pw", "s3cret-prod", "password")])
        response = self.client.get(f"{self.BASE}/compare/environments", params={"packageId": "orders:1.0.0"})
        rows = {row["key"]: row for row in self.ok(response)["properties"]}
        self.assertNotIn("s3cret", response.text)
        self.assertEqual((rows["only"]["missingIn"], rows["url"]["blankIn"]), (["production"], ["production"]))
        self.assertEqual({key: row["differs"] for key, row in rows.items()}, {"url": True, "only": False, "same": False, "pw": False})
        self.assertEqual(self.client.get(f"{self.BASE}/compare/environments",
                                         params={"packageId": "orders:1.0.0", "environments": "dev,moon"}).status_code, 404)

    def test_revisions_are_folded_to_the_full_state(self):
        revisions = [{"revision": 1, "snapshot": {"packageId": "a:1", "environment": "dev", "instances": 1}},
                     {"revision": 2, "snapshot": {"instances": 3, "rolling": True}}, {"revision": 3, "snapshot": None},
                     {"revision": 4, "snapshot": {"packageId": "a:2"}}]
        output = release_insight.folded(revisions)
        self.assertEqual(output[-1]["state"], {"packageId": "a:2", "environment": "dev", "instances": 3})
        self.assertEqual([entry["changed"] for entry in output[1:]], [["instances"], [], ["packageId"]])
        self.assertEqual(output[0]["state"]["instances"], 1)

    def test_revision_routes_refuse_unknown_and_foreign_revisions(self):
        manager, _ = self.team()
        self.deployment("dep", "orders")
        main.record_revision("deployment", "dep", "application.deploy", {"packageId": "orders:1", "instances": 1}, actor="ann", team_id=TECH)
        main.record_revision("deployment", "dep", "deployment.configuration", {"instances": 2}, actor="ann", team_id=TECH)
        path = f"{self.BASE}/diff/revisions/dep"
        self.assertEqual(self.ok(self.client.get(path, params={"from": 1, "to": 2}))["changes"], [{"field": "instances", "from": 1, "to": 2}])
        for query, status in (({}, 422), ({"from": 7}, 404), ({"from": "x"}, 404), ({"from": 1, "to": "x"}, 404)):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(path, params=query).status_code, status)
        for url in (f"{path}?from=1", f"{self.BASE}/releases/dep", f"{self.BASE}/compare/deployments?left=dep&right=dep"):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url, headers=manager).status_code, 404)
        history = self.ok(self.client.get(f"{self.BASE}/releases/dep"))
        self.assertEqual([(row["revision"], row["current"], row["rollbackable"]) for row in history["revisions"]], [(2, True, False), (1, False, True)])

    def test_port_names(self):
        for key, expected in (("api.port", True), ("API_PORT", True), ("httpPort", True), ("listen-port", True), ("port", True), ("report", False),
                              ("support", False), ("port.name", False), ("export", False), ("transport", False), ("", False)):
            with self.subTest(key=key):
                self.assertIs(release_insight.port_key(key), expected)

    def test_port_conflicts_hide_other_teams(self):
        manager, _ = self.team()
        port = [{"key": "api.port", "value": "8085", "data_type": "string"}]
        self.package("orders", profile=port)
        self.package("orders", "payments", profile=port)
        self.deployment("theirs", "orders", application="Secret project")
        self.assertEqual(self.client.get(f"{self.BASE}/conflicts").json()["portConflicts"], [])
        self.deployment("mine", "orders", "payments")
        whole = self.ok(self.client.get(f"{self.BASE}/conflicts"))
        self.assertEqual((whole["count"], whole["portConflicts"][0]["port"]), (1, 8085))
        own = self.client.get(f"{self.BASE}/conflicts", headers=manager)
        self.assertEqual(len(own.json()["portConflicts"]), 1)
        self.assertNotIn("Secret project", own.text)
        self.assertNotIn("theirs", own.text)
        self.assertEqual(self.client.get(f"{self.BASE}/conflicts", params={"dataPlaneId": "localhost"}).json()["count"], 0)

    def test_a_port_value_that_is_not_a_decimal_number_is_ignored(self):
        for text in ("abc", "0", "65536", "-1", "80.5", "\u00b2"):
            with self.subTest(text=text), patch.object(release_insight, "profile", return_value=[{"key": "api.port", "value": text}]):
                self.deployment("dep", "orders")
                # Fixed bug: "\u00b2".isdigit() is True but int() refuses it (ValueError, 500 for the conflicts of every deployment).
                with patch.object(pc, "package_of", return_value={"packageId": "orders:1.0.0"}):
                    response = quiet_client().get(f"{self.BASE}/conflicts")
                self.assertEqual(response.status_code, 200, response.text)


class ScorecardTests(InsightTestCase):
    def test_grades(self):
        for score, letter in ((100, "A"), (90, "A"), (89, "B"), (75, "B"), (74, "C"), (60, "C"), (59, "D"), (40, "D"), (39, "F"), (0, "F"), (None, "N/A")):
            with self.subTest(score=score):
                self.assertEqual(scorecards.grade(score), letter)

    def test_penalties_are_capped_and_the_score_never_negative(self):
        item = self.deployment("dep", "orders")
        item["state"] = "FAILED"
        nothing = {"incidents": {}, "slos": {}, "residue": {}, "expiring": {}, "endpoints": {}, "metered": set()}
        patcher = patch.object(scorecards.drift, "findings", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.assertEqual(scorecards.score(item, nothing)["score"], 60)
        worst = {**nothing, "incidents": {"dep": [{"severity": "critical", "ruleName": "r"}] * 9}, "slos": {"dep": [{"status": "BREACHED", "name": "s"}] * 5},
                 "endpoints": {"dep": [{"key": "k", "status": "DOWN"}] * 9}}
        result = scorecards.score(item, worst)
        self.assertEqual({factor["area"]: factor["penalty"] for factor in result["factors"]}, {"runtime": 40, "alerts": 40, "slo": 30, "endpoints": 30})
        self.assertEqual((result["score"], result["grade"]), (0, "F"))

    def test_a_stopped_deployment_has_no_score_and_does_not_lower_the_average(self):
        item = self.deployment("dep", "orders")
        self.assertIsNone(scorecards.score({**item, "state": "STOPPED"}, {})["score"])
        values = [{"score": 100, "grade": "A"}, {"score": 50, "grade": "D"}, {"score": None, "grade": "N/A"}]
        summary = scorecards.summary(values)
        self.assertEqual((summary["deployments"], summary["scored"], summary["average"], summary["needsAttention"]), (3, 2, 75.0, 1))
        self.assertIsNone(scorecards.summary([])["average"])

    def test_history_keeps_the_lowest_and_latest_score_and_forgets_old_days(self):
        self.deployment("dep", "orders")
        today = pc.utcnow().date()
        old, edge = (today - timedelta(days=30)).isoformat(), (today - timedelta(days=29)).isoformat()
        pc.save(scorecards.HISTORY_FILE, {"dep": [{"date": old, "min": 1, "last": 1}, {"date": "garbage"}, {"date": edge, "min": 5, "last": 5}],
                                          "deleted": [{"date": edge}]})
        for value in (80, 40, 70):
            with patch.object(scorecards, "scorecards", return_value=[{"deploymentId": "dep", "score": value}]):
                scorecards.record()
        self.assertEqual(set(scorecards.history()), {"dep"})
        self.assertEqual([entry["date"] for entry in scorecards.history()["dep"]], [edge, today.isoformat()])
        self.assertEqual(scorecards.history()["dep"][-1], {"date": today.isoformat(), "min": 40, "last": 70, "samples": 3})

    def test_visibility(self):
        manager, viewer = self.team()
        self.deployment("mine", "orders", "payments")
        self.deployment("theirs", "orders")
        for headers in (manager, viewer):
            listed = self.ok(self.client.get("/api/reliability/scorecards", headers=headers))
            self.assertEqual([row["deploymentId"] for row in listed["scorecards"]], ["mine"])
            self.assertEqual(self.client.get("/api/reliability/scorecards/theirs", headers=headers).status_code, 404)
        self.assertEqual(self.client.get("/api/reliability/scorecards/none").status_code, 404)


class NotificationRuleTests(unittest.TestCase):
    def test_blocked_addresses(self):
        for address, blocked in (("169.254.169.254", True), ("::ffff:169.254.169.254", True), ("64:ff9b::a9fe:a9fe", True), ("fe80::1%eth0", True),
                                 ("0.0.0.0", True), ("::", True), ("224.0.0.1", True), ("240.0.0.1", True), ("host", True),
                                 ("10.0.0.5", False), ("127.0.0.1", False), ("8.8.8.8", False)):
            with self.subTest(address=address):
                self.assertIs(bool(notifications.blocked_address(address)), blocked)

    def test_urls(self):
        for url in ("", "ftp://host/x", "file:///etc/passwd", "//host/x", "http://", "http://[::1", "http://host:99999/", "http://169.254.169.254/latest",
                    "http://[fe80::1]/", "https://METADATA.google.internal/", "https://host/" + "x" * 2048):
            with self.subTest(url=url[:60]), self.assertRaises(HTTPException) as caught:
                notifications.validate_url(url)
            self.assertEqual(caught.exception.status_code, 422)
        self.assertEqual(notifications.validate_url(" https://hooks.example.test/a "), "https://hooks.example.test/a")

    def test_a_name_with_one_blocked_address_is_refused(self):
        answers = [(0, 0, 0, "", (address, 443)) for address in ("93.184.216.34", "169.254.169.254")]
        with patch.object(notifications.socket, "getaddrinfo", return_value=answers), self.assertRaises(notifications.DeliveryError) as caught:
            notifications.resolve_allowed("rebind.example.test", 443)
        self.assertFalse(caught.exception.retryable)

    def test_subscriptions(self):
        channel = {"events": ["alert"], "minSeverity": "warning"}
        for change, event, expected in (({}, {"severity": "critical"}, True), ({}, {"severity": "info"}, False), ({}, {}, False),
                                        ({}, {"severity": "critical", "kind": "drift"}, False), ({"enabled": False}, {"severity": "critical"}, False),
                                        ({"events": []}, {"severity": "critical"}, False), ({"events": None}, {"severity": "critical"}, True),
                                        ({}, {"severity": "info", "alert": {"phase": "resolved", "severity": "critical"}}, True),
                                        ({}, {"severity": "info", "alert": {"phase": "resolved", "severity": "info"}}, False)):
            with self.subTest(change=change, event=event):
                self.assertIs(notifications.wants({**channel, **change}, {"kind": "alert", **event}), expected)

    def test_a_resolve_closes_the_incident_its_trigger_opened(self):
        sent = []
        secrets = {"integrationKey": "key"}
        alert = {"ruleId": "r 1", "targetId": "dep/1"}
        with patch.object(notifications, "_post", lambda url, body, headers: sent.append((url, json.loads(body))) or 202):
            for phase in ("firing", "resolved"):
                event = {"kind": "alert", "title": f"High {phase}", "severity": "critical", "alert": {**alert, "phase": phase}}
                for kind in ("pagerduty", "opsgenie"):
                    notifications.send_incident({"type": kind, "config": {"region": "eu"}}, secrets, event)
        self.assertEqual([body.get("event_action") for _, body in sent], ["trigger", None, "resolve", None])
        self.assertEqual(sent[0][1]["dedup_key"], sent[2][1]["dedup_key"])
        self.assertEqual(sent[3][0], "https://api.eu.opsgenie.com/v2/alerts/mina-r%201-dep%2F1/close?identifierType=alias")
        self.assertEqual(sent[1][1]["alias"], "mina-r 1-dep/1")


class NotificationChannelTests(DeliveryTestCase):
    PATH = "/api/production/notification-channels"

    def stub(self, factory):
        value = factory()
        self.addCleanup(value.close)
        return value

    def channel(self, status=200, **fields):
        response = self.client.post(self.PATH, json={"name": "c", "type": "webhook", **fields})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def email(self, smtp, **fields):
        return self.channel(**{"type": "email", "smtpHost": "127.0.0.1", "smtpPort": smtp.port, "smtpSecurity": "none",
                               "fromAddress": "mina@example.test", "toAddresses": ["ops@example.test"], **fields})

    def deliver(self, kind="alert", title="Queue is full", **options):
        notifications.notify(kind, title, **options)
        self.assertTrue(notifications.drain(10))
        return self.ok(self.client.get("/api/production/notification-deliveries"))[0]

    def test_secrets_are_encrypted_never_returned_and_kept_on_update(self):
        item = self.channel(url="https://hooks.example.test/token-abc", signingSecret="sign-me")
        listed = self.client.get(self.PATH)
        stored = (main.DATA_DIR / "production" / notifications.CHANNELS_FILE).read_text(encoding="utf-8")
        for secret in ("token-abc", "sign-me"):
            with self.subTest(secret=secret):
                self.assertNotIn(secret, listed.text + stored + json.dumps(item))
        self.ok(self.client.put(f"{self.PATH}/{item['id']}", json={"name": "renamed", "type": "webhook"}))
        secrets = notifications.channel_secrets(notifications.channels()[0])
        self.assertEqual(secrets, {"url": "https://hooks.example.test/token-abc", "signingSecret": "sign-me"})
        # Another type never inherits the secrets of the old one.
        self.assertEqual(self.client.put(f"{self.PATH}/{item['id']}", json={"name": "c", "type": "slack"}).status_code, 422)

    def test_validation(self):
        mail = {"type": "email", "smtpHost": "h", "fromAddress": "a@example.test", "toAddresses": ["b@example.test"]}
        for fields in ({}, {"url": "ftp://x"}, {"url": "https://x.test", "events": ["odd"]}, {"type": "pagerduty"}, {"type": "pagerduty", "integrationKey": "a b"},
                       {"type": "fax"}, {**mail, "toAddresses": []}, {**mail, "fromAddress": "a@example.test\r\nBcc: x@example.test"},
                       {**mail, "toAddresses": ["a@example.test,b@example.test"]}, {**mail, "smtpPort": 0}):
            with self.subTest(fields=fields):
                self.channel(422, **fields)

    def test_a_blank_name_is_refused(self):
        # Fixed bug: min_length counts the spaces, then the name is stored as "".
        self.channel(422, name="  ", url="https://x.test")

    def test_an_update_cannot_blank_a_name_or_break_the_subject(self):
        item = self.channel(url="https://x.test")
        self.assertEqual(self.client.put(f"{self.PATH}/{item['id']}", json={"name": " ", "type": "webhook"}).status_code, 422)
        mail = {"name": "m", "type": "email", "smtpHost": "h", "fromAddress": "a@example.test", "toAddresses": ["b@example.test"]}
        for prefix, status in (("a\rb", 422), ("a\u2028b", 422), ("a\x0bb", 422), ("Zür\u00a0ich", 200)):
            with self.subTest(prefix=prefix):
                self.channel(status, **{**mail, "subjectPrefix": prefix})

    def test_a_stored_prefix_with_a_line_break_still_delivers(self):
        smtp = self.stub(StubSmtp)
        self.email(smtp)
        values = notifications.channels()
        values[0]["config"]["subjectPrefix"] = "[MINA]\nBcc: x@example.test"
        notifications.pc.save(notifications.CHANNELS_FILE, values)
        self.assertEqual(self.deliver()["status"], "DELIVERED")
        self.assertIn("Subject: [MINA] Bcc: x@example.test [", smtp.messages[0])

    def test_a_subject_prefix_with_a_line_break_is_refused(self):
        smtp = self.stub(StubSmtp)
        response = self.client.post(self.PATH, json={
            "name": "mail", "type": "email", "smtpHost": "127.0.0.1", "smtpPort": smtp.port, "smtpSecurity": "none",
            "fromAddress": "mina@example.test", "toAddresses": ["ops@example.test"], "subjectPrefix": "[MINA]\nBcc: x@example.test"})
        # Fixed bug: it is accepted, then every message of the channel fails with "Internal error: ValueError".
        delivery = self.deliver() if response.status_code == 200 else None
        self.assertEqual(response.status_code, 422, delivery)

    def test_a_title_with_a_line_break_still_reaches_the_mailbox(self):
        smtp = self.stub(StubSmtp)
        channel = self.email(smtp)
        schedule = self.ok(self.client.post("/api/insight/report-schedules", json={"name": "Daily\nusage", "channelIds": [channel["id"]]}))
        self.ok(self.client.post(f"/api/insight/report-schedules/{schedule['id']}/run"))
        self.assertTrue(notifications.drain(10))
        delivery = self.ok(self.client.get("/api/production/notification-deliveries"))[0]
        # Fixed bug: names (reports, rules, changes) may hold line breaks; EmailMessage refuses them in the subject.
        self.assertEqual((delivery["status"], len(smtp.messages)), ("DELIVERED", 1), delivery)

    def test_email_content(self):
        smtp = self.stub(StubSmtp)
        self.email(smtp)
        self.assertEqual(self.deliver(severity="critical", text="line one", fields={"Plane": "remote", "Empty": None})["status"], "DELIVERED")
        message, = smtp.messages
        self.assertIn("Subject: [MINA] [CRITICAL] Queue is full", message)
        self.assertIn("Plane: remote", message)
        self.assertNotIn("Empty", message)

    def test_a_webhook_signature_covers_the_timestamp_and_body(self):
        http = self.stub(StubHttp)
        self.channel(url=http.url + "/hook", signingSecret="sign-me")
        self.assertEqual(self.deliver()["status"], "DELIVERED")
        request, = http.requests
        expected = hmac.new(b"sign-me", request["headers"]["x-mina-timestamp"].encode() + b"." + request["body"], hashlib.sha256).hexdigest()
        self.assertEqual(request["headers"]["x-mina-signature"], f"sha256={expected}")

    def test_which_answers_are_retried(self):
        for codes, status, attempts in (([500, 200], "DELIVERED", 2), ([429, 408, 200], "DELIVERED", 3), ([400], "FAILED", 1), ([404], "FAILED", 1),
                                        ([302], "FAILED", 1), ([503, 503, 503], "WAITING", 3)):
            with self.subTest(codes=codes):
                http = StubHttp()
                try:
                    http.codes = list(codes)
                    item = self.channel(url=http.url)
                    delivery = self.deliver()
                    self.assertEqual((delivery["status"], delivery["attempts"], len(http.requests)), (status, attempts, attempts))
                    self.ok(self.client.delete(f"{self.PATH}/{item['id']}"))
                finally:
                    http.close()

    def test_an_answer_that_is_not_http_is_retried(self):
        calls = []

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                while self.rfile.readline() not in (b"\r\n", b""):
                    pass
                calls.append(1)
                self.wfile.write(b"SSH-2.0-proxy\r\n\r\n")
        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            self.channel(url=f"http://127.0.0.1:{server.server_address[1]}/")
            delivery = self.deliver()
        finally:
            server.shutdown()
            server.server_close()
        # Fixed bug: http.client.HTTPException (BadStatusLine, IncompleteRead) is no OSError: "Internal error", no retry.
        self.assertEqual((delivery["status"], delivery["attempts"], len(calls)), ("WAITING", 3, 3), delivery)

    def test_a_refused_login_is_not_repeated(self):
        smtp = self.stub(StubSmtp)
        self.email(smtp, smtpUsername="u", smtpPassword="wrong-password")
        with patch.object(smtplib.SMTP, "login", side_effect=smtplib.SMTPAuthenticationError(535, b"no")):
            delivery = self.deliver()
        self.assertEqual((delivery["status"], delivery["attempts"], delivery["error"]), ("FAILED", 1, "SMTP authentication failed"))

    def test_the_delivery_log_is_bounded_and_filtered(self):
        with patch.object(notifications, "DELIVERY_LIMIT", 3):
            for index in range(5):
                notifications.record_delivery({"id": str(index), "channelId": "a" if index % 2 else "b"})
            notifications.record_delivery({"id": "4", "channelId": "b", "status": "DELIVERED"})
        listed = self.ok(self.client.get("/api/production/notification-deliveries"))
        self.assertEqual([(row["id"], row.get("status")) for row in listed], [("4", "DELIVERED"), ("3", None), ("2", None)])
        path = "/api/production/notification-deliveries"
        self.assertEqual([row["id"] for row in self.client.get(path, params={"channelId": "a"}).json()], ["3"])
        self.assertEqual(len(self.client.get(path, params={"limit": -5}).json()), 1)

    def test_a_disabled_or_deleted_channel_receives_nothing(self):
        http = self.stub(StubHttp)
        item = self.channel(url=http.url)
        self.ok(self.client.put(f"{self.PATH}/{item['id']}/subscriptions", json={"events": ["alert"], "enabled": False}))
        self.assertEqual(notifications.notify("alert", "x"), [])
        self.assertEqual(notifications.enabled_ids([item["id"], "gone"]), [])
        self.assertEqual(self.client.put(f"{self.PATH}/{item['id']}/subscriptions", json={"events": ["odd"]}).status_code, 422)
        self.ok(self.client.delete(f"{self.PATH}/{item['id']}"))
        entry = notifications.process({"entry": {"id": "d", "channelId": item["id"]}, "event": {"kind": "alert"}})
        self.assertEqual((entry["status"], entry["error"]), ("FAILED", "Channel was deleted"))
        self.assertEqual(http.requests, [])

    def test_unknown_channels_answer_404(self):
        for method, suffix, body in (("PUT", "", {"name": "x", "type": "webhook"}), ("DELETE", "", None), ("POST", "/test", None),
                                     ("PUT", "/subscriptions", {"events": []})):
            with self.subTest(method=method, suffix=suffix):
                self.assertEqual(self.client.request(method, f"{self.PATH}/none{suffix}", json=body).status_code, 404)


class SandboxTests(InsightTestCase):
    def enable(self, status=200, headers=None, **fields):
        if not any(plane["id"] == "remote" for plane in self.client.get("/api/data-planes").json()):
            self.remote_plane()
        body = {"enabled": True, "dataPlaneId": "remote", "namespace": "playground", **fields}
        response = self.client.put("/api/sandbox-access", json=body, headers=headers or {})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_only_sandbox_paths_skip_the_sign_in(self):
        for path, expected in (("/api/sandbox", True), ("/api/sandbox/deployments", True), ("/api/sandbox-access", False), ("/api/sandboxes", False),
                               ("/api/deployments", False), ("/api", False)):
            with self.subTest(path=path):
                self.assertIs(sandbox_access.covers(path), expected)

    def test_networks(self):
        private = sandbox_access.PRIVATE_NETWORKS
        for address, networks, expected in (("10.1.2.3", private, True), ("::ffff:10.1.2.3", private, True), ("8.8.8.8", private, False),
                                            ("::ffff:8.8.8.8", private, False), ("::1", private, True), ("2001:db8::1", private, False),
                                            (None, private, False), ("name", private, False), ("8.8.8.8", [], True), ("8.8.8.8", ["8.8.8.8"], True)):
            with self.subTest(address=address, networks=len(networks)):
                self.assertIs(sandbox_access.allowed_address(address, networks), expected)

    def test_refusals_before_a_body_is_read(self):
        def request(method="POST", host="10.0.0.1", path="/api/sandbox/deployments", **headers):
            return SimpleNamespace(method=method, client=SimpleNamespace(host=host) if host else None, url=SimpleNamespace(path=path),
                                   headers={key.replace("_", "-"): value for key, value in headers.items()})
        ready = {"x_mina_sandbox": "1", "content_length": "10"}
        self.assertEqual(sandbox_access.refusal(request(**ready)).status_code, 403)  # off by default
        self.assertEqual(sandbox_access.refusal(request("GET", path="/api/sandbox")).status_code, 200)
        self.assertEqual(sandbox_access.refusal(request("GET")).status_code, 403)
        pc.save(sandbox_access.SETTINGS_FILE, {"enabled": True, "dataPlaneId": "remote"})
        for options, status in ((ready, None), ({**ready, "host": "8.8.8.8"}, 403), ({**ready, "host": None}, 403), ({"content_length": "10"}, 403),
                                ({"x_mina_sandbox": "1"}, 411), ({**ready, "content_length": "-1"}, 411), ({**ready, "content_length": "9" * 15}, 413)):
            with self.subTest(options=options):
                answer = sandbox_access.refusal(request(**options))
                self.assertEqual(answer.status_code if answer else None, status)

    def test_settings_are_validated(self):
        for fields, status in (({"dataPlaneId": "none"}, 422), ({"dataPlaneId": "localhost"}, 422), ({"namespace": "../x"}, 422), ({"namespace": "prod"}, 422),
                               ({"namespace": "team-qa-1"}, 422), ({"allowedNetworks": ["10.0.0.0/33"]}, 422), ({"maxInstances": 0}, 422),
                               ({"teamId": "none"}, 404), ({"namespace": "product"}, 200)):
            with self.subTest(fields=fields):
                self.enable(status, **fields)

    def test_only_the_technology_team_changes_or_reads_the_settings(self):
        manager, _ = self.team()
        self.enable(403, headers=manager)
        self.assertEqual(self.client.get("/api/sandbox-access", headers=manager).status_code, 403)
        self.assertFalse(sandbox_access.settings()["enabled"])

    def test_without_a_credential_only_sandbox_deployments_are_visible(self):
        self.enable()
        self.deployment("private", "orders")
        anonymous = quiet_client(**{"X-Admin-Key": ""})
        self.assertEqual(anonymous.get("/api/sandbox/deployments").json(), [])
        self.assertEqual(anonymous.get("/api/sandbox/deployments/private").status_code, 404)
        self.assertIn(anonymous.get("/api/deployments").status_code, (401, 403))

    def test_a_package_for_another_environment_is_refused_and_not_stored(self):
        self.enable()
        files = {"file": ("orders.mpkg", archive("7.0.0"), "application/zip")}
        response = self.client.post("/api/sandbox/deployments", files=files, headers={"X-MINA-Sandbox": "1"})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.client.get("/api/packages").json(), [])
        self.assertEqual(self.client.post("/api/sandbox/deployments", files=files).status_code, 403)

    def test_bad_options_do_not_echo_secrets(self):
        self.enable()
        for options in ('{"secrets": {"A": "s3cret-x"}, "instances": 0}', '{"secrets": "s3cret-x"}', "s3cret-x", "[]"):
            with self.subTest(options=options):
                response = quiet_client(**{"X-MINA-Sandbox": "1"}).post("/api/sandbox/deployments", data={"options": options},
                                                                        files={"file": ("o.mpkg", b"x", "application/zip")})
                self.assertEqual(response.status_code, 422, response.text)
                self.assertNotIn("s3cret-x", response.text)


if __name__ == "__main__":
    unittest.main()
