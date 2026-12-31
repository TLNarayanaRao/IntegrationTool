"""R23: impact analysis per team, dates at the ends of the calendar, malformed links, package retention for open
changes, exact totals of busy windows, changing SLOs and maintenance windows, final states of change requests, report
schedules, environments in the dependency list, stored on-call schedules and deleting packages."""
import threading
import unittest
from datetime import timedelta
from unittest.mock import patch

from administrator.app import (activity_metrics, capacity, change_requests, insight_reports, main, oncall, package_retention,
                               prod_common as pc, runtime_ops)
from administrator.tests import test_r17_reliability as reliability_tests

app_package = reliability_tests.app_package


class ImpactTests(reliability_tests.ReliabilityTestCase):
    def test_an_endpoint_outage_names_only_the_callers_own_records(self):
        self.plane()
        self.upload("orders")
        theirs = self.deploy("orders")
        headers = self.team()
        self.upload("billing", headers)
        mine = self.deploy("billing", namespace="team-a", headers=headers)
        for item, label in ((theirs, "Zebra"), (mine, "Own")):
            self.incident(item["id"], rule=f"{label} rule")
            self.ok(self.client.post("/api/production/slos", json={"name": f"{label} SLO", "deploymentId": item["id"]}))
            self.ok(self.client.post("/api/production/maintenance-windows", json={
                "name": f"{label} window", "startsAt": pc.utcnow().isoformat(), "endsAt": (pc.utcnow() + timedelta(hours=1)).isoformat(),
                "deploymentIds": [item["id"]]}))
        self.ok(self.client.post("/api/reliability/status-pages", json={
            "name": "Zebra page", "environment": "dev", "teamId": main.TECHNOLOGY_TEAM_ID, "components": [{"name": "Orders", "applications": ["Orders"]}]}))
        body = {"action": "outage", "endpointId": self.endpoint_id()}

        response = self.client.post("/api/reliability/impact", headers=headers, json=body)
        result = self.ok(response)
        self.assertNotIn("Zebra", response.text)
        self.assertNotIn(theirs["id"], response.text)
        self.assertEqual(([value["id"] for value in result["targets"]], result["hiddenTargets"]), ([mine["id"]], 1))
        self.assertEqual(result["sharedEndpoints"][0]["usedByTargets"], [mine["id"]])
        self.assertEqual([value["name"] for value in result["slos"]], ["Own SLO"])
        self.assertEqual([value["ruleName"] for value in result["firingAlerts"]], ["Own rule"])
        self.assertEqual([value["name"] for value in result["maintenanceWindows"]], ["Own window"])

        everything = self.ok(self.client.post("/api/reliability/impact", json=body))
        self.assertEqual((len(everything["targets"]), len(everything["slos"]), len(everything["firingAlerts"])), (2, 2, 2))
        self.assertEqual(everything["risk"], result["risk"])  # the risk still counts every application


class DateTests(reliability_tests.ReliabilityTestCase):
    def test_an_on_call_schedule_cannot_break_the_on_call_page(self):
        url = "/api/reliability/oncall/schedules"
        body = {"name": "Primary", "startsAt": "2027-01-01T08:00:00Z", "shiftHours": 24, "members": [{"name": "Ann"}], "timeZone": "+05:30"}
        for start in ("9999-12-31T23:59:59Z", "0001-01-01T00:00:00Z"):
            with self.subTest(start=start):
                self.assertEqual(self.client.post(url, json={**body, "startsAt": start}).status_code, 422)
        override = {"name": "Bob", "startsAt": "2027-01-01T08:00:00Z", "endsAt": "9999-12-31T23:59:59Z"}
        self.assertEqual(self.client.post(url, json={**body, "overrides": [override]}).status_code, 422)
        self.ok(self.client.post(url, json=body))
        self.assertEqual(len(self.ok(self.client.get("/api/reliability/oncall"))["schedules"]), 1)

    def test_dates_at_the_ends_of_the_calendar_are_refused(self):
        self.plane()
        self.upload("orders")
        item = self.deploy("orders")
        change = {"title": "x", "actions": [{"deploymentId": item["id"], "action": "restart"}]}
        early, late = "0001-01-01T00:00:00Z", "9999-12-31T23:59:59Z"
        for path, body in (("/api/operations/announcements", {"text": "Hello all", "startsAt": late}),
                           ("/api/change-control/plan", {"actions": change["actions"], "scheduledFor": early}),
                           ("/api/change-control/requests", {**change, "scheduledFor": early}),
                           ("/api/production/maintenance-windows", {"name": "x", "startsAt": "9999-12-31T00:00:00Z", "endsAt": late})):
            with self.subTest(path=path):
                response = self.client.post(path, json=body)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertIn("between 2000 and 9000", response.text)

    def test_a_plan_for_a_time_that_has_passed_uses_the_freezes_of_now(self):
        self.plane()
        self.upload("orders")
        item, now = self.deploy("orders"), pc.utcnow()
        self.ok(self.client.post("/api/change-control/freeze-calendar", json={
            "name": "Year end", "kind": "dates", "startsAt": (now - timedelta(minutes=5)).isoformat(), "endsAt": (now + timedelta(days=1)).isoformat()}))
        plan = self.ok(self.client.post("/api/change-control/plan", json={
            "actions": [{"deploymentId": item["id"], "action": "restart"}], "scheduledFor": (now - timedelta(days=1)).isoformat()}))
        self.assertEqual((plan["eligible"], plan["blocked"]), (0, 1))
        self.assertIn("Year end", plan["actions"][0]["problems"][0])


