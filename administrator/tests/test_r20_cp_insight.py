"""Insight hub, capacity and failed jobs: search, time windows, redaction, reports and retention.

State lives in a temporary data folder (see test_r12_observe_insight); nothing leaves the machine.
"""
import csv
import io
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from administrator.app import (activity_metrics, business_key_wire, capacity, failed_jobs, insight_business_keys, insight_logs,
                               insight_reports, insight_topology, main, observability_hub)
from administrator.app import prod_common as pc
from administrator.tests.test_r12_observe_insight import InsightTestCase, now_iso
from administrator.tests.test_r20_cp_governance import quiet_client

UTC = timezone.utc


def job(identifier, correlation=None, *, failed_at=None, task="orders", **fields):
    return {"id": identifier, "taskId": task, "correlationId": correlation or identifier, "failedAt": failed_at or now_iso(-60),
            "fault": {"message": "Partner rejected", "faultCode": "E42"}, "inputEncoding": "json", "input": {"n": 1}, **fields}


class ExecutionTests(InsightTestCase):
    def setUp(self):
        super().setUp()
        self.package("orders")
        self.item = self.deployment("dep-a", "orders")

    def search(self, **query):
        return self.ok(self.client.get("/api/insight/executions", params=query))

    def found(self, **query):
        return [row["correlationId"] for row in self.search(**query)["items"]]

    def test_status_time_and_text_filters(self):
        self.timings("dep-a", [(now_iso(-300), "orders", "receive", "a-1", 0, 4), (now_iso(-299), "orders", "send", "a-1", 1, 6),
                               (now_iso(-200), "orders", "receive", "a_2", 0, 5), (now_iso(-100), "billing", "receive", "b-3", 0, 5),
                               (now_iso(-90), "orders", "receive", "", 1, 5)])
        cases = (({}, ["b-3", "a_2", "a-1"]), ({"status": "failed"}, ["a-1"]), ({"status": "succeeded"}, ["b-3", "a_2"]),
                 ({"correlationId": "a"}, ["a_2", "a-1"]), ({"correlationId": "a_"}, ["a_2"]), ({"correlationId": "%"}, []),
                 ({"taskId": "billing"}, ["b-3"]), ({"since": now_iso(-150)}, ["b-3"]), ({"until": now_iso(-250)}, ["a-1"]),
                 ({"since": now_iso(-250), "until": now_iso(-150)}, ["a_2"]), ({"application": "none"}, []))
        for query, expected in cases:
            with self.subTest(query=query):
                self.assertEqual(self.found(**query), expected)
        row = self.search(status="failed")["items"][0]
        self.assertEqual((row["activityCount"], row["activityTimeMs"]), (2, 10.0))

    def test_pages_do_not_overlap_or_skip(self):
        self.timings("dep-a", [(now_iso(-1000 + index), "orders", "receive", f"c-{index:02}", 0, 1) for index in range(12)])
        failed_jobs.ingest(self.item, [job(f"f-{index}", failed_at=now_iso(-994.5 + index)) for index in range(4)])
        pages = [self.found(limit=5, offset=offset) for offset in (0, 5, 10, 15, 20)]
        self.assertEqual([len(page) for page in pages], [5, 5, 5, 1, 0])
        merged = [value for page in pages for value in page]
        self.assertEqual(len(set(merged)), 16)
        self.assertEqual(merged, self.found(limit=100))
        self.assertEqual(self.search(limit=5)["total"], 16)

    def test_bad_queries_are_refused(self):
        for query in ({"status": "odd"}, {"since": "yesterday"}, {"until": "2026-01-01T00:00:00"}, {"correlationId": "x" * 251},
                      {"value": "*"}, {"key": "k" * 65}, {"limit": "x"}):
            with self.subTest(query=query):
                self.assertEqual(self.client.get("/api/insight/executions", params=query).status_code, 422)
        self.assertEqual(self.client.get("/api/insight/executions", params={"deploymentId": "none"}).status_code, 404)

    def test_a_captured_failure_makes_the_execution_failed(self):
        self.timings("dep-a", [(now_iso(-300), "orders", "receive", "order-1", 0, 4)])
        failed_jobs.ingest(self.item, [job("job-1", "order-1")])
        detail = self.ok(self.client.get("/api/insight/executions/dep-a", params={"correlationId": "order-1"}))
        self.assertEqual(detail["status"], "FAILED")
        # Fixed bug: with timings that all succeeded the list says SUCCEEDED and status=failed does not find the job.
        self.assertEqual(self.search()["items"][0]["status"], "FAILED")
        self.assertEqual(self.found(status="failed"), ["order-1"])

    def test_status_filters_and_totals_agree_with_captured_failures(self):
        self.timings("dep-a", [(now_iso(-300 + index), "orders", "receive", f"c-{index}", int(index == 0), 4) for index in range(6)])
        failed_jobs.ingest(self.item, [job("job-1", "c-3"), job("job-2", "alone")])
        failed, succeeded = self.search(status="failed"), self.search(status="succeeded")
        self.assertEqual(({row["correlationId"] for row in failed["items"]}, failed["total"]), ({"c-0", "c-3", "alone"}, 3))
        self.assertEqual(([row["correlationId"] for row in succeeded["items"]], succeeded["total"]), (["c-5", "c-4", "c-2", "c-1"], 4))
        self.assertEqual(self.found(status="succeeded", limit=2, offset=2), ["c-2", "c-1"])

    def test_the_newest_failed_jobs_survive_the_row_limit(self):
        failed_jobs.ingest(self.item, [job(f"f-{index}", failed_at=now_iso(-100 + index)) for index in range(5)])
        with patch.object(observability_hub, "MAX_EXECUTION_ROWS", 2):
            # Fixed bug: the list is cut before it is sorted, so the oldest entries stay.
            self.assertEqual(self.found(limit=2), ["f-4", "f-3"])

    def test_failure_times_with_an_offset_sort_by_instant(self):
        india, arizona = timezone(timedelta(hours=5, minutes=30)), timezone(timedelta(hours=-7))
        moment = datetime.now(UTC)
        failed_jobs.ingest(self.item, [job("old", failed_at=(moment - timedelta(hours=3)).astimezone(india).isoformat()),
                                       job("middle", failed_at=(moment - timedelta(hours=2)).isoformat()),
                                       job("new", failed_at=(moment - timedelta(hours=1)).astimezone(arizona).isoformat())])
        # Fixed bug: agent-supplied times are compared as text (MINA's own engine writes UTC, other senders may not).
        self.assertEqual(self.found(), ["new", "middle", "old"])

    def test_business_key_search_inside_an_older_window(self):
        self.timings("dep-a", [(now_iso(-3600), "orders", "receive", "early", 0, 4), (now_iso(-60), "orders", "receive", "late", 0, 4)])
        with activity_metrics.database(main.metrics_path()) as connection:
            for correlation, offset in (("early", -3600), ("late", -60)):
                insight_business_keys.insert(connection, "dep-a", "i-1", [{
                    "kind": "tracked", "time": now_iso(offset), "taskId": "orders", "correlationId": correlation,
                    "fields": [{"name": "customer", "value": "C-1"}]}])
        self.assertEqual(self.found(key="customer", value="c-1"), ["late", "early"])
        with patch.object(insight_business_keys, "MAX_MATCHES", 1):
            # Fixed bug: the match limit is applied without the time range, so newer matches push older ones out.
            self.assertEqual(self.found(key="customer", value="C-1", until=now_iso(-1800)), ["early"])

    def test_other_teams_executions_are_invisible(self):
        manager, viewer = self.team()
        self.timings("dep-a", [(now_iso(-300), "orders", "receive", "order-1", 0, 4)])
        failed_jobs.ingest(self.item, [job("job-1")])
        for headers in (manager, viewer):
            self.assertEqual(self.client.get("/api/insight/executions", headers=headers).json()["total"], 0)
            for path in ("executions/dep-a?correlationId=order-1", "executions?deploymentId=dep-a", "logs?deploymentId=dep-a",
                         "dashboard?deploymentId=dep-a", "endpoints?deploymentId=dep-a", "reports/usage?deploymentId=dep-a"):
                with self.subTest(path=path):
                    self.assertEqual(self.client.get(f"/api/insight/{path}", headers=headers).status_code, 404)

    def test_overview_counts_only_the_teams_endpoints(self):
        manager, _ = self.team()
        with patch.object(insight_topology, "load_checks", return_value={"foreign": {"last": {"status": "DOWN"}}}):
            self.assertEqual(self.client.get("/api/insight/overview").json()["endpointsDown"], 1)
            # Fixed bug: a team without any endpoint sees the number of down endpoints of all teams.
            self.assertEqual(self.client.get("/api/insight/overview", headers=manager).json()["endpointsDown"], 0)

    def test_the_dashboard_series_adds_up(self):
        self.timings("dep-a", [(now_iso(-60 * index - 5), "orders", "receive", f"c-{index}", int(index % 4 == 0), float(index)) for index in range(20)])
        data = self.ok(self.client.get("/api/insight/dashboard", params={"window": "1h", "deploymentId": "dep-a"}))
        self.assertEqual((data["totals"]["jobs"], data["totals"]["failed"], data["totals"]["errorRatePercent"]), (20, 5, 25.0))
        self.assertEqual((sum(row["jobs"] for row in data["series"]), sum(row["failed"] for row in data["series"])), (20, 5))
        self.assertEqual((data["totals"]["p50Ms"], data["totals"]["p95Ms"]), (9.0, 18.0))
        self.assertEqual(data["tasks"][0]["jobs"], 20)
        self.assertEqual(self.client.get("/api/insight/dashboard", params={"window": "2h"}).status_code, 422)


