"""r30: Control Plane state over restarts, renames and a full disk.

* Renaming a status page component restarted its uptime history and detached its notices.
* A scheduled report interrupted by a stop of the Control Plane was left out until the next run.
* Scheduled backups counted from the start of the process: with a restart every day a daily one was never made.
* A failed backup left its temporary file; a restore on a full disk replaced only some of the files.
* The documented "backup" notification was never sent.
"""
import errno
import io
import os
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from administrator.app import cp_backup, insight_reports, notifications, status_pages
from administrator.app import prod_common as pc
from administrator.tests.test_r17_reliability import ReliabilityTestCase


class RenamedComponent(ReliabilityTestCase):
    URL = "/api/reliability/status-pages"

    def setUp(self):
        super().setUp()
        self.plane()
        for name in ("orders", "billing"):
            self.upload(name)
            self.deploy(name)

    def update(self, page, components):
        return self.ok(self.client.put(f"{self.URL}/{page['id']}", json={
            "name": "Shop", "environment": "dev", "components": [{"name": name, "applications": apps} for name, apps in components]}))

    def history(self, page):
        view = self.ok(self.client.get(f"{self.URL}/{page['id']}"))
        return {value["name"]: value["uptimePercent"] for value in view["components"]}, view

    def test_history_and_notices_follow_the_new_name(self):
        page = self.ok(self.client.post(self.URL, json={"name": "Shop", "environment": "dev", "components": [
            {"name": "Intake", "applications": ["orders"]}, {"name": "Billing", "applications": ["billing"]}]}))
        status_pages.sample()
        self.ok(self.client.post(f"{self.URL}/{page['id']}/notices", json={"title": "Slow", "impact": "major", "components": ["Intake"]}))
        self.update(page, [("Billing", ["billing"]), ("Order intake", ["orders"])])
        history, view = self.history(page)
        self.assertEqual(history, {"Billing": 100.0, "Order intake": 100.0})
        self.assertEqual(view["components"][1]["status"], "partial-outage", "the open notice still applies")
        status_pages.sample()
        self.assertEqual(set(status_pages.uptime()[page["id"]]), {"Billing", "Order intake"})

    def test_another_application_does_not_inherit_the_history(self):
        page = self.ok(self.client.post(self.URL, json={"name": "Shop", "environment": "dev", "components": [
            {"name": "Intake", "applications": ["orders"]}]}))
        status_pages.sample()
        self.update(page, [("Billing", ["billing"])])
        self.assertEqual(self.history(page)[0], {"Billing": None})

    def test_naming_an_automatic_component_keeps_its_history(self):
        page = self.ok(self.client.post(self.URL, json={"name": "Shop", "environment": "dev"}))
        status_pages.sample()
        automatic = self.history(page)[0]
        self.assertEqual(set(automatic.values()), {100.0})
        name = next(value for value in automatic if value.lower() == "orders")
        self.update(page, [("Order intake", [name])])
        self.assertEqual(self.history(page)[0], {"Order intake": 100.0})


class InterruptedReport(ReliabilityTestCase):
    DUE = datetime(2026, 12, 20, 6, 0, 5, tzinfo=timezone.utc)

    def setUp(self):
        super().setUp()
        pc.save(insight_reports.SCHEDULES_FILE, [{"id": "daily", "name": "Daily", "hourUtc": 6, "technology": True, "enabled": True,
                                                  "nextRunAt": "2026-12-20T06:00:00+00:00"}])

    def killed(self, now, after=False):
        """The process ends inside generate(): nothing after it runs."""
        original = insight_reports.generate

        def generate(*args, **kwargs):
            if after:
                original(*args, **kwargs)
            raise SystemExit
        with patch.object(insight_reports, "generate", generate), self.assertRaises(SystemExit):
            insight_reports.tick(now)

    def schedule(self):
        return insight_reports.schedules()[0]

    def test_the_report_is_made_after_the_restart_for_its_original_period(self):
        self.killed(self.DUE)
        self.assertEqual(insight_reports.tick(self.DUE + timedelta(hours=3)), 1)
        reports = insight_reports.stored_reports()
        self.assertEqual([value["until"] for value in reports], ["2026-12-20T06:00:00+00:00"])
        self.assertEqual((self.schedule()["lastStatus"], self.schedule()["nextRunAt"]), ("GENERATED", "2026-12-21T06:00:00+00:00"))
        self.assertNotIn("running", self.schedule())
        self.assertEqual(insight_reports.tick(self.DUE + timedelta(hours=4)), 0)

    def test_a_report_that_was_stored_already_is_not_made_twice(self):
        self.killed(self.DUE, after=True)
        self.assertEqual(insight_reports.tick(self.DUE + timedelta(hours=1)), 0)
        self.assertEqual(len(insight_reports.stored_reports()), 1)
        self.assertNotIn("running", self.schedule())

    def test_a_report_that_ends_the_process_every_time_is_given_up(self):
        for hour in range(insight_reports.MAX_ATTEMPTS):
            self.killed(self.DUE + timedelta(hours=hour))
        self.assertEqual(insight_reports.tick(self.DUE + timedelta(hours=4)), 0)
        self.assertEqual(self.schedule()["lastStatus"], "FAILED")
        self.assertIn("stopped 3 times", self.schedule()["lastError"])
        self.assertEqual(insight_reports.tick(self.DUE + timedelta(days=1)), 1)


