"""Round 24 Control Plane checks: shared reads in reports, environment scopes that cannot be talked
around, agent reports out of order, races between operators, and the activity, unused and labels lists."""
import csv
import io
import json
import threading
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from administrator.app import (activity_metrics, alert_rules, failed_jobs, governance, insight_reports, main, oncall,
                               ops_common as oc, prod_common as pc, runbooks, runtime_commands, scorecards, slo)
from administrator.tests.test_r17_reliability import ReliabilityTestCase

LABELS = "application-labels.json"


def ago(**value):
    return datetime.now(timezone.utc) - timedelta(**value)


class Case(ReliabilityTestCase):
    def setUp(self):
        super().setUp()
        self.plane()
        self.upload("orders")

    def account(self, scopes=(), **environments):
        body = self.ok(self.client.post("/api/governance/service-accounts", json={
            "name": "ci", "scopes": list(scopes), "environmentScopes": environments}))
        return {"X-Control-Plane-Key": body["token"]}

    def store(self, deployment_id, **fields):
        with main.STATE_LOCK:
            values = main.read_json(main.DEPLOYMENTS_FILE, [])
            next(value for value in values if value["id"] == deployment_id).update(fields)
            main.write_json(main.DEPLOYMENTS_FILE, values)

    def timings(self, deployment_id, rows, started=None):
        path = main.metrics_path()
        activity_metrics.set_enabled(path, deployment_id, True, pc.metric_time(started or ago(days=60)))
        with activity_metrics.database(path) as conn:
            conn.executemany("INSERT INTO timings (deployment,time,instance,task,activity,name,type,operation,correlation,failed,duration) "
                             "VALUES (?,?,'i','main','a','A','log','',?,?,?)",
                             [(deployment_id, pc.metric_time(moment), correlation, failed, duration)
                              for moment, correlation, failed, duration in rows])

    def actions(self, name):
        return [event for event in main.read_json(main.AUDIT_FILE, []) if event["action"] == name]


# ------------------------------------------------------------- performance: same answers, fewer reads