class LinkTests(reliability_tests.ReliabilityTestCase):
    def test_malformed_links_are_refused(self):
        self.plane()
        self.upload("orders")
        item = self.deploy("orders")
        for link in ("http://[", "https://[::1", "javascript:alert(1)", "https://"):
            with self.subTest(link=link):
                known = self.client.post("/api/operations/known-errors", json={"title": "Timeout", "messageContains": "timed out", "fix": "Retry", "link": link})
                self.assertEqual(known.status_code, 422, known.text)
                owner = self.client.put("/api/operations/owners", json={"application": item["application"], "teamId": main.TECHNOLOGY_TEAM_ID, "documentationUrl": link})
                self.assertEqual(owner.status_code, 422, owner.text)
        self.assertTrue(pc.is_web_link("https://wiki.example.test:8443/orders"))


class NameTests(reliability_tests.ReliabilityTestCase):
    def test_names_shown_in_lists_are_more_than_spaces(self):
        self.plane()
        self.upload("orders")
        item = self.deploy("orders")
        for path, field, body in (("/api/production/slos", "name", {"deploymentId": item["id"]}),
                                  ("/api/production/expiry", "name", {"expiresAt": "2030-01-01T00:00:00Z"}),
                                  ("/api/production/alert-rules", "name", {"metric": "cpu-percent"}),
                                  ("/api/change-control/freeze-calendar", "name", {"days": [0]}),
                                  ("/api/operations/recovery/policies", "name", {"deploymentId": item["id"]}),
                                  ("/api/change-control/requests", "title", {"actions": [{"deploymentId": item["id"], "action": "restart"}]})):
            with self.subTest(path=path):
                refused = self.client.post(path, json={**body, field: " \t "})
                self.assertEqual(refused.status_code, 422, refused.text)
                self.assertEqual(self.ok(self.client.post(path, json={**body, field: "  Orders "}))[field], "Orders")


class AgentStatusTests(reliability_tests.ReliabilityTestCase):
    def test_a_damaged_circuit_breaker_value_does_not_refuse_the_whole_report(self):
        self.plane()
        self.upload("orders")
        item = self.deploy("orders")
        url = f"/api/data-planes/remote/agent/ops/deployments/{item['id']}/status"
        for value, expected in (([], "CLOSED"), ({"a": 1}, "CLOSED"), ("BROKEN", "CLOSED"), ("OPEN", "OPEN")):
            with self.subTest(value=value):
                self.ok(self.client.post(url, headers=self.agent, json={"instances": [{"instanceId": "i1", "starters": {"main": {"breaker": value}}}]}))
                status = runtime_ops.oc.merged_starter_status(item["id"])["main"]
                self.assertEqual(status["breaker"], expected)