class LogTests(InsightTestCase):
    def test_redaction_table(self):
        cases = (("password=hunter2 next", "hunter2"), ('{"apiKey": "k-123"}', "k-123"), ("Authorization: Bearer abcdef123456", "abcdef123456"),
                 ("client_secret: s3cret;", "s3cret"), ("jdbc://bob:hunter2@db/x", "hunter2"), ("X-Access-Key=AKIA1", "AKIA1"),
                 ("SESSION-COOKIE=abc", "=abc"))
        for text, secret in cases:
            with self.subTest(text=text):
                self.assertNotIn(secret, insight_logs.redact_text(text))
        self.assertEqual(insight_logs.redact_text("order 42 shipped to bob@example.com"), "order 42 shipped to bob@example.com")

    def test_a_quoted_secret_is_masked_to_its_closing_quote(self):
        # Fixed bug: the value pattern stops at the first space, comma or semicolon also inside quotes.
        for text in ('password="correct horse battery"', "secret='hun,ter2'", '{"password": "a;tail2"} broken'):
            with self.subTest(text=text):
                masked = insight_logs.redact_text(text)
                self.assertFalse(any(part in masked for part in ("battery", "ter2", "tail2")), masked)

    def test_a_password_with_an_at_sign_in_a_url_is_masked(self):
        # Fixed bug: the userinfo pattern ends at the first "@", the rest of the password stays readable.
        self.assertNotIn("word9", insight_logs.redact_text("connect amqp://app:p@ss-word9@broker:5672/"))

    def test_the_text_around_a_masked_value_is_kept(self):
        cases = (('{"password": "a\\"b,c", "user": "bob"}', '{"password": "***", "user": "bob"}'), ("pwd='it is' next", "pwd='***' next"),
                 ('token="cut off here', 'token="***'), ('password="" user=bob', 'password="" user=bob'),
                 ('{"m": "{\\"password\\": \\"a b\\", \\"user\\": \\"bob\\"}"}', '{"m": "{\\"password\\": \\"***\\", \\"user\\": \\"bob\\"}"}'),
                 ("https://host:8080/a@b", "https://host:8080/a@b"), ("redis://:pw@cache/0", "redis://***@cache/0"),
                 ("password=abc;user=bob", "password=***;user=bob"))
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(insight_logs.redact_text(text), expected)

    def test_structured_values_are_masked_by_key(self):
        masked = insight_logs.redact_value({"password": "a", "nested": [{"token": 5, "name": "ok"}], "secret": "", "note": "pwd=abc"})
        self.assertEqual(masked, {"password": "***", "nested": [{"token": "***", "name": "ok"}], "secret": "", "note": "pwd=***"})
        deep = current = {}
        for _ in range(20):
            current["x"] = current = {}
        current["password"] = "leak"
        self.assertNotIn("leak", json.dumps(insight_logs.redact_value(deep)))

    def test_one_line_with_an_impossible_time_does_not_break_the_search(self):
        self.deployment("dep-a", "orders", log_lines=[json.dumps({"time": now_iso(-5), "level": "INFO", "message": "fine"}),
                                                      json.dumps({"time": "0001-01-01T00:00:00+05:00", "message": "odd"})])
        # Fixed bug: insight_logs._time catches ValueError only; astimezone raises OverflowError.
        response = quiet_client().get("/api/insight/logs")
        self.assertEqual(response.status_code, 200, response.text)

    def test_tracked_events_with_an_impossible_time_are_ignored(self):
        # Fixed bug: business_key_wire._time leaves astimezone outside its try block, one event stops the whole batch.
        event = {"kind": "tracked", "time": "0001-01-01T00:00:00+05:00", "correlationId": "c", "fields": [{"name": "a", "value": "b"}]}
        self.remote_plane()
        key = self.ok(self.client.post("/api/data-planes/remote/agent-key"))["agentKey"]
        self.deployment("dep-a", "orders")
        activity_metrics.set_enabled(main.metrics_path(), "dep-a", True, now_iso(-60))
        response = quiet_client(**{"X-Control-Plane-Key": key}).post(
            "/api/data-planes/remote/agent/deployments/dep-a/activity-metrics",
            json={"source": "s", "instance": "i", "start": 0, "end": 10, "events": [event]})
        self.assertEqual((response.status_code, response.text), (200, '{"offset":10}'))
        self.assertIsNone(business_key_wire.tracked(event))

    def test_level_time_and_text_filters(self):
        lines = [json.dumps({"time": now_iso(-300), "level": "debug", "message": "one", "taskId": "t1"}),
                 json.dumps({"time": now_iso(-200), "level": "WARN", "message": "two", "correlationId": "c-2"}),
                 json.dumps({"time": now_iso(-100), "level": "SEVERE", "message": "three"}), "Traceback line of three"]
        self.deployment("dep-a", "orders", log_lines=lines)
        cases = (({"level": "WARNING"}, 3), ({"level": "error"}, 2), ({"q": "TWO"}, 1), ({"since": now_iso(-250)}, 3),
                 ({"until": now_iso(-250)}, 1), ({"taskId": "t1"}, 1), ({"correlationId": "c-2"}, 1), ({"instanceId": "none"}, 0))
        for query, count in cases:
            with self.subTest(query=query):
                self.assertEqual(self.ok(self.client.get("/api/insight/logs", params=query))["total"], count)
        newest = self.ok(self.client.get("/api/insight/logs", params={"limit": 1}))
        self.assertEqual((len(newest["entries"]), newest["total"], newest["truncated"]), (1, 4, True))
        self.assertIn("Traceback", newest["entries"][0]["raw"])
        self.assertEqual(self.client.get("/api/insight/logs", params={"level": "loud"}).status_code, 422)

    def test_downloads_are_audited_and_oldest_first(self):
        self.deployment("dep-a", "orders", log_lines=[json.dumps({"time": now_iso(offset), "level": "INFO", "message": name})
                                                      for offset, name in ((-20, "first"), (-10, "second"))])
        rows = [json.loads(line) for line in self.client.get("/api/insight/logs/export").text.splitlines()]
        self.assertEqual([row["message"] for row in rows], ["first", "second"])
        self.assertIn("insight.logs.export", self.audit_actions())
        self.assertEqual(self.client.get("/api/insight/logs/export", params={"format": "pdf"}).status_code, 422)

    def test_logs_outside_the_log_folder_are_never_read(self):
        outside = main.DATA_DIR / "outside.log"
        outside.write_text("private\n", encoding="utf-8")
        item = self.deployment("dep-a", "orders")
        for path in (outside, main.LOGS_DIR / ".." / "outside.log"):
            with self.subTest(path=path):
                self.assertEqual(insight_logs.local_sources({**item, "instances": [{"id": "x", "log": str(path)}]}), [])