class SharedReadTests(Case):
    def objectives(self, count=6):
        item = self.deploy("orders")
        self.timings(item["id"], [(ago(minutes=index * 7), f"c{index}", int(index % 9 == 0), 10.0 + index) for index in range(120)])
        values = [{"id": f"s{index}", "name": f"S{index}", "deploymentId": item["id"], "taskId": None, "objectivePercent": 99.0,
                   "latencyThresholdMs": 100.0 if index % 2 else None, "windowDays": 7 + index} for index in range(count)]
        pc.save(slo.SLO_FILE, values)
        return item, values

    def reads(self, call):
        seen, original = [], main.read_json

        def counted(path, *args, **kwargs):
            seen.append(str(path))
            return original(path, *args, **kwargs)
        with patch.object(main, "read_json", counted):
            result = call()
        return result, seen

    def test_many_objectives_read_the_shared_files_once(self):
        _, values = self.objectives()
        rows, seen = self.reads(lambda: self.ok(self.client.get("/api/production/slos")))
        self.assertEqual(len(rows), len(values))
        self.assertLessEqual(seen.count(str(main.DEPLOYMENTS_FILE)), 4)
        self.assertLessEqual(seen.count(str(main.deployment_health_store())), 1)

    def test_objectives_evaluated_together_equal_the_single_answer(self):
        _, values = self.objectives()
        single = [slo.evaluate(value) for value in values]
        for left, right in zip(single, slo.evaluate_all(values)):
            self.assertEqual({**left, "evaluatedAt": ""}, {**right, "evaluatedAt": ""})
            self.assertGreater(left["errorBudget"]["badJobs"], 0)

    def test_objectives_use_one_metrics_connection(self):
        self.objectives()
        with patch.object(pc, "_metrics_connection", wraps=pc._metrics_connection) as opened:
            self.ok(self.client.get("/api/production/slos"))
        self.assertLessEqual(opened.call_count, 1)

    def test_batched_queries_see_rows_written_meanwhile(self):
        item, _ = self.objectives(1)
        count = "SELECT count(*) FROM timings WHERE deployment=?"
        with pc.batch():
            before = pc.activity_query(count, [item["id"]])[0][0]
            self.timings(item["id"], [(ago(seconds=1), "late", 0, 5.0)])
            self.assertEqual(pc.activity_query(count, [item["id"]])[0][0], before + 1)

    def test_a_batch_closes_its_connection_also_after_an_error(self):
        self.objectives(1)
        with self.assertRaises(RuntimeError):
            with pc.batch():
                pc.activity_query("SELECT 1", [])
                raise RuntimeError
        self.assertIsNone(getattr(pc._BATCH, "metrics", None))

    def test_a_query_error_inside_a_batch_does_not_break_the_next_query(self):
        self.objectives(1)
        with pc.batch():
            self.assertEqual(pc.activity_query("SELECT nothing FROM nowhere", []), [])
            self.assertEqual(pc.activity_query("SELECT 1", []), [(1,)])

    def test_burn_rate_for_alerts_equals_the_report_and_skips_the_other_windows(self):
        _, values = self.objectives(2)
        for value in values:
            expected = next(row["burnRate"] for row in slo.evaluate(value)["windows"] if row["window"] == "1h")
            self.assertIsNotNone(expected)
            with patch.object(pc, "activity_query", wraps=pc.activity_query) as query:
                self.assertEqual(slo.burn_rate(value["id"]), expected)
            self.assertEqual(query.call_count, 1)
        self.assertIsNone(slo.burn_rate("missing"))
        self.assertIsNotNone(slo.burn_rate(values[0]["id"], "24h"))

    def test_scorecards_and_usage_report_read_shared_files_once(self):
        item, _ = self.objectives(4)
        for _ in range(4):
            self.deploy("orders")
        cards, seen = self.reads(lambda: scorecards.scorecards(pc.deployments()))
        self.assertEqual(len(cards), 5)
        self.assertLessEqual(seen.count(str(main.deployment_health_store())), 1)
        report, seen = self.reads(lambda: insight_reports.build(pc.deployments(), ago(days=1), ago(seconds=0)))
        self.assertLessEqual(seen.count(str(main.deployment_health_store())), 1)
        row = next(row for row in report["deployments"] if row["deploymentId"] == item["id"])
        self.assertEqual((row["jobs"], len(row["slos"])), (120, 4))

    def test_team_usage_of_all_teams_equals_the_single_team_answer(self):
        headers = self.team()
        self.upload("billing", headers=headers)
        self.deploy("billing", namespace="team-a", headers=headers)
        gone = self.deploy("orders")
        self.store(gone["id"], state="UNDEPLOYED")
        self.deploy("orders")
        rows, seen = self.reads(lambda: self.ok(self.client.get("/api/governance/quotas")))
        self.assertEqual({row["teamId"]: row["usage"] for row in rows},
                         {team: governance.team_usage(team) for team in ("technology-team", "delivery-a")})
        self.assertLessEqual(seen.count(str(main.DEPLOYMENTS_FILE)), 1)

    def test_failed_jobs_are_still_found_through_the_directory_listing(self):
        first, second = self.deploy("orders"), self.deploy("orders")
        failed_jobs.save_jobs(second["id"], [{"id": "j", "status": sorted(failed_jobs.OPEN)[0], "receivedAt": pc.stamp(),
                                              "failedAt": pc.stamp(), "correlationId": "c-1", "deploymentId": second["id"]}])
        cards = {card["deploymentId"]: {factor["area"] for factor in card["factors"]} for card in scorecards.scorecards(pc.deployments())}
        self.assertIn("failed-jobs", cards[second["id"]])
        self.assertNotIn("failed-jobs", cards[first["id"]])
        found = self.ok(self.client.get("/api/insight/executions?status=failed"))
        self.assertEqual([row["correlationId"] for row in found["items"]], ["c-1"])

    def test_escalation_reads_the_inventory_once_and_picks_the_same_policy(self):
        prod, dev = self.deploy("orders", environment="production"), self.deploy("orders")
        self.incident(prod["id"])
        template = pc.load(alert_rules.INCIDENTS_FILE, [])[0]
        targets = {"i0": prod["id"], "i1": dev["id"], "i2": prod["id"], "i3": dev["id"], "i4": "gone", "i5": None}
        pc.save(alert_rules.INCIDENTS_FILE, [{**template, "id": key, "status": "FIRING", "environment": None, "acknowledgedAt": None,
                                              "firingSince": pc.stamp(ago(minutes=5)), "scope": {"deploymentId": value}}
                                             for key, value in targets.items()])
        pc.save(oncall.POLICIES_FILE, [{"id": "p", "name": "P", "enabled": True, "priority": 1, "environments": ["production"],
                                        "levels": [{"afterMinutes": 0, "targets": []}]}])
        expected = [key for key in targets if oncall.match_policy({"scope": {"deploymentId": targets[key]}})]
        self.assertEqual(expected, ["i0", "i2"])
        result, seen = self.reads(oncall.escalate)
        self.assertEqual(result["pages"], 2)
        self.assertEqual(sorted(page["incidentId"] for page in oncall.pages() if page["incidentId"] in targets), expected)
        self.assertLessEqual(seen.count(str(main.DEPLOYMENTS_FILE)), 1)