class RetentionTests(reliability_tests.ReliabilityTestCase):
    URL = "/api/delivery/package-retention"

    def test_a_version_an_open_change_needs_is_kept(self):
        self.plane()
        self.upload("orders")
        item = self.deploy("orders")
        for version in ("1.1.0", "1.2.0"):
            self.ok(self.client.post("/api/packages", files={"file": ("orders.mpkg", app_package("orders", version=version), "application/zip")}))
        self.ok(self.client.put(self.URL, json={"keepVersions": 1, "minAgeDays": 0}))
        candidates = lambda: [row["packageId"] for row in self.ok(self.client.get(self.URL))["candidates"]]  # noqa: E731
        self.assertEqual(candidates(), ["orders:1.1.0"])
        change = self.ok(self.client.post("/api/change-control/requests", json={
            "title": "Upgrade", "scheduledFor": (pc.utcnow() + timedelta(days=2)).isoformat(),
            "actions": [{"deploymentId": item["id"], "action": "upgrade", "packageId": "orders:1.1.0"}]}))
        self.assertEqual(candidates(), [])
        self.assertEqual(self.ok(self.client.post(f"{self.URL}/apply", json={"dryRun": False}))["deleted"], [])
        self.ok(self.client.post(f"/api/change-control/requests/{change['id']}/cancel"))
        self.assertEqual(candidates(), ["orders:1.1.0"])

    def test_the_version_a_revert_brings_back_is_kept(self):
        record = {"id": "c", "title": "Back", "status": "PENDING_APPROVAL", "teamId": "delivery-a",
                  "plan": [{"action": "revert", "packageId": None, "target": {"packageId": "orders:0.9.0"}}]}
        with patch.object(package_retention.change_requests, "requests", return_value=[record, {**record, "status": "COMPLETED", "teamId": "delivery-b"}]):
            protected = package_retention.protected_versions(package_retention.policy())
        self.assertIn(("delivery-a", "orders:0.9.0"), protected)
        self.assertNotIn(("delivery-b", "orders:0.9.0"), protected)


class BusyWindowTests(reliability_tests.ReliabilityTestCase):
    def test_totals_stay_exact_when_a_window_has_more_jobs_than_are_loaded(self):
        self.plane()
        ids = []
        for artifact in ("orders", "billing"):
            self.upload(artifact)
            ids.append(self.deploy(artifact)["id"])
        moment = pc.metric_time(pc.utcnow() - timedelta(minutes=30))
        with activity_metrics.database(main.metrics_path()) as connection:
            connection.executemany(
                "INSERT INTO timings (deployment,time,instance,task,activity,name,type,operation,correlation,failed,duration) "
                "VALUES (?,?,'i','main','a','a','log','',?,?,?)",
                [(ident, moment, f"c{number}", int(number < 2), 10.0 + number) for ident in ids for number in range(8)])

        def numbers():
            report = self.ok(self.client.get("/api/insight/reports/usage"))
            machine = self.ok(self.client.get("/api/runtime-ops/capacity"))
            dashboard = self.ok(self.client.get("/api/insight/dashboard"))
            pick = lambda jobs: tuple(jobs[key] for key in ("jobs", "failed", "p50Ms", "p95Ms", "p99Ms"))  # noqa: E731
            overview = self.ok(self.client.get("/api/insight/overview"))
            return ([pick(row) for row in report["deployments"]], report["totals"]["successPercent"], [pick(row["jobs"]) for row in machine["deployments"]],
                    [pick(row["jobs"]) for row in machine["planes"]], [pick(row["jobs"]) for row in dashboard["deployments"]], pick(dashboard["totals"]),
                    overview["jobs24h"]), dashboard["seriesTruncated"]
        complete, partial = numbers()
        self.assertFalse(partial)
        self.assertEqual(complete[0], [(8, 2, 13.0, 17.0, 17.0)] * 2)
        with patch.object(capacity, "MAX_JOB_ROWS", 10):
            limited, partial = numbers()
        self.assertTrue(partial)
        self.assertEqual(limited, complete)


