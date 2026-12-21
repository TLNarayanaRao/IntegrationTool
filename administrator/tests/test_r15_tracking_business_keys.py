"""Business-key (tracked field) index and search of the Insight hub execution explorer.

Workers write a job's tracked fields on its lifecycle log entry; the timing
collectors ship them as ``tracked`` events; the Control Plane stores them next
to the activity timings and searches them with ``/api/insight/executions?key=&value=``.
State lives in a temporary data folder (see test_r12_observe_insight).
"""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from administrator.app import activity_metric_wire, activity_metrics, business_key_wire, failed_jobs, insight_business_keys, main
from administrator.tests.test_r12_observe_insight import InsightTestCase, now_iso

CARD = "4111111111111111"
CARD_HASH = hashlib.sha256(CARD.encode()).hexdigest()


def lifecycle(correlation, fields, *, level="INFO", time=None, task="orders"):
    return {"time": time or now_iso(-120), "level": level, "kind": "lifecycle", "message": f"Job {'completed' if level == 'INFO' else 'failed'}: Orders in 9.000 ms",
            "correlationId": correlation, "runId": correlation, "durationMs": 9.0, "taskId": task, "trackedFields": fields}


ORDER_FIELDS = [{"name": "orderNumber", "value": "SO-1001"}, {"name": "customerId", "value": "C-77"},
                {"name": "card", "value": "…1111", "masked": True, "hash": CARD_HASH}]


class WireTests(unittest.TestCase):
    def test_lifecycle_entries_become_bounded_tracked_events(self):
        event = business_key_wire.tracked(lifecycle("order-1", ORDER_FIELDS))
        self.assertEqual(event["kind"], "tracked")
        self.assertEqual(event["correlationId"], "order-1")
        self.assertFalse(event["failed"])
        self.assertEqual([field["name"] for field in event["fields"]], ["orderNumber", "customerId", "card"])
        self.assertTrue(business_key_wire.tracked(lifecycle("order-1", ORDER_FIELDS, level="ERROR"))["failed"])
        # Re-validating a tracked event (agent upload) gives the same event.
        self.assertEqual(business_key_wire.tracked(event), event)
        for entry in ({"kind": "activity", "trackedFields": ORDER_FIELDS}, lifecycle("", ORDER_FIELDS), lifecycle("c", []),
                      {**lifecycle("c", ORDER_FIELDS), "time": "not a time"}, {**lifecycle("c", ORDER_FIELDS), "time": "2026-01-01T00:00:00"},
                      "text", None):
            self.assertIsNone(business_key_wire.tracked(entry))

    def test_untrusted_fields_are_cleaned(self):
        fields = business_key_wire.clean_fields([
            {"name": "ok", "value": "x" * 500}, {"name": "bad name", "value": "1"}, {"name": "OK", "value": "duplicate"},
            {"name": "flag", "value": True}, {"name": "nested", "value": {"a": 1}}, {"name": "number", "value": 42},
            {"name": "masked", "value": CARD, "masked": True, "hash": CARD_HASH},  # an agent leaking the full value
            {"name": "noHash", "value": "…1234", "masked": True}, {"name": "empty", "value": "  "}, "junk"])
        by_name = {field["name"]: field for field in fields}
        self.assertEqual(set(by_name), {"ok", "number", "masked"})
        self.assertEqual(len(by_name["ok"]["value"]), business_key_wire.MAX_VALUE_CHARS)
        self.assertEqual(by_name["number"]["value"], "42")
        self.assertEqual(by_name["masked"]["value"], "11111")  # never more than the last five characters
        many = business_key_wire.clean_fields([{"name": f"f{i}", "value": "v"} for i in range(50)])
        self.assertEqual(len(many), business_key_wire.MAX_FIELDS)

    def test_read_batch_ships_tracked_events_that_older_control_planes_ignore(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder, "w.log")
            activity = {"time": now_iso(-130), "level": "INFO", "kind": "activity", "activityId": "send", "taskId": "orders",
                        "correlationId": "order-1", "durationMs": 4.0}
            log.write_text("\n".join([json.dumps(activity), "2026-01-01 INFO " + json.dumps(lifecycle("order-1", ORDER_FIELDS)),
                                      json.dumps({"kind": "lifecycle", "message": "Job started", "time": now_iso()})]) + "\n", encoding="utf-8")
            batch = activity_metric_wire.read_batch(log, "w-1", {})
        self.assertEqual([event["kind"] for event in batch["events"]], ["activity", "tracked"])
        # The ingest of a Control Plane that predates tracked fields keeps only timings.
        self.assertEqual([event for item in batch["events"] if (event := activity_metric_wire.timing(item))], batch["events"][:1])
        self.assertNotIn(CARD, json.dumps(batch))