# ----------------------------------------------------------- environment scopes of service accounts

class EnvironmentScopeTests(Case):
    def setUp(self):
        super().setUp()
        self.dev, self.prod = self.deploy("orders"), self.deploy("orders", environment="production")
        self.ci = self.account(dev=["deploy", "operate", "secrets"])

    def backup(self, environment):
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("deployment-state.json", json.dumps({
                "packageId": "orders:1.0.0", "environment": environment, "dataPlaneId": "remote",
                "namespace": "orders", "desiredInstances": 1, "healthCheckEnabled": True}))
        return {"file": ("b.zip", output.getvalue(), "application/zip")}

    def refused(self, response, environment="production"):
        self.assertEqual(response.status_code, 403, response.text)
        self.assertIn(environment, response.json()["detail"])

    def test_a_backup_cannot_move_a_dev_application_to_production(self):
        self.ok(self.client.post(f"/api/deployments/{self.dev['id']}/stop"))
        path = f"/api/deployments/{self.dev['id']}/restore"
        self.refused(self.client.post(path, headers=self.ci, files=self.backup("production")))
        self.assertEqual(self.stored(self.dev["id"])["environment"], "dev")
        self.assertTrue(any("production" in event["detail"] for event in self.actions("service-account.denied")))
        self.ok(self.client.post(path, headers=self.ci, files=self.backup("dev")))
        both = self.account(dev=["deploy"], production=["deploy"])
        self.ok(self.client.post(path, headers=both, files=self.backup("production")))

    def test_an_old_revision_cannot_move_a_dev_application_to_production(self):
        self.ok(self.client.post(f"/api/deployments/{self.dev['id']}/stop"))
        with main.STATE_LOCK:
            revision = main.record_revision("deployment", self.dev["id"], "deployment.configuration",
                                            {"environment": "production", "instances": 1}, actor="x", team_id="technology-team")
        self.refused(self.client.post(f"/api/deployments/{self.dev['id']}/revert", headers=self.ci, json={"revision": revision["revision"]}))
        self.assertEqual(self.stored(self.dev["id"])["environment"], "dev")

    def test_restoring_secrets_needs_the_secrets_scope(self):
        self.ok(self.client.post(f"/api/deployments/{self.dev['id']}/stop"))
        for headers in (self.account(scopes=["deploy"]), self.account(dev=["deploy"])):
            response = self.client.post(f"/api/deployments/{self.dev['id']}/restore", headers=headers, files=self.backup("dev"),
                                        data={"secrets": json.dumps({"DB": "x"})})
            self.assertEqual(response.status_code, 403, response.text)
            self.assertIn("secrets", response.json()["detail"])

    def test_people_and_general_accounts_are_not_affected(self):
        self.ok(self.client.post(f"/api/deployments/{self.dev['id']}/stop"))
        path = f"/api/deployments/{self.dev['id']}/restore"
        self.ok(self.client.post(path, files=self.backup("production")))
        self.ok(self.client.post(path, headers=self.account(scopes=["deploy"]), files=self.backup("dev")))
        self.ok(self.client.post(path, headers=self.account(scopes=["admin"]), files=self.backup("production")))

    def test_an_extra_field_does_not_unlock_a_production_command(self):
        oc.save(runtime_commands.COMMANDS_FILE, [
            {"id": "cmd-p", "deploymentId": self.prod["id"], "status": "QUEUED", "type": "run-job"},
            {"id": "cmd-d", "deploymentId": self.dev["id"], "status": "QUEUED", "type": "run-job"}])
        dev = self.dev["id"]
        for extra in ({}, {"environment": "dev"}, {"deploymentId": dev}, {"deploymentIds": [dev]}, {"targetEnvironment": "dev"}):
            self.refused(self.client.post("/api/runtime-ops/commands/cmd-p/cancel", headers=self.ci, json=extra))
        self.assertNotEqual(self.client.post("/api/runtime-ops/commands/cmd-d/cancel", headers=self.ci).status_code, 403)

    def test_requests_without_a_known_target_stay_refused_whatever_the_body_says(self):
        identity = governance.resolve_service_account(self.ci["X-Control-Plane-Key"])
        for method, path in (("POST", "/api/runtime-ops/tick"), ("POST", "/api/runtime-ops/commands/none/cancel"),
                             ("DELETE", "/api/runtime-ops/runbooks/none"), ("POST", "/api/production/rollouts"),
                             ("POST", "/api/production/rollouts/none/abort"), ("POST", "/api/production/promotions/none/execute")):
            with self.subTest(path=path):
                reason = governance.authorize(identity, method, path, {"environment": "dev", "targetEnvironment": "dev",
                                                                       "deploymentId": self.dev["id"]}, None)
                self.assertIn("could not be determined", reason or "allowed")

    def test_a_runbook_is_judged_by_its_own_deployment(self):
        oc.save(runbooks.RUNBOOKS_FILE, [{"id": "rb-p", "deploymentId": self.prod["id"]}, {"id": "rb-d", "deploymentId": self.dev["id"]},
                                         {"id": "rb-any", "deploymentId": None}])

        def environments(path, **body):
            return governance.request_environments(f"/api/runtime-ops/runbooks/{path}", body)
        dev = {"deploymentId": self.dev["id"]}
        self.assertEqual(environments("rb-p", **dev), {"dev", "production"})
        self.assertEqual(environments("rb-p/run", **dev), {"dev", "production"})
        self.assertEqual(environments("rb-d"), {"dev"})
        self.assertEqual(environments("rb-any", **dev), set())  # it may act on every application
        self.assertEqual(environments("rb-any/run", **dev), {"dev"})
        self.assertEqual(environments("rb-any/run", incidentId=self.incident(self.prod["id"])["id"]), {"production"})

    def test_a_rollout_is_judged_by_its_deployments(self):
        pc.save("rollouts.json", [{"id": "ro-d", "deployments": {self.dev["id"]: {}}}, {"id": "ro-p", "deployments": {self.prod["id"]: {}}}])
        self.assertEqual(governance.request_environments("/api/production/rollouts/ro-d/abort", {}), {"dev"})
        self.assertEqual(governance.request_environments("/api/production/rollouts/ro-p/promote", {"environment": "dev"}), {"production"})
        self.assertNotEqual(self.client.post("/api/production/rollouts/ro-d/abort", headers=self.ci, json={}).status_code, 403)

    def test_every_change_route_is_refused_for_a_reader_and_for_the_other_environment(self):
        identity = governance.resolve_service_account(self.ci["X-Control-Plane-Key"])
        reader = {**identity, "scopes": ["read"], "environmentScopes": {}}
        checked = bound = 0
        for path, methods in main.app.openapi()["paths"].items():
            for method in {name.upper() for name in methods} & {"POST", "PUT", "PATCH", "DELETE"}:
                url = path.replace("{deployment_id}", self.prod["id"]).replace("{environment}", "production")
                url = url.replace("{", "").replace("}", "")
                scopes, environment_bound = governance.classify(method, url, {})
                if scopes == ["read"] or not path.startswith("/api/"):
                    continue
                checked += 1
                with self.subTest(method=method, path=path):
                    self.assertIsNotNone(governance.authorize(reader, method, url, {}, None))
                    if environment_bound:
                        bound += 1
                        lie = {"targetEnvironment": "dev", "stage": "dev", "sourceDeploymentId": self.dev["id"]}
                        self.assertIsNotNone(governance.authorize(identity, method, url, lie, None))
        self.assertGreater(checked, 150)
        self.assertGreater(bound, 30)