class ChangeTests(reliability_tests.ReliabilityTestCase):
    """New: an SLO and a maintenance window can be changed."""

    def test_an_slo_keeps_its_id_and_deployment(self):
        self.plane()
        self.upload("orders")
        item = self.deploy("orders")
        slo = self.ok(self.client.post("/api/production/slos", json={"name": "Orders", "deploymentId": item["id"], "objectivePercent": 99}))
        url = f"/api/production/slos/{slo['id']}"
        changed = self.ok(self.client.put(url, json={"name": "Orders fast", "objectivePercent": 99.9, "latencyThresholdMs": 500, "windowDays": 7}))
        self.assertEqual([changed[key] for key in ("id", "name", "deploymentId", "objectivePercent", "latencyThresholdMs", "windowDays")],
                         [slo["id"], "Orders fast", item["id"], 99.9, 500, 7])
        self.assertIn("slo.update", [row["action"] for row in self.client.get("/api/audit").json()])
        self.assertEqual(self.client.put(url, json={"name": "x", "objectivePercent": 10}).status_code, 422)
        self.assertEqual(self.client.put(url + "x", json={"name": "x"}).status_code, 404)
        self.assertEqual(self.client.put(url, headers=self.team(), json={"name": "x"}).status_code, 404)  # another team

    def test_a_maintenance_window_can_be_extended_and_keeps_its_scope(self):
        self.plane()
        now, url = pc.utcnow(), "/api/production/maintenance-windows"
        at = lambda **values: (now + timedelta(**values)).isoformat()  # noqa: E731
        window = self.ok(self.client.post(url, json={"name": "Patch", "startsAt": at(hours=-1), "endsAt": at(hours=1), "dataPlaneIds": ["remote"],
                                                     "freezeChanges": True, "comment": "CHG-1"}))
        path = f"{url}/{window['id']}"
        changed = self.ok(self.client.put(path, json={"name": "Patch", "startsAt": at(hours=-9), "endsAt": at(hours=3), "freezeChanges": True}))
        self.assertEqual([changed[key] for key in ("startsAt", "endsAt", "dataPlaneIds", "comment", "freezeChanges")],
                         [window["startsAt"], at(hours=3), ["remote"], "CHG-1", True])  # it has started, so its start stays
        for body, status in (({"endsAt": at(minutes=-1)}, 422), ({"endsAt": at(days=40)}, 422), ({"suppressAlerts": False, "freezeChanges": False}, 422),
                             ({"name": " "}, 422)):
            with self.subTest(body=body):
                self.assertEqual(self.client.put(path, json={"name": "Patch", "startsAt": at(hours=-1), "endsAt": at(hours=2), **body}).status_code, status)
        later = self.ok(self.client.post(url, json={"name": "Later", "startsAt": at(days=1), "endsAt": at(days=1, hours=1)}))
        moved = self.ok(self.client.put(f"{url}/{later['id']}", json={"name": "Later", "startsAt": at(days=2), "endsAt": at(days=2, hours=1)}))
        self.assertEqual(moved["startsAt"], at(days=2))
        valid = {"name": "Patch", "startsAt": at(hours=-1), "endsAt": at(hours=2)}
        self.assertEqual(self.client.put(path, headers=self.team(), json=valid).status_code, 403)
        self.ok(self.client.post(f"{path}/cancel"))
        self.assertEqual(self.client.put(path, json=valid).status_code, 409)
        self.assertEqual(self.client.put(f"{url}/missing", json=valid).status_code, 404)


