"""Emoji and special characters through the Control Plane: failed jobs and their replay, logs and
log search, audit, downloads. Compared exactly, code point by code point."""
import csv
import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from administrator.app import failed_jobs, insight_logs, job_runner, log_files, main
from administrator.tests import test_app_log_rotation as rotation
from administrator.tests import test_cp_feature_runtime_ops as operations

ZWJ, VS16 = "\u200d", "\ufe0f"
EMOJI = [
    "\U0001F339", "\U0001F940", "\U0001F600", "\U0001F62D", "\U0001F979", "\U0001FAE0", "\U0001FAE9",  # roses and faces
    "\u2764", "\u2764" + VS16, "\U0001F494", "\u2764" + VS16 + ZWJ + "\U0001F525",  # hearts
    "\U0001F44D\U0001F3FD", ZWJ.join(["\U0001F468", "\U0001F469", "\U0001F467", "\U0001F466"]), "\U0001F1EE\U0001F1F3",
    "\U0001F3F4" + "".join(chr(0xE0000 + ord(letter)) for letter in "gbeng") + "\U000E007F",
    "1" + VS16 + "\u20E3", "#" + VS16 + "\u20E3", "\u263A", "\u263A" + VS16, "\u260E", "\u2122",
]
OTHER = "e\u0301 \u00e9 \u200fمرحبا\u200e \U00020BB7野 a\u00a0b\u200bc\u2028d\u2029e\u0085f a\ufeffb \u201cx\u201d \u20ac"
TEXT = EMOJI[0] + " " + " ".join(EMOJI) + " " + OTHER + " " + EMOJI[10]
FAMILY = EMOJI[12]


def without_inherited_tests(case):
    """The helpers of another test class, without running its tests again."""
    for name in dir(case.__mro__[1]):
        if name.startswith("test_"):
            setattr(case, name, None)
    return case


@without_inherited_tests
class FailedJobTests(operations.FailedJobReplayTests):
    INPUT = {"text": TEXT, FAMILY + "key" + EMOJI[1]: [EMOJI[10], {"deep": TEXT}], "run": EMOJI[0] * 20000,
             "half": "a\ud83db", "controls": "\x00\x01\x0b\x1a\ufeff\uffff\t\r\n"}

    def jobs_of(self, item):
        return self.ok(self.client.get("/api/runtime-ops/failed-jobs", params={"deploymentId": item["id"]}))["items"]

    def test_a_failed_job_is_stored_shown_and_replayed_with_its_exact_input(self):
        engine = operations.FAKE_ENGINE.replace("{'order': 42, 'marker': 'PAYLOAD-MARKER-123'}", ascii(self.INPUT)) \
            .replace("'Partner endpoint rejected the order'", ascii("Partner said " + TEXT)).replace("'order-42'", ascii("order-" + FAMILY))
        self.assertIn(ascii(FAMILY)[1:-1], engine)
        with patch.object(operations, "FAKE_ENGINE", engine):
            agent_headers = self.remote_plane()
            item = self.deployment()
            agent = self.real_agent(agent_headers)
            self.cycle(agent, until=lambda: len(self.jobs_of(item)) == 1)
            [job] = self.jobs_of(item)
            self.assertEqual(job["correlationId"], "order-" + FAMILY)
            self.assertEqual(job["fault"]["message"], "Partner said " + TEXT)
            found = self.ok(self.client.get("/api/runtime-ops/failed-jobs", params={"deploymentId": item["id"], "q": FAMILY}))
            self.assertEqual(found["total"], 1)
            detail = self.ok(self.client.get(f"/api/runtime-ops/failed-jobs/{item['id']}/{job['id']}"))
            self.assertEqual(detail["input"], self.INPUT)
            reason = "Partner is back " + TEXT.replace("\u2028", "").replace("\u2029", "").replace("\u0085", "")
            self.ok(self.client.post("/api/runtime-ops/failed-jobs/replay", json={"deploymentId": item["id"], "jobIds": [job["id"]], "reason": reason}))
            self.cycle(agent, until=lambda: self.jobs_of(item)[0]["status"] == "REPLAYED")
        runs = [json.loads(line) for line in next(Path(self.agent_root).rglob("runs.log")).read_text(encoding="utf-8").split("\n") if line]
        self.assertEqual(runs[0]["input"], self.INPUT)
        events = [event for event in self.ok(self.client.get("/api/audit")) if event["action"] == "failed-job.replay"]
        self.assertIn(EMOJI[10], events[0]["detail"])
        self.assertIn(FAMILY, events[0]["detail"])
        exported = self.client.get("/api/production/audit-ledger/export?format=csv")
        rows = list(csv.reader(io.StringIO(exported.content.decode("utf-8"), newline="")))
        self.assertTrue(any(FAMILY in value for row in rows for value in row))
        self.assertTrue(self.ok(self.client.get("/api/production/audit-ledger/verify"))["valid"])

    def test_half_an_emoji_in_a_message_is_shown_not_dropped(self):
        item = {"id": "d", "application": "Orders"}
        raw = {"id": "job-1", "taskId": "orders", "inputEncoding": "json", "input": {"a": "x\ud83d"}, "fault": {"message": "bad \ud83d \U0001F339"}}
        with patch.object(failed_jobs.oc, "seal", side_effect=json.dumps), patch.object(failed_jobs.pc, "plane_of", return_value="p"):
            job = failed_jobs.normalize(raw, item, {})
        self.assertEqual(job["fault"]["message"], "bad \\ud83d \U0001F339")
        self.assertEqual(json.loads(job["sealedInput"]), {"a": "x\ud83d"})