# -------------------------------------------------------------------- agent reports

class AgentReportTests(Case):
    def send(self, item, expected=200, **body):
        response = self.client.post(f"/api/data-planes/remote/agent/deployments/{item['id']}/report", headers=self.agent, json=body)
        self.assertEqual(response.status_code, expected, response.text)
        return self.stored(item["id"])

    def heartbeat(self, item, **report):
        self.ok(self.client.post("/api/data-planes/remote/heartbeat", headers=self.agent, json={"deploymentHealth": {item["id"]: report}}))
        return self.stored(item["id"])

    def generation(self, item):
        return self.stored(item["id"])["runtimeGeneration"]

    def test_a_worker_reported_twice_counts_once(self):
        item = self.deploy("orders")
        stored = self.send(item, state="RUNNING", instances=[{"id": "w-1", "state": "FAILED"}, {"id": "w-1", "state": "RUNNING"},
                                                             {"id": "w-2", "state": "RUNNING"}])
        self.assertEqual([(worker["id"], worker["state"]) for worker in stored["instances"]], [("w-1", "RUNNING"), ("w-2", "RUNNING")])

    def test_an_agent_cannot_undeploy_a_running_application(self):
        item = self.deploy("orders")
        stored = self.send(item, state="UNDEPLOYED", instances=[], runtimeGeneration=self.generation(item))
        self.assertEqual((stored["state"], len(stored["instances"])), ("RUNNING", 1))

    def test_late_reports_do_not_bring_a_stopped_or_restarted_application_back(self):
        item = self.deploy("orders")
        old = self.generation(item)
        self.ok(self.client.post(f"/api/deployments/{item['id']}/stop"))
        self.assertEqual(self.send(item, state="RUNNING", runtimeGeneration=old)["state"], "STOPPED")
        self.ok(self.client.post(f"/api/deployments/{item['id']}/start"))
        stored = self.send(item, state="FAILED", lastError="old crash", runtimeGeneration=old)
        self.assertEqual((stored["state"], stored.get("lastError")), ("RUNNING", None))

    def test_a_late_heartbeat_does_not_describe_a_stopped_application(self):
        item = self.deploy("orders")
        self.ok(self.client.post(f"/api/deployments/{item['id']}/stop"))
        before = self.stored(item["id"]).get("healthReport")
        self.assertEqual(self.heartbeat(item, status="UNHEALTHY", message="old").get("healthReport"), before)

    def test_a_heartbeat_of_an_earlier_start_is_ignored(self):
        item = self.deploy("orders")
        old = self.generation(item)
        self.ok(self.client.post(f"/api/deployments/{item['id']}/restart"))
        self.assertIsNone(self.heartbeat(item, status="UNHEALTHY", message="old", runtimeGeneration=old).get("healthReport"))
        self.assertEqual(self.heartbeat(item, status="HEALTHY", runtimeGeneration=self.generation(item))["healthReport"]["status"], "HEALTHY")
        self.assertEqual(self.heartbeat(item, status="DEGRADED")["healthReport"]["status"], "DEGRADED")  # older agents send no generation

    def test_a_repeated_report_does_not_rewrite_the_inventory(self):
        item = self.deploy("orders")
        body = {"state": "RUNNING", "runtimeGeneration": self.generation(item), "instances": [{"id": "w-1", "state": "RUNNING"}],
                "health": {"status": "HEALTHY"}}
        self.send(item, **body)
        written, original = [], main.write_json

        def counted(path, value):
            written.append(path)
            return original(path, value)
        with patch.object(main, "write_json", counted):
            for _ in range(5):
                self.send(item, **body)
        self.assertNotIn(main.DEPLOYMENTS_FILE, written)

    def test_reports_with_odd_values_are_refused_or_cleaned(self):
        item = self.deploy("orders")
        for body in ({"state": "PAUSED"}, {"state": ["RUNNING"]}, {"instances": {}}, {"instances": [{"id": 5}]}, {"instances": [None]},
                     {"instances": [{"id": f"w-{index}"} for index in range(101)]}, {"health": "fine"}):
            with self.subTest(body=str(body)[:60]):
                self.send(item, expected=422, **body)
        self.assertEqual(self.stored(item["id"])["state"], "RUNNING")
        self.send(item, state="RUNNING", instances=[{"id": "w-1", "state": "??", "pid": "x", "threads": "no"}], logs="no", message={"a": 1})
        self.ok(self.client.get("/api/deployments"))

    def test_another_machine_cannot_report(self):
        item = self.deploy("orders")
        self.plane("other")
        for plane in ("other", "remote"):
            response = self.client.post(f"/api/data-planes/{plane}/agent/deployments/{item['id']}/report", headers=self.agent, json={"state": "FAILED"})
            self.assertIn(response.status_code, (401, 403, 404))
        self.assertEqual(self.stored(item["id"])["state"], "RUNNING")