class ExecutionTests(reliability_tests.ReliabilityTestCase):
    """A change request that is executing always reaches a final state, and one that runs is left alone."""
    REQUESTS = "/api/change-control/requests"

    def change(self, count=1, **options):
        self.plane()
        self.upload("orders")
        item = self.deploy("orders")
        return self.ok(self.client.post(self.REQUESTS, json={
            "title": "Restart orders", "actions": [{"deploymentId": item["id"], "action": "restart"}] * count, **options}))["id"]

    def record(self, change_id):
        return next(value for value in change_requests.requests() if value["id"] == change_id)

    def test_an_error_during_execution_leaves_a_final_state_at_once(self):
        change_id = self.change()
        with patch.object(change_requests, "plan_action", side_effect=RuntimeError("runtime index is damaged")):
            result = self.quiet(lambda: change_requests.execute(change_id, {"name": "Ann"}, trigger="manual"))
        self.assertEqual(self.record(change_id)["status"], "FAILED")
        self.assertIn("runtime index is damaged", result["results"][0]["detail"])
        rows = [row for row in self.client.get("/api/audit").json() if row["action"] == "change-request.failed"]
        self.assertEqual(len(rows), 1)

    def quiet(self, call):
        with self.assertLogs(level="ERROR"):
            return call()

    def test_actions_after_an_error_are_not_run(self):
        change_id = self.change(count=3)
        update, calls = change_requests.update, []

        def failing(ident, mutate):
            calls.append(ident)
            if len(calls) == 2:  # storing the progress of the first action
                raise OSError("No space left on device")
            return update(ident, mutate)
        with patch.object(change_requests, "update", failing), patch.object(change_requests, "run_action", return_value="done") as run:
            self.quiet(lambda: change_requests.execute(change_id, self.record(change_id)["requestedBy"], trigger="manual"))
        record = self.record(change_id)
        self.assertEqual(run.call_count, 1)
        self.assertEqual((record["status"], [row["status"] for row in record["results"]]), ("PARTIALLY_FAILED", ["SUCCEEDED", "SKIPPED", "SKIPPED"]))
        self.assertIn("No space left", record["results"][1]["detail"])

    def test_nothing_runs_when_the_emergency_override_cannot_be_audited(self):
        change_id = self.change()
        audit = pc.audit

        def refusing(action, *args, **options):
            if action == "change-request.freeze-override":
                raise OSError("audit log is read-only")
            return audit(action, *args, **options)
        with patch.object(pc, "audit", refusing), patch.object(change_requests, "run_action") as run:
            self.quiet(lambda: change_requests.execute(change_id, {"name": "Ann"}, trigger="manual", emergency="outage"))
        run.assert_not_called()
        self.assertEqual(self.record(change_id)["status"], "FAILED")

    def test_an_execution_cut_off_by_a_restart_is_closed_by_the_next_tick(self):
        change_id = self.change()
        change_requests.update(change_id, lambda record: record.update(status="EXECUTING", executionStartedAt=pc.stamp(),
                                                                       results=[{"status": "SUCCEEDED"}]))
        change_requests.tick()
        record = self.record(change_id)
        self.assertEqual(record["status"], "PARTIALLY_FAILED")
        self.assertIn("interrupted", record["history"][-1]["detail"])
        self.assertIn("change-request.interrupted", [row["action"] for row in self.client.get("/api/audit").json()])

    def test_a_long_execution_is_neither_closed_nor_started_twice(self):
        change_id = self.change()
        running, finish, calls = threading.Event(), threading.Event(), []

        def slow(spec, identity):
            calls.append(spec)
            running.set()
            finish.wait(20)
            return "done"
        with patch.object(change_requests, "run_action", slow):
            worker = threading.Thread(target=change_requests.execute, args=(change_id, self.record(change_id)["requestedBy"]), kwargs={"trigger": "manual"})
            worker.start()
            try:
                self.assertTrue(running.wait(20))
                started = (pc.utcnow() - timedelta(hours=3)).isoformat()
                change_requests.update(change_id, lambda record: record.update(executionStartedAt=started))
                self.assertEqual(self.client.post(f"{self.REQUESTS}/{change_id}/execute").status_code, 409)
                change_requests.tick()
                self.assertEqual(self.record(change_id)["status"], "EXECUTING")
            finally:
                finish.set()
                worker.join(20)
        self.assertEqual((len(calls), self.record(change_id)["status"]), (1, "COMPLETED"))

    def test_one_broken_scheduled_change_does_not_hold_up_the_others(self):
        first = self.change(scheduledFor=(pc.utcnow() + timedelta(hours=1)).isoformat())
        deployment = self.record(first)["actions"][0]["deploymentId"]
        second = self.ok(self.client.post(self.REQUESTS, json={"title": "Second", "scheduledFor": (pc.utcnow() + timedelta(hours=1)).isoformat(),
                                                               "actions": [{"deploymentId": deployment, "action": "restart"}]}))["id"]
        for ident in (first, second):
            change_requests.update(ident, lambda record: record.update(scheduledFor=(pc.utcnow() - timedelta(minutes=1)).isoformat()))
        change_requests.update(first, lambda record: record.update(actions=[{"action": "restart"}]))
        with patch.object(change_requests, "run_action", return_value="done"):
            self.quiet(change_requests.tick)
        self.assertEqual(self.record(second)["status"], "COMPLETED")


class ReportScheduleTests(reliability_tests.ReliabilityTestCase):
    def test_the_schedules_are_stored_only_when_one_changes(self):
        self.ok(self.client.post("/api/insight/report-schedules", json={"name": "Daily", "frequency": "daily", "hourUtc": 5}))
        before = insight_reports.schedules()
        with patch.object(pc, "save", wraps=pc.save) as save:
            self.assertEqual(insight_reports.tick(), 0)
            save.assert_not_called()
            later = pc.utcnow() + timedelta(days=1, minutes=1)
            self.assertEqual(insight_reports.tick(later), 1)
        after = insight_reports.schedules()
        self.assertGreater(after[0]["nextRunAt"], before[0]["nextRunAt"])
        self.assertEqual(after[0]["lastStatus"], "GENERATED")