class BusinessKeyHelperTests(unittest.TestCase):
    def test_terms(self):
        self.assertIsNone(insight_business_keys.query_terms(" ", None))
        self.assertEqual(insight_business_keys.query_terms("Order", " SO-1* "), ("Order", "SO-1", True))
        self.assertEqual(insight_business_keys.query_terms("Order", ""), ("Order", "", False))
        for key, value in (("k", "**"), ("k" * 65, "v"), ("k", "v" * 202)):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                insight_business_keys.query_terms(key, value)

    def test_failed_job_fields_match_like_the_index(self):
        masked = {"name": "card", "value": "1111", "masked": True, "hash": insight_business_keys.digest("4111")}
        record = {"trackedFields": [{"name": "Order", "value": "SO-1"}, masked]}
        cases = (("order", "so-1", False, True), ("order", "so", False, False), ("order", "so", True, True), ("", "SO-1", False, True),
                 ("card", "4111", False, True), ("card", "1111", False, False), ("card", "4", True, False), ("card", "", False, True),
                 ("other", "", False, False))
        for key, value, prefix, expected in cases:
            with self.subTest(key=key, value=value, prefix=prefix):
                self.assertEqual(insight_business_keys.job_matches(record, (key, value, prefix)), expected)


class ReportTests(InsightTestCase):
    def setUp(self):
        super().setUp()
        self.package("orders")
        self.item = self.deployment("dep-a", "orders", application="=Orders")

    def usage(self, client=None, **query):
        return (client or self.client).get("/api/insight/reports/usage", params=query)

    def test_ranges_are_checked(self):
        for query in ({"since": now_iso(), "until": now_iso(-5)}, {"since": now_iso(-93 * 86400), "until": now_iso()}, {"format": "xml"},
                      {"since": "2026-01-01"}):
            with self.subTest(query=query):
                self.assertEqual(self.usage(**query).status_code, 422)

    def test_the_first_day_of_the_calendar_is_refused_not_an_error(self):
        # Fixed bug: "until - 1 day" is computed without catching OverflowError.
        self.assertEqual(self.usage(quiet_client(), until="0001-01-01T00:00:00Z").status_code, 422)

    def test_jobs_outside_the_range_do_not_count(self):
        self.timings("dep-a", [(now_iso(-5400), "orders", "receive", "old", 1, 4), (now_iso(-1800), "orders", "receive", "in", 0, 4),
                               (now_iso(-60), "orders", "receive", "new", 1, 4)])
        row, = self.ok(self.usage(since=now_iso(-3600), until=now_iso(-600)))["deployments"]
        self.assertEqual((row["jobs"], row["failed"], row["successPercent"]), (1, 0, 100.0))

    def test_availability_belongs_to_the_reported_range(self):
        main.write_json(main.deployment_health_store(), {"dep-a": {"history": [
            {"observedAt": now_iso(-10 * 3600), "status": "HEALTHY"}, {"observedAt": now_iso(-2 * 3600), "status": "UNHEALTHY"}]}})
        # Fixed bug: slo.availability always counts to the present, so a past period changes with later outages.
        row, = self.ok(self.usage(since=now_iso(-8 * 3600), until=now_iso(-4 * 3600)))["deployments"]
        self.assertEqual(row["availabilityPercent"], 100.0)

    def test_csv_is_safe_for_spreadsheets(self):
        rows = list(csv.reader(io.StringIO(self.usage(format="csv").text)))
        self.assertEqual(rows[1][0], "Application")
        self.assertEqual(rows[2][0], "'=Orders")
        self.assertEqual(rows[-1][0], "Total")

    def test_stored_reports_are_bounded_with_their_files(self):
        with patch.object(insight_reports, "MAX_STORED", 2):
            entries = [insight_reports.generate({"id": "s", "name": "n", "technology": True}) for _ in range(4)]
        self.assertEqual([value["id"] for value in insight_reports.stored_reports()], [value["id"] for value in entries[-2:]])
        self.assertEqual(len(list(pc.data_path(insight_reports.REPORT_DIR).glob("*.csv"))), 2)
        self.assertEqual(self.client.get(f"/api/insight/reports/{entries[0]['id']}/download").status_code, 404)
        self.assertEqual(self.client.get(f"/api/insight/reports/{entries[-1]['id']}/download").status_code, 200)

    def test_a_due_schedule_runs_once_and_one_failure_does_not_stop_the_others(self):
        past = now_iso(-60)
        pc.save(insight_reports.SCHEDULES_FILE, [{"id": name, "name": name, "hourUtc": 6, "technology": True, "nextRunAt": past,
                                                  "enabled": name != "off"} for name in ("bad", "good", "off")])
        original = insight_reports.generate

        def generate(schedule, **options):
            if schedule["id"] == "bad":
                raise RuntimeError("boom")
            return original(schedule, **options)
        with patch.object(insight_reports, "generate", generate):
            self.assertEqual((insight_reports.tick(), insight_reports.tick()), (2, 0))
        stored = {value["id"]: value for value in insight_reports.schedules()}
        self.assertEqual((stored["bad"]["lastStatus"], stored["good"]["lastStatus"], stored["off"].get("lastStatus")), ("FAILED", "GENERATED", None))
        self.assertGreater(pc.parse_time(stored["bad"]["nextRunAt"]), pc.utcnow())

    def test_next_run_table(self):
        monday = datetime(2026, 6, 1, 6, 0, tzinfo=UTC)
        cases = (({"hourUtc": 6}, monday, monday + timedelta(days=1)), ({"hourUtc": 6}, monday - timedelta(seconds=1), monday),
                 ({"hourUtc": 7}, monday, monday + timedelta(hours=1)),
                 ({"hourUtc": 6, "frequency": "weekly", "weekday": 0}, monday, monday + timedelta(days=7)),
                 ({"hourUtc": 5, "frequency": "weekly", "weekday": 6}, monday, datetime(2026, 6, 7, 5, tzinfo=UTC)))
        for schedule, after, expected in cases:
            with self.subTest(schedule=schedule, after=after):
                self.assertEqual(insight_reports.next_run(schedule, after), expected)

    def test_schedules_of_a_team(self):
        manager, viewer = self.team()
        path = "/api/insight/report-schedules"
        self.assertEqual(self.client.post(path, headers=viewer, json={"name": "x"}).status_code, 403)
        self.assertEqual(self.client.post(path, headers=manager, json={"name": "x", "deploymentIds": ["dep-a"]}).status_code, 404)
        self.assertEqual(self.client.post(path, headers=manager, json={"name": "x", "channelIds": ["c"]}).status_code, 403)
        own = self.ok(self.client.post(path, headers=manager, json={"name": "own"}))
        foreign = self.ok(self.client.post(path, json={"name": "tech"}))
        self.assertEqual([row["name"] for row in self.client.get(path, headers=viewer).json()], ["own"])
        for method, suffix, body in (("PUT", "", {"name": "y"}), ("DELETE", "", None), ("POST", "/run", None)):
            with self.subTest(method=method):
                self.assertEqual(self.client.request(method, f"{path}/{foreign['id']}{suffix}", headers=manager, json=body).status_code, 404)
                self.assertEqual(self.client.request(method, f"{path}/{own['id']}{suffix}", headers=viewer, json=body).status_code, 403)
        report = self.ok(self.client.post(f"{path}/{own['id']}/run", headers=manager))
        self.assertEqual(report["totals"]["deployments"], 0)  # never the Technology Team's deployment
        for body in ({"name": ""}, {"name": "x", "hourUtc": 24}, {"name": "x", "frequency": "hourly"}, {"name": "x", "periodDays": 32}):
            with self.subTest(body=body):
                self.assertEqual(self.client.post(path, json=body).status_code, 422)