class Backups(ReliabilityTestCase):
    def test_the_next_backup_counts_from_the_newest_one(self):
        hour = 3600
        directory = cp_backup.backups_dir()
        self.assertLessEqual(cp_backup.first_delay(24 * hour), 60)  # none yet
        directory.mkdir(parents=True, exist_ok=True)

        def newest(hours):
            for path in directory.iterdir():
                path.unlink()
            stamp = (pc.utcnow() - timedelta(hours=hours)).strftime("%Y%m%dT%H%M%S%fZ")
            (directory / f"control-plane-{stamp}-scheduled.zip").write_bytes(b"")
            (directory / f"control-plane-{pc.utcnow().strftime('%Y%m%dT%H%M%S%fZ')}-manual.zip").write_bytes(b"")
            return cp_backup.first_delay(24 * hour)
        self.assertAlmostEqual(newest(20), 4 * hour, delta=30)
        self.assertEqual(newest(30), 60)
        self.assertEqual(newest(-50), 24 * hour)  # the clock was set back

    def test_a_failed_backup_leaves_no_temporary_file_and_is_told_once(self):
        directory = cp_backup.backups_dir()
        directory.mkdir(parents=True, exist_ok=True)
        old = directory / ".control-plane-20260101T000000000000Z-scheduled.zip.tmp"
        old.write_bytes(b"x")
        os.utime(old, (time.time() - 7200,) * 2)

        def full(destination, *_args):
            Path(destination).write_bytes(b"half")
            raise OSError(errno.ENOSPC, "No space left on device")
        sent = []
        with patch.dict(cp_backup.LOOP, {"lastRun": None}), patch.object(notifications, "notify", lambda *args, **kwargs: sent.append((args, kwargs))):
            with patch.object(cp_backup, "write_backup", full), self.assertLogs(cp_backup.LOG, "ERROR"):
                self.assertFalse(cp_backup.scheduled_backup())
                self.assertFalse(cp_backup.scheduled_backup())
            self.assertEqual(list(directory.iterdir()), [])
            self.assertTrue(cp_backup.scheduled_backup())
        self.assertEqual([(args[0], kwargs.get("severity", "info")) for args, kwargs in sent], [("backup", "critical"), ("backup", "info")])
        self.assertIn("No space left", sent[0][1]["text"])

    def test_a_restore_on_a_full_disk_changes_nothing(self):
        pc.save("a.json", {"v": "old"})
        pc.save("b.json", {"v": "old"})
        buffer = io.BytesIO()
        cp_backup.write_backup(buffer, False, "test")
        pc.save("a.json", {"v": "new"})
        pc.save("b.json", {"v": "new"})
        original, count = Path.write_bytes, [0]

        def write(path, data):
            if path.name == ".b.json.restore":
                original(path, data[:3])
                raise OSError(errno.ENOSPC, "No space left on device")
            count[0] += 1
            return original(path, data)
        with patch.object(Path, "write_bytes", write):
            response = self.client.post("/api/production/backups/restore?dryRun=false", files={"file": ("b.zip", buffer.getvalue(), "application/zip")})
        self.assertGreater(count[0], 0)
        self.assertEqual(response.status_code, 507, response.text)
        self.assertIn("nothing was restored", response.text)
        self.assertEqual((pc.load("a.json", {})["v"], pc.load("b.json", {})["v"]), ("new", "new"))
        self.assertEqual(list(pc.core().DATA_DIR.rglob("*.restore")), [])
        self.ok(self.client.post("/api/production/backups/restore?dryRun=false", files={"file": ("b.zip", buffer.getvalue(), "application/zip")}))
        self.assertEqual((pc.load("a.json", {})["v"], pc.load("b.json", {})["v"]), ("old", "old"))


if __name__ == "__main__":
    unittest.main()