@without_inherited_tests
class LogTests(rotation.LoggingApiTests):
    def test_logs_and_search(self):
        item = self.deploy()
        self.ok(self.client.post(f"/api/deployments/{item['id']}/start"))
        log = Path(self.stored(item["id"])["instances"][0]["log"])
        record = {"level": "ERROR", "message": TEXT, "time": "2026-12-01T00:00:02Z", "correlationId": FAMILY}
        with log.open("ab") as stream:
            stream.write(json.dumps(record, ensure_ascii=False).encode("utf-8") + b"\n" + "library caf\u00e9 5 \u20ac\n".encode("cp1252"))
        lines = [line for group in self.ok(self.client.get(f"/api/deployments/{item['id']}/logs")) for line in group["lines"]]
        self.assertTrue(any(TEXT in line for line in lines))
        self.assertTrue(any("library caf\\xe9 5 \\x80" in line for line in lines), lines[-2:])
        for query in (EMOJI[0], FAMILY, EMOJI[14], EMOJI[15], "\u0645\u0631\u062d\u0628\u0627"):
            found = self.ok(self.client.get("/api/insight/logs", params={"q": query, "deploymentId": item["id"]}))
            self.assertIn(TEXT, [entry["message"] for entry in found["entries"]], ascii(query))
        found = self.ok(self.client.get("/api/insight/logs", params={"correlationId": FAMILY, "deploymentId": item["id"]}))
        self.assertEqual([entry["message"] for entry in found["entries"]], [TEXT])
        exported = self.client.get("/api/insight/logs/export", params={"format": "ndjson", "q": FAMILY})
        self.assertIn(TEXT, [json.loads(line)["message"] for line in exported.content.decode("utf-8").split("\n") if line])


class RunnerTests(unittest.TestCase):
    def test_the_report_is_found_between_unicode_line_separators(self):
        report = json.dumps({"status": "completed", "correlationId": FAMILY, "output": {"text": TEXT}}, ensure_ascii=False)
        status, result = job_runner.interpret(0, "started\r\n" + report + "\r\n", "first " + TEXT + "\nsecond\n")
        self.assertEqual((status, result["correlationId"]), ("SUCCEEDED", FAMILY))
        self.assertEqual(json.loads(result["outputPreview"]), {"text": TEXT})
        self.assertEqual(result["stderrTail"], "first " + TEXT + "\nsecond")


if __name__ == "__main__":
    unittest.main()