class BusinessKeyTests(InsightTestCase):
    def setUp(self):
        super().setUp()
        self.package("orders")
        self.item = self.deployment("dep-a", "orders")
        self.timings("dep-a", [(now_iso(-300), "orders", "receive", "order-1", 0, 4.0), (now_iso(-200), "orders", "receive", "order-2", 1, 5.0),
                               (now_iso(-100), "orders", "receive", "order-3", 0, 6.0)])
        self.ingest("dep-a", [lifecycle("order-1", ORDER_FIELDS, time=now_iso(-299)),
                              lifecycle("order-2", [{"name": "orderNumber", "value": "SO-1002"}, {"name": "customerId", "value": "C-77"}],
                                        level="ERROR", time=now_iso(-199)),
                              lifecycle("order-3", [{"name": "orderNumber", "value": "XO-9"}], time=now_iso(-99))])

    def ingest(self, deployment, entries, source="s1"):
        events = [event for entry in entries if (event := business_key_wire.tracked(entry))]
        path = main.metrics_path()
        start = activity_metrics.offsets(path, deployment).get(source, 0)
        return activity_metrics.ingest(path, deployment, {"source": source, "instance": "i-1", "start": start, "end": start + 100, "events": events})

    def search(self, headers=None, **params):
        return self.ok(self.client.get("/api/insight/executions", params=params, headers=headers or {}))

    def ids(self, result):
        return [row["correlationId"] for row in result["items"]]

    def test_search_by_key_and_value(self):
        self.assertEqual(self.ids(self.search(key="orderNumber", value="SO-1001")), ["order-1"])
        self.assertEqual(self.ids(self.search(key="ORDERNUMBER", value="so-1001")), ["order-1"])  # case-insensitive
        self.assertEqual(self.ids(self.search(value="C-77")), ["order-2", "order-1"])  # any field
        self.assertEqual(self.ids(self.search(key="orderNumber", value="SO-*")), ["order-2", "order-1"])  # prefix
        self.assertEqual(self.ids(self.search(key="orderNumber")), ["order-3", "order-2", "order-1"])
        self.assertEqual(self.ids(self.search(key="customerId", value="C-77", status="failed")), ["order-2"])
        self.assertEqual(self.ids(self.search(key="customerId", value="C-77", correlationId="order-1")), ["order-1"])
        self.assertEqual(self.search(key="orderNumber", value="SO-404")["total"], 0)
        self.assertEqual(self.search(key="unknown", value="SO-1001")["total"], 0)
        everything = self.search()
        self.assertEqual(everything["total"], 3)  # without a business key the search is unchanged

    def test_masked_values_match_only_the_exact_value_and_never_leak(self):
        self.assertEqual(self.ids(self.search(key="card", value=CARD)), ["order-1"])
        self.assertEqual(self.search(key="card", value="…1111")["total"], 0)
        self.assertEqual(self.search(key="card", value="4111*")["total"], 0)
        row = self.search(key="card", value=CARD)["items"][0]
        card = next(field for field in row["trackedFields"] if field["name"] == "card")
        self.assertEqual(card, {"name": "card", "value": "…1111", "masked": True, "taskId": "orders", "time": card["time"]})
        detail = self.ok(self.client.get("/api/insight/executions/dep-a?correlationId=order-1"))
        self.assertEqual([field["name"] for field in detail["trackedFields"]], ["card", "customerId", "orderNumber"])
        for text in (json.dumps(row), json.dumps(detail)):
            self.assertNotIn(CARD, text)
            self.assertNotIn(CARD_HASH, text)

    def test_results_and_detail_carry_the_fields(self):
        rows = {row["correlationId"]: row for row in self.search()["items"]}
        self.assertEqual([(field["name"], field["value"]) for field in rows["order-3"]["trackedFields"]], [("orderNumber", "XO-9")])
        detail = self.ok(self.client.get("/api/insight/executions/dep-a?correlationId=order-2"))
        self.assertEqual({field["name"]: field["value"] for field in detail["trackedFields"]}, {"orderNumber": "SO-1002", "customerId": "C-77"})

    def test_invalid_terms_are_rejected(self):
        self.assertEqual(self.client.get("/api/insight/executions", params={"key": "k" * 65}).status_code, 422)
        self.assertEqual(self.client.get("/api/insight/executions", params={"value": "v" * 300}).status_code, 422)
        self.assertEqual(self.client.get("/api/insight/executions", params={"value": "*"}).status_code, 422)
        self.assertEqual(self.search(value="50%_\\")["total"], 0)  # LIKE wildcards are literal

    def test_team_scope(self):
        manager, viewer = self.team()
        self.assertEqual(self.search(headers=manager, key="orderNumber", value="SO-1001")["total"], 0)
        self.assertEqual(self.search(headers=viewer, value="C-77")["total"], 0)
        self.assertEqual(self.client.get("/api/insight/executions/dep-a?correlationId=order-1", headers=manager).status_code, 404)

    def test_ingest_respects_collection_intervals_and_untrusted_events(self):
        path = main.metrics_path()
        activity_metrics.set_enabled(path, "dep-a", False, now_iso(-50))
        self.ingest("dep-a", [lifecycle("late", [{"name": "orderNumber", "value": "SO-LATE"}], time=now_iso(-10))], source="s2")
        self.assertEqual(self.search(value="SO-LATE")["total"], 0)  # collected after timing was switched off
        start = activity_metrics.offsets(path, "dep-a")["s1"]
        forged = [{"kind": "tracked", "time": "garbage", "correlationId": "x", "fields": [{"name": "a", "value": "b"}]},
                  {"kind": "tracked", "time": now_iso(-150), "correlationId": "", "fields": [{"name": "a", "value": "b"}]},
                  {"kind": "tracked", "time": now_iso(-150), "correlationId": "forged", "fields": [{"name": "bad name!", "value": "b"}]},
                  {"kind": "tracked", "time": now_iso(-150), "correlationId": "ok-1", "taskId": "orders",
                   "fields": [{"name": "orderNumber", "value": "SO-OK"}]}]
        activity_metrics.ingest(path, "dep-a", {"source": "s1", "instance": "i-1", "start": start, "end": start + 10, "events": forged})
        rows = activity_metrics_rows(path)
        self.assertEqual({row[1] for row in rows}, {"order-1", "order-2", "order-3", "ok-1"})

    def test_failed_job_records_are_searchable_without_timings(self):
        failed_jobs.ingest(self.item, [{"id": "job-9", "taskId": "orders", "correlationId": "order-9", "failedAt": now_iso(-20),
                                        "fault": {"message": "E1"}, "trackedFields": [{"name": "invoiceNumber", "value": "INV-7"},
                                        {"name": "card", "value": "…2222", "masked": True, "hash": hashlib.sha256(b"5555444433332222").hexdigest()}]}])
        self.assertEqual(self.ids(self.search(key="invoiceNumber", value="inv-7")), ["order-9"])
        self.assertEqual(self.ids(self.search(key="card", value="5555444433332222")), ["order-9"])
        self.assertEqual(self.ids(self.search(key="invoiceNumber", value="INV*")), ["order-9"])
        row = self.search(key="invoiceNumber", value="INV-7")["items"][0]
        self.assertEqual(row["source"], "failed-job")
        self.assertEqual({field["name"] for field in row["trackedFields"]}, {"invoiceNumber", "card"})
        detail = self.ok(self.client.get("/api/insight/executions/dep-a?correlationId=order-9"))
        self.assertIn("invoiceNumber", {field["name"] for field in detail["trackedFields"]})
        self.assertNotIn("hash", json.dumps(detail))
        stored = failed_jobs.jobs("dep-a")[-1]
        self.assertIn("hash", stored["trackedFields"][1])  # kept server-side for exact search
        self.assertNotIn("hash", json.dumps(failed_jobs.summary_view(stored)))

    def test_prune_and_purge_remove_business_keys(self):
        path = main.metrics_path()
        activity_metrics.prune(path, now_iso(-150))
        self.assertEqual({row[1] for row in activity_metrics_rows(path)}, {"order-3"})
        activity_metrics.purge_deployment(path, "dep-a")
        self.assertEqual(activity_metrics_rows(path), [])

    def test_localhost_workers_are_collected_from_their_logs(self):
        item = self.deployment("loc12345-dep", "orders", plane="localhost")
        activity_metrics.set_enabled(main.metrics_path(), item["id"], True, now_iso(-3600))
        main.LOGS_DIR.mkdir(parents=True, exist_ok=True)
        (main.LOGS_DIR / "loc12345-1.log").write_text("\n".join([
            json.dumps({"time": now_iso(-60), "level": "INFO", "kind": "activity", "activityId": "send", "taskId": "orders",
                        "correlationId": "local-1", "durationMs": 3.0}),
            json.dumps(lifecycle("local-1", [{"name": "orderNumber", "value": "SO-LOCAL"}], time=now_iso(-59)))]) + "\n", encoding="utf-8")
        main.collect_local_activity_metrics()
        self.assertEqual(self.ids(self.search(key="orderNumber", value="SO-LOCAL")), ["local-1"])