# --------------------------------------------------------------------------- races

class RaceTests(Case):
    def together(self, *calls):
        barrier, results = threading.Barrier(len(calls)), [None] * len(calls)

        def run(index, call):
            barrier.wait()
            results[index] = call()
        threads = [threading.Thread(target=run, args=pair) for pair in enumerate(calls)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        return results

    def post(self, path, **body):
        return lambda: self.client.post(path, json=body).status_code

    def test_two_operators_press_the_same_button(self):
        item = self.deploy("orders")
        for action, state in (("stop", "STOPPED"), ("start", "RUNNING"), ("stop", "STOPPED"), ("undeploy", "UNDEPLOYED")):
            before = len(self.actions(f"deployment.{action}"))
            codes = self.together(*[self.post(f"/api/deployments/{item['id']}/{action}")] * 4)
            self.assertEqual(sorted(codes), [200, 409, 409, 409], action)
            self.assertEqual(self.stored(item["id"])["state"], state)
            self.assertEqual(len(self.actions(f"deployment.{action}")), before + 1)

    def test_reports_during_a_stop_never_win(self):
        for _ in range(5):
            item = self.deploy("orders")
            body = {"state": "RUNNING", "runtimeGeneration": self.stored(item["id"])["runtimeGeneration"], "instances": [{"id": "w-1", "state": "RUNNING"}]}
            path = f"/api/data-planes/remote/agent/deployments/{item['id']}/report"

            def report():
                return self.client.post(path, headers=self.agent, json=body).status_code
            codes = self.together(self.post(f"/api/deployments/{item['id']}/stop"), report, report, report)
            self.assertEqual(set(codes), {200})
            self.assertEqual(self.stored(item["id"])["state"], "STOPPED")

    def test_changes_to_different_applications_do_not_overwrite_each_other(self):
        items = [self.deploy("orders") for _ in range(6)]

        def label(item):
            return lambda: self.client.put(f"/api/operations/labels/{item['id']}", json={"labels": ["nightly"]}).status_code
        codes = self.together(*[self.post(f"/api/deployments/{item['id']}/stop") for item in items], *[label(item) for item in items])
        self.assertEqual(set(codes), {200})
        self.assertEqual({self.stored(item["id"])["state"] for item in items}, {"STOPPED"})
        self.assertEqual(set(pc.load(LABELS, {})), {item["id"] for item in items})

    def test_move_and_start_at_the_same_time_leave_one_consistent_result(self):
        self.plane("second")
        for _ in range(4):
            item = self.deploy_stopped()
            move, start = self.together(self.post(f"/api/deployments/{item['id']}/move", dataPlaneId="second", namespace="orders"),
                                        self.post(f"/api/deployments/{item['id']}/start"))
            stored = self.stored(item["id"])
            self.assertEqual(start, 200)
            self.assertEqual((stored["state"], stored["dataPlaneId"]), ("RUNNING", "second" if move == 200 else "remote"))

    def deploy_stopped(self):
        item = self.ok(self.client.post("/api/deployments", json={"packageId": "orders:1.0.0", "environment": "dev", "dataPlaneId": "remote",
                                                                  "namespace": "orders", "secrets": {}}))
        for action in ("start", "stop"):
            self.ok(self.client.post(f"/api/deployments/{item['id']}/{action}"))
        return item

    def test_the_owner_migration_does_not_lose_a_change_made_meanwhile(self):
        item = self.deploy("orders")
        self.store(item["id"], teamId=None)
        original, threads = main.reconcile_instances, []

        def slow():
            values = original()
            if not threads:
                threads.append(threading.Thread(target=self.store, args=(item["id"],), kwargs={"message": "changed meanwhile"}))
                threads[0].start()
                threads[0].join(0.5)
            return values
        with patch.object(main, "reconcile_instances", slow):
            main.deployment_inventory()
        threads[0].join(10)
        stored = self.stored(item["id"])
        self.assertEqual((stored["teamId"], stored["message"]), ("technology-team", "changed meanwhile"))

    def test_bulk_actions_answer_for_every_application(self):
        items = [self.deploy("orders") for _ in range(3)]
        original = main.lifecycle

        def broken(deployment_id, action, request):
            if deployment_id == items[1]["id"]:
                raise OSError("disk full: /secret/path")
            return original(deployment_id, action, request)
        with patch.object(main, "lifecycle", broken), self.assertLogs("administrator.app.main", "ERROR"):
            body = self.ok(self.client.post("/api/deployments/bulk", json={"action": "stop", "deploymentIds": [item["id"] for item in items]}))
        self.assertEqual([("error" in row) for row in body["results"]], [False, True, False])
        self.assertNotIn("/secret/path", json.dumps(body))

    def test_a_bulk_request_with_an_odd_action_is_refused(self):
        for action in ([], {}, None, 5, "explode"):
            self.assertEqual(self.client.post("/api/deployments/bulk", json={"action": action, "deploymentIds": ["x"]}).status_code, 400)

    def test_a_worker_that_does_not_come_back_makes_the_application_failed(self):
        item = self.deploy("orders")
        self.store(item["id"], dataPlaneId="localhost", machine="localhost", desiredInstances=1,
                   instances=[{"id": "w-1", "ordinal": 1, "state": "RUNNING", "deploymentId": item["id"], "taskId": "main"}])
        with patch.object(main, "require_local_runtime"), patch.object(main, "check_machine_capacity"), \
                patch.object(main, "instance_running", return_value=False), \
                patch.object(main, "terminate_instance", side_effect=lambda worker, force=False: worker.update(state="STOPPED")), \
                patch.object(main, "start_instance", side_effect=RuntimeError("no memory")):
            response = self.client.post(f"/api/deployments/{item['id']}/instances/w-1/restart")
        self.assertEqual(response.status_code, 500, response.text)
        stored = self.stored(item["id"])
        self.assertEqual((stored["state"], stored["instances"][0]["state"]), ("FAILED", "FAILED"))
        self.assertIn("no memory", stored["lastError"])
        self.assertNotIn("rolloutToken", stored)


# ------------------------------------------------------------------ lists and features

class ListTests(Case):
    def test_a_team_sees_its_own_newest_events_whatever_the_others_do(self):
        headers = self.team()
        pc.audit("team.event", "mine", team_id="delivery-a")
        for index in range(20):
            pc.audit("other.event", str(index))
        rows = self.ok(self.client.get("/api/operator/commands?limit=5", headers=headers))
        self.assertIn("mine", [row["target"] for row in rows])
        self.assertEqual({row["teamId"] for row in rows}, {"delivery-a"})
        self.assertEqual(len(self.ok(self.client.get("/api/operator/commands?limit=5"))), 5)

    def test_compare_lists_only_real_changes(self):
        item = self.deploy("orders")
        path = f"/api/deployments/{item['id']}/compare"
        self.assertEqual(self.ok(self.client.get(path))["changes"], {})
        self.store(item["id"], desiredInstances=3)
        self.assertEqual(self.ok(self.client.get(path))["changes"], {"instances": {"from": 1, "to": 3}})
        self.assertEqual(self.client.get(path + "?revision=999").status_code, 404)


class ActivityTests(Case):
    PATH = "/api/operations/activity"

    def test_filters_paging_and_application_names(self):
        item = self.deploy("orders")
        self.ok(self.client.post(f"/api/deployments/{item['id']}/stop"))
        found = self.ok(self.client.get(self.PATH, params={"action": "deployment.", "target": "orders (dev"}))
        self.assertEqual([row["action"] for row in found["items"]], ["deployment.stop", "deployment.start"])
        self.assertEqual(found["items"][0]["targetName"], "Orders (dev)")
        everything = self.ok(self.client.get(self.PATH, params={"limit": 1000}))
        pages = [self.ok(self.client.get(self.PATH, params={"limit": 3, "offset": offset}))["items"] for offset in range(0, everything["total"], 3)]
        self.assertEqual([row["id"] for page in pages for row in page], [row["id"] for row in everything["items"]])
        self.assertEqual(self.ok(self.client.get(self.PATH, params={"outcome": "failure"}))["total"], 0)
        self.assertEqual(self.ok(self.client.get(self.PATH, params={"since": ago(hours=-1).isoformat()}))["total"], 0)
        self.assertEqual(self.client.get(self.PATH, params={"since": "yesterday"}).status_code, 422)
        self.assertEqual(self.ok(self.client.get(self.PATH, params={"limit": -5, "offset": -5}))["limit"], 1)

    def test_a_team_sees_only_its_own_events(self):
        self.deploy("orders")
        headers = self.team()
        pc.audit("team.event", "mine", team_id="delivery-a")
        for query in ({}, {"teamId": "technology-team"}, {"action": "deployment"}):
            rows = self.ok(self.client.get(self.PATH, headers=headers, params=query))["items"]
            self.assertLessEqual({row["teamId"] for row in rows}, {"delivery-a"})
        text = self.client.get(self.PATH + ".csv", headers=headers).text
        self.assertIn("team.event", text)
        self.assertNotIn("deployment.start", text)

    def test_the_csv_is_safe_for_spreadsheets_and_recorded(self):
        pc.audit("custom", "=HYPERLINK(1)", 'a "quoted", line\nbreak')
        response = self.client.get(self.PATH + ".csv?action=custom")
        rows = list(csv.DictReader(io.StringIO(response.text, newline="")))
        self.assertEqual((rows[0]["target"], rows[0]["detail"]), ("'=HYPERLINK(1)", 'a "quoted", line\nbreak'))
        self.assertIn("attachment", response.headers["content-disposition"])
        self.assertEqual(self.actions("activity.export")[-1]["detail"], "1 event(s)")


class UnusedTests(Case):
    PATH = "/api/operations/unused"

    def rows(self, **query):
        return {row["deploymentId"]: row for row in self.ok(self.client.get(self.PATH, params=query))["items"]}

    def test_what_does_not_run_or_has_no_jobs_is_listed(self):
        stopped, quiet, busy, _, fresh, removed = [self.deploy("orders") for _ in range(6)]
        self.store(stopped["id"], state="STOPPED", updatedAt=pc.stamp(ago(days=40)))
        self.store(removed["id"], state="UNDEPLOYED", updatedAt=pc.stamp(ago(days=90)))
        self.store(fresh["id"], state="STOPPED", updatedAt=pc.stamp(ago(days=3)))
        self.timings(quiet["id"], [(ago(days=35), "c", 0, 1.0)])
        self.timings(busy["id"], [(ago(days=1), "c", 0, 1.0)])
        rows = self.rows()
        self.assertEqual({key: row["reason"] for key, row in rows.items()},
                         {stopped["id"]: "not-running", quiet["id"]: "no-jobs", removed["id"]: "removed"})
        self.assertEqual((rows[stopped["id"]]["idleDays"], rows[quiet["id"]]["idleDays"]), (40, 35))
        self.assertEqual(self.ok(self.client.get(self.PATH))["notMeasured"], 1)
        self.assertIn(fresh["id"], self.rows(days=2))

    def test_metrics_switched_on_recently_prove_nothing(self):
        item = self.deploy("orders")
        self.timings(item["id"], [], started=ago(days=5))
        self.assertEqual(self.rows(), {})
        self.assertIn(item["id"], self.rows(days=4))

    def test_silence_is_only_claimed_inside_the_retention_time(self):
        item = self.deploy("orders")
        self.timings(item["id"], [], started=ago(days=200))
        answer = self.ok(self.client.get(self.PATH, params={"days": 180}))
        self.assertEqual(answer["jobDays"], min(180, main.ACTIVITY_METRICS_RETENTION_DAYS))
        self.assertIn(f"{answer['jobDays']} days", answer["items"][0]["detail"])

    def test_limits_teams_and_csv(self):
        for days in (0, -1, 99999):
            self.assertEqual(self.client.get(self.PATH, params={"days": days}).status_code, 422)
        item = self.deploy("orders")
        self.store(item["id"], state="FAILED", updatedAt=pc.stamp(ago(days=40)))
        text = self.client.get(self.PATH + ".csv").text
        self.assertEqual(next(csv.DictReader(io.StringIO(text)))["deploymentId"], item["id"])
        headers = self.team()
        self.assertEqual(self.ok(self.client.get(self.PATH, headers=headers))["items"], [])
        self.assertNotIn(item["id"], self.client.get(self.PATH + ".csv", headers=headers).text)


class LabelTests(Case):
    def put(self, item, *labels, **options):
        return self.client.put(f"/api/operations/labels/{item['id']}", json={"labels": list(labels)}, **options)

    def test_labels_are_cleaned_listed_and_recorded_once(self):
        item, other = self.deploy("orders"), self.deploy("orders")
        self.assertEqual(self.ok(self.put(item, " nightly ", "Payments", "payments", ""))["labels"], ["nightly", "Payments"])
        self.ok(self.put(item, "Payments", "nightly"))  # nothing changed
        self.assertEqual(len(self.actions("application.labels")), 1)
        self.ok(self.put(other, "nightly"))
        self.assertEqual(self.ok(self.client.get("/api/operations/labels"))["labels"],
                         [{"label": "nightly", "applications": 2}, {"label": "Payments", "applications": 1}])
        listed = {row["id"]: row["labels"] for row in self.ok(self.client.get("/api/deployments"))}
        self.assertEqual(listed, {item["id"]: ["nightly", "Payments"], other["id"]: ["nightly"]})
        self.ok(self.put(item))
        self.assertNotIn(item["id"], pc.load(LABELS, {}))

    def test_bad_labels_are_refused(self):
        item = self.deploy("orders")
        for value in ("<b>", "x" * 41, "-x", "a\x00b", "a,b"):
            self.assertEqual(self.put(item, value).status_code, 422, value)
        self.assertEqual(self.put(item, *[f"l{index}" for index in range(11)]).status_code, 422)
        self.assertEqual(self.client.put("/api/operations/labels/none", json={"labels": []}).status_code, 404)

    def test_labels_survive_lifecycle_actions_and_go_with_the_deployment(self):
        item, other = self.deploy("orders"), self.deploy("orders")
        self.ok(self.put(item, "nightly"))
        for action in ("stop", "start", "restart", "stop", "undeploy"):
            self.ok(self.client.post(f"/api/deployments/{item['id']}/{action}"))
        self.assertEqual(pc.load(LABELS, {}), {item["id"]: ["nightly"]})
        self.ok(self.client.delete(f"/api/deployments/{item['id']}"))
        self.ok(self.put(other, "x"))
        self.assertEqual(set(pc.load(LABELS, {})), {other["id"]})

    def test_permissions(self):
        headers = self.team()
        self.upload("billing", headers=headers)
        own, foreign = self.deploy("billing", namespace="team-a", headers=headers), self.deploy("orders")
        self.ok(self.put(foreign, "tech"))
        self.ok(self.put(own, "mine", headers=headers))
        self.assertEqual(self.put(foreign, "x", headers=headers).status_code, 404)
        self.assertEqual(self.ok(self.client.get("/api/operations/labels", headers=headers))["deployments"], {own["id"]: ["mine"]})
        self.assertEqual(self.put(foreign, "x", headers=self.account(scopes=["read"])).status_code, 403)
        viewer = self.ok(self.client.post("/api/teams/delivery-a/tokens", json={"name": "v", "roles": ["Application Viewer"]}))
        self.assertEqual(self.put(own, "x", headers={"X-Control-Plane-Key": viewer["token"]}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