class CapacityTests(InsightTestCase):
    def test_jobs_group_by_correlation_and_uncorrelated_rows_count_alone(self):
        self.deployment("dep-a", "orders")
        self.timings("dep-a", [(now_iso(-50), "orders", "a", "c1", 0, 10), (now_iso(-49), "orders", "b", "c1", 1, 30),
                               (now_iso(-48), "orders", "a", "", 0, 5), (now_iso(-47), "orders", "a", "", 0, 5),
                               (now_iso(-5000), "orders", "a", "c0", 1, 5)])
        summary = capacity.summarize(capacity.job_rows(["dep-a"], pc.window_since(3600)))
        self.assertEqual((summary["jobs"], summary["failed"], summary["p99Ms"]), (3, 1, 40.0))
        self.assertEqual(capacity.job_rows([], pc.window_since(60)), [])

    def test_every_job_of_the_window_is_in_the_trend(self):
        since = pc.window_since(3600)
        rows = [("d", (since + timedelta(seconds=second)).isoformat(), 1.0, 0) for second in (0, 149, 150, 1800, 3599)]
        trend = capacity.trend(rows, since, 3600)
        self.assertEqual((len(trend), sum(bucket["jobs"] for bucket in trend), trend[0]["jobs"], trend[-1]["jobs"]), (24, 5, 2, 1))

    def test_host_metrics_are_for_the_technology_team(self):
        manager, _ = self.team()
        self.deployment("dep-a", "orders", "payments")
        own = self.ok(self.client.get("/api/runtime-ops/capacity", headers=manager))
        self.assertEqual([plane["id"] for plane in own["planes"]], ["remote"])
        self.assertFalse(own["hostMetrics"] or "host" in own["planes"][0] or "hostTrend" in own["planes"][0])
        self.assertIn("host", self.ok(self.client.get("/api/runtime-ops/capacity"))["planes"][0])
        self.assertEqual(self.client.get("/api/runtime-ops/capacity", params={"window": "1y"}).status_code, 422)