def activity_metrics_rows(path):
    with activity_metrics.database(path) as connection:
        return connection.execute("SELECT deployment, correlation, name, value FROM business_keys ORDER BY id").fetchall()


class HelperTests(unittest.TestCase):
    def test_query_terms_and_job_matching(self):
        self.assertIsNone(insight_business_keys.query_terms("", " "))
        self.assertEqual(insight_business_keys.query_terms(" orderNumber ", "SO-1*"), ("orderNumber", "SO-1", True))
        with self.assertRaises(ValueError):
            insight_business_keys.query_terms("", "**")
        job = {"trackedFields": [{"name": "orderNumber", "value": "SO-1"}, {"name": "card", "value": "…1111", "masked": True, "hash": CARD_HASH}]}
        self.assertTrue(insight_business_keys.job_matches(job, ("ordernumber", "so-1", False)))
        self.assertTrue(insight_business_keys.job_matches(job, ("", CARD, False)))
        self.assertFalse(insight_business_keys.job_matches(job, ("card", "4111", True)))
        self.assertTrue(insight_business_keys.job_matches(job, ("card", "", False)))
        self.assertEqual(insight_business_keys.merge([{"taskId": "t", "name": "a", "value": "1"}], [{"name": "A", "value": "1"}, {"name": "b", "value": "2"}]),
                         [{"taskId": "t", "name": "a", "value": "1"}, {"name": "b", "value": "2"}])


if __name__ == "__main__":
    unittest.main()