class DependencyTests(reliability_tests.ReliabilityTestCase):
    def test_environments_of_other_teams_are_not_named(self):
        self.plane()
        self.upload("orders")
        self.deploy("orders", environment="production")
        headers = self.team()
        self.upload("billing", headers)
        self.deploy("billing", namespace="team-a", headers=headers)
        url = "/api/reliability/dependencies"
        mine = self.ok(self.client.get(url, headers=headers))["endpoints"][0]
        self.assertEqual((mine["environments"], mine["sharedBy"], mine["otherTeamDeployments"]), (["dev"], 2, 1))
        self.assertEqual(self.ok(self.client.get(url))["endpoints"][0]["environments"], ["dev", "production"])


class StoredScheduleTests(reliability_tests.ReliabilityTestCase):
    def test_schedules_saved_with_extreme_dates_can_be_read_and_corrected(self):
        base = {"description": "", "teamId": main.TECHNOLOGY_TEAM_ID, "shiftHours": 24, "members": [{"name": "Ann"}], "overrides": []}
        starts = ("9999-12-31T23:59:59Z", "0001-01-01T00:00:00Z", "9999-12-31T23:59:59-05:00")
        values = [{**base, "id": f"s{number}-{zone}", "name": "Primary", "startsAt": start, "timeZone": zone}
                  for number, start in enumerate(starts) for zone in ("", "+05:30", "-08:00")]
        values.append({**base, "id": "override", "name": "Primary", "startsAt": "2026-01-01T00:00:00Z", "timeZone": "+05:30",
                       "overrides": [{"name": "Bob", "startsAt": "0001-01-01T00:00:00Z", "endsAt": "9999-12-31T23:59:59Z"}]})
        pc.save(oncall.SCHEDULES_FILE, values)
        with self.assertNoLogs(level="ERROR"):
            for value in values:
                with self.subTest(schedule=value["id"], start=value["startsAt"]):
                    person = oncall.on_call(value)
                    if pc.parse_time(value["startsAt"]):  # someone stays on call, now
                        self.assertEqual(person["name"], "Bob" if value["overrides"] else "Ann")
                        self.assertTrue(pc.parse_time(person["since"]) <= pc.utcnow() < pc.parse_time(person["until"]))
                    self.assertIn("END:VCALENDAR", oncall.calendar(value, 14))
                    self.ok(self.client.get(f"/api/reliability/oncall/schedules/{value['id']}/timeline"))
            self.assertEqual(len(self.ok(self.client.get("/api/reliability/oncall"))["schedules"]), len(values))
            self.ok(self.client.get("/api/reliability/overview"))
        fixed = {"name": "Primary", "startsAt": "2026-01-01T00:00:00Z", "shiftHours": 24, "timeZone": "+05:30", "members": [{"name": "Ann"}]}
        self.ok(self.client.put(f"/api/reliability/oncall/schedules/{values[1]['id']}", json=fixed))


class PackageDeletionTests(reliability_tests.ReliabilityTestCase):
    def test_a_package_an_open_change_needs_cannot_be_deleted(self):
        self.plane()
        self.upload("orders")
        item = self.deploy("orders")
        self.ok(self.client.post("/api/packages", files={"file": ("orders.mpkg", app_package("orders", version="1.1.0"), "application/zip")}))
        change = self.ok(self.client.post("/api/change-control/requests", json={
            "title": "Upgrade orders", "actions": [{"deploymentId": item["id"], "action": "upgrade", "packageId": "orders:1.1.0"}]}))
        refused = self.client.delete("/api/packages/orders/1.1.0")
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertIn("Upgrade orders", refused.json()["detail"])
        self.assertIn("orders:1.1.0", [value["packageId"] for value in main.package_inventory()])
        self.ok(self.client.post(f"/api/change-control/requests/{change['id']}/cancel"))
        self.ok(self.client.delete("/api/packages/orders/1.1.0"))


if __name__ == "__main__":
    unittest.main()