class FailedJobTests(InsightTestCase):
    def setUp(self):
        super().setUp()
        self.manager, self.viewer = self.team()
        self.package("orders")
        self.package("orders", "payments")
        self.mine, self.theirs = self.deployment("mine", "orders", "payments"), self.deployment("theirs", "orders")
        values = main.read_json(main.DEPLOYMENTS_FILE, [])
        for value in values:
            value["pythonSource"] = {"entrypoint": "application/main.py"}  # runtime commands need a Python archive
        main.write_json(main.DEPLOYMENTS_FILE, values)

    def listed(self, headers=None, **query):
        return self.ok(self.client.get("/api/runtime-ops/failed-jobs", headers=headers or {}, params=query))

    def test_upload_is_idempotent_and_drops_malformed_records(self):
        bad = ["text", None, {"id": 5, "taskId": "t"}, {"id": "../x", "taskId": "t"}, {"id": "no-task"}, {"id": "a" * 81, "taskId": "t"}]
        self.assertEqual(failed_jobs.ingest(self.mine, [job("j1"), job("j1"), *bad]), ["j1", "j1"])
        failed_jobs.ingest(self.mine, [job("j1", fault={"message": "changed"})])
        self.assertEqual([value["fault"]["message"] for value in failed_jobs.jobs("mine")], ["Partner rejected"])

    def test_untrusted_values_are_bounded(self):
        failed_jobs.ingest(self.mine, [job("big", input="x" * (failed_jobs.MAX_INPUT_CHARS + 1)), job("b64", inputEncoding="base64", input={"a": 1}),
                                       job("text", fault="plain", mode="root", durationMs="x", inputLossy="no", starterType="timer"),
                                       job("odd", failed_at="\ud800", inputBytes=float("inf"))])
        values = {value["id"]: value for value in failed_jobs.jobs("mine")}
        for name in ("big", "b64"):
            self.assertEqual((values[name]["inputTruncated"], values[name]["sealedInput"]), (True, None))
        text = values["text"]
        self.assertEqual((text["fault"], text["mode"], text["durationMs"], text["inputLossy"], text["kind"]), ({"message": "plain"}, "task", None, [], "timer"))
        self.assertEqual(self.client.get("/api/runtime-ops/failed-jobs").status_code, 200)

    def test_inputs_are_encrypted_and_viewing_is_audited(self):
        failed_jobs.ingest(self.mine, [job("j1", input={"card": "4111-secret"})])
        stored = "".join(path.read_text(encoding="utf-8") for path in main.DATA_DIR.rglob("mine.json"))
        self.assertIn("j1", stored)
        self.assertNotIn("4111-secret", stored)
        self.assertNotIn("4111-secret", json.dumps(self.listed()))
        view = self.ok(self.client.get("/api/runtime-ops/failed-jobs/mine/j1", headers=self.viewer))
        self.assertEqual((view["input"], view["canReplay"]), ({"card": "4111-secret"}, False))
        self.assertIn("failed-job.view", self.audit_actions())

    def test_open_jobs_outlive_closed_ones_and_the_newest_stay(self):
        with patch.object(failed_jobs, "MAX_PER_DEPLOYMENT", 3):
            failed_jobs.ingest(self.mine, [job("a"), job("b"), job("c")])
            self.ok(self.client.post("/api/runtime-ops/failed-jobs/close", json={"deploymentId": "mine", "jobIds": ["b"], "reason": "known"}))
            failed_jobs.ingest(self.mine, [job("d")])
            self.assertEqual([value["id"] for value in failed_jobs.jobs("mine")], ["a", "c", "d"])
            failed_jobs.ingest(self.mine, [job("e")])
            self.assertEqual([value["id"] for value in failed_jobs.jobs("mine")], ["c", "d", "e"])

    def test_retention_never_drops_a_pending_replay(self):
        failed_jobs.ingest(self.mine, [job("old"), job("queued"), job("fresh")])
        values = failed_jobs.jobs("mine")
        for value in values[:2]:
            value["receivedAt"] = now_iso(-31 * 86400)
        values[1]["status"] = "REPLAY_QUEUED"
        failed_jobs.save_jobs("mine", values)
        self.assertEqual([value["id"] for value in failed_jobs.jobs("mine")], ["queued", "fresh"])

    def test_filters_and_pages(self):
        failed_jobs.ingest(self.mine, [job(f"j{index}", task="orders" if index % 2 else "billing", starterType="http_listener" if index == 0 else "jms")
                                       for index in range(5)])
        self.assertEqual((self.listed(taskId="orders")["total"], self.listed(deadLetter=True)["total"], self.listed(q="E42")["total"]), (2, 4, 5))
        self.assertEqual((self.listed(q="j3")["total"], self.listed(status="open")["total"], self.listed(status="REPLAYED")["total"]), (1, 5, 0))
        page = self.listed(limit=2, offset=4)
        self.assertEqual((page["total"], len(page["items"])), (5, 1))
        self.assertEqual(len(self.listed(limit=0, offset=-3)["items"]), 1)
        self.assertEqual(self.client.get("/api/runtime-ops/failed-jobs", params={"status": "odd"}).status_code, 422)

    def test_teams_and_roles(self):
        failed_jobs.ingest(self.mine, [job("m1")])
        failed_jobs.ingest(self.theirs, [job("t1")])
        self.assertEqual([value["id"] for value in self.listed(self.viewer)["items"]], ["m1"])
        self.assertEqual(self.client.get("/api/runtime-ops/failed-jobs/theirs/t1", headers=self.manager).status_code, 404)
        for action in ("replay", "close"):
            for headers, deployment, jobs, status in ((self.viewer, "mine", ["m1"], 403), (self.manager, "theirs", ["t1"], 404),
                                                      (self.manager, "mine", ["t1"], 404)):
                with self.subTest(action=action, deployment=deployment, status=status):
                    response = self.client.post(f"/api/runtime-ops/failed-jobs/{action}", headers=headers,
                                                json={"deploymentId": deployment, "jobIds": jobs, "reason": "test"})
                    self.assertEqual(response.status_code, status, response.text)

    def test_replay_rules(self):
        failed_jobs.ingest(self.mine, [job("j1"), job("lost", inputEncoding=None), job("j2")])

        def replay(ids, **fields):
            return self.client.post("/api/runtime-ops/failed-jobs/replay", headers=self.manager,
                                    json={"deploymentId": "mine", "jobIds": ids, "reason": "partner is back", **fields})
        first = self.ok(replay(["j1", "lost"]))
        self.assertEqual(([row["jobId"] for row in first["queued"]], [row["id"] for row in first["skipped"]]), (["j1"], ["lost"]))
        self.assertEqual(self.ok(replay(["j1"]))["queued"], [])  # already pending
        self.assertEqual(replay(["j1", "j2"], useEditedInput=True, input={}).status_code, 422)
        self.assertEqual(replay(["j2"], reason="  x ").status_code, 422)
        self.assertEqual(replay([]).status_code, 422)
        self.assertEqual(len(self.ok(replay(["lost"], useEditedInput=True, input={"n": 2}))["queued"]), 1)
        close = {"deploymentId": "mine", "jobIds": ["j2", "j1"], "reason": "not needed"}
        self.assertEqual(self.client.post("/api/runtime-ops/failed-jobs/close", json=close).status_code, 409)
        self.assertEqual({value["id"]: value["status"] for value in failed_jobs.jobs("mine")}["j2"], "NEW")  # all or nothing

    def test_command_results_move_the_job(self):
        failed_jobs.ingest(self.mine, [job("j1")])
        self.ok(self.client.post("/api/runtime-ops/failed-jobs/replay", json={"deploymentId": "mine", "jobIds": ["j1"], "reason": "again"}))
        record = failed_jobs.jobs("mine")[0]
        command = {"id": record["pendingCommandId"], "deploymentId": "mine", "origin": {"kind": "failed-job", "id": "j1"}}
        failed_jobs.on_command({**command, "id": "another", "status": "SUCCEEDED"})
        self.assertEqual(failed_jobs.jobs("mine")[0]["status"], "REPLAY_QUEUED")
        failed_jobs.on_command({**command, "status": "UNKNOWN"})
        self.assertEqual(failed_jobs.jobs("mine")[0]["status"], "REPLAY_FAILED")
        failed_jobs.on_command({**command, "status": "SUCCEEDED", "result": {"lateResult": True}})
        self.assertEqual(failed_jobs.jobs("mine")[0]["status"], "REPLAYED")


if __name__ == "__main__":
    unittest.main()
