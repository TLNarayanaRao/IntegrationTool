"""Final Control Plane review (19 December 2026): runtime operations regressions.

Each test reproduces a defect found in the final review of the runtime
operations features (command queue, failed-job replay, schedules, runbooks)."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import HTTPException

from administrator.app import failed_jobs, main, ops_common, prod_common, runtime_commands
from administrator.tests.test_cp_feature_runtime_ops import RuntimeOpsTestCase


def stored(command_id):
    return next(value for value in runtime_commands.commands() if value["id"] == command_id)


def set_fields(command_id, **fields):
    values = runtime_commands.commands()
    next(value for value in values if value["id"] == command_id).update(fields)
    ops_common.save(runtime_commands.COMMANDS_FILE, values)


class CommandQueueTests(RuntimeOpsTestCase):
    def queue(self, item, **extra):
        return runtime_commands.enqueue(prod_common.deployment(item["id"]), {"taskId": "orders", "mode": "task", "inputEncoding": "json"},
                                        {"order": 1}, identity=main.technology_identity(), reason="test",
                                        origin={"kind": "run-now", "id": "orders"}, **extra)

    def test_a_command_waiting_on_a_polling_agent_keeps_its_lease(self):
        # Symptom: the agent runs at most 4 jobs at once, but up to 10 commands
        # are delivered per poll. The others waited on the agent while their
        # lease ran out, so they became UNKNOWN (and never ran) although the
        # agent kept polling and re-receiving them.
        self.remote_plane()
        item = self.deployment()
        command = self.queue(item)
        runtime_commands.deliver("remote")
        soon = datetime.now(timezone.utc) + timedelta(seconds=5)
        set_fields(command["id"], leaseUntil=soon.isoformat())
        runtime_commands.deliver("remote")  # the agent polled again and was sent the command again
        lease = prod_common.parse_time(stored(command["id"])["leaseUntil"])
        self.assertGreaterEqual(lease, datetime.now(timezone.utc) + timedelta(seconds=runtime_commands.LEASE_GRACE_SECONDS - 5))
        runtime_commands.expire()
        self.assertEqual(stored(command["id"])["status"], "DELIVERED")

    def test_lease_renewal_is_capped(self):
        self.remote_plane()
        item = self.deployment()
        command = self.queue(item, timeout=5)
        runtime_commands.deliver("remote")
        long_ago = datetime.now(timezone.utc) - timedelta(days=1)
        set_fields(command["id"], deliveredAt=long_ago.isoformat(), leaseUntil=(long_ago + timedelta(minutes=5)).isoformat())
        runtime_commands.deliver("remote")
        self.assertEqual(stored(command["id"])["status"], "UNKNOWN", "an agent that never reports must not hold a command forever")

    def test_a_late_agent_result_replaces_a_lease_unknown(self):
        # Symptom: after a network partition longer than the lease, the agent's
        # real SUCCEEDED/FAILED result was discarded and the command stayed UNKNOWN.
        agent_headers = self.remote_plane()
        item = self.deployment()
        command = self.queue(item)
        runtime_commands.deliver("remote")
        set_fields(command["id"], leaseUntil=(datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat())
        runtime_commands.expire()
        self.assertEqual(stored(command["id"])["status"], "UNKNOWN")
        result = self.ok(self.client.post(f"/api/data-planes/remote/agent/ops/commands/{command['id']}/result",
                                          headers={**agent_headers, "X-Admin-Key": ""},
                                          json={"status": "SUCCEEDED", "report": {"jobStatus": "completed"}}))
        self.assertEqual(result["status"], "SUCCEEDED")
        self.assertTrue(stored(command["id"])["result"]["lateResult"])
        # A command the operator cancelled or that expired keeps its final state.
        again = self.ok(self.client.post(f"/api/data-planes/remote/agent/ops/commands/{command['id']}/result",
                                         headers={**agent_headers, "X-Admin-Key": ""}, json={"status": "FAILED"}))
        self.assertEqual(again["status"], "SUCCEEDED")

    def test_queued_commands_of_an_undeployed_deployment_are_not_delivered(self):
        # Symptom: a replay queued before an undeploy was still sent to the agent,
        # and the operator could not cancel it (the deployment is no longer visible).
        self.remote_plane()
        item = self.deployment()
        command = self.queue(item)
        deployments = main.read_json(main.DEPLOYMENTS_FILE, [])
        next(value for value in deployments if value["id"] == item["id"])["state"] = "UNDEPLOYED"
        main.write_json(main.DEPLOYMENTS_FILE, deployments)
        self.assertEqual(runtime_commands.deliver("remote"), [])
        self.assertEqual(stored(command["id"])["status"], "CANCELLED")
        self.assertNotIn("sealedInput", stored(command["id"]))

    def test_run_now_honours_the_requested_expiry(self):
        # Symptom: the console's "Give up if not started within" field was ignored.
        self.remote_plane()
        item = self.deployment()
        command = self.ok(self.client.post(f"/api/runtime-ops/schedules/{item['id']}/nightly/run-now",
                                           json={"reason": "Backfill", "expiresInSeconds": 60}))["command"]
        lifetime = prod_common.parse_time(command["expiresAt"]) - prod_common.parse_time(command["createdAt"])
        self.assertEqual(lifetime, timedelta(seconds=60))


class AgentSyncCostTests(RuntimeOpsTestCase):
    def test_the_agent_sync_reads_shared_state_once_per_poll(self):
        # Symptom: every agent sync re-read the package store, the intake, schedule
        # and effective-revision documents once per deployment and rewrote the
        # revision file once per changed deployment (196 ms per poll at 200
        # deployments; 10 ms after).
        agent_headers = self.remote_plane()
        self.deployment()
        for _ in range(3):
            self.ok(self.client.post("/api/deployments", json={"packageId": "orders:1.0.0", "environment": "dev", "dataPlaneId": "remote",
                                                               "namespace": "orders", "secrets": {}}))
        effective = main.DATA_DIR / "production" / "runtime-ops" / "effective-controls.json"
        original = main.write_json
        writes = []

        def counting(path, value):
            writes.append(path)
            return original(path, value)
        with patch.object(main, "package_inventory", wraps=main.package_inventory) as packages, \
                patch.object(main, "write_json", side_effect=counting):
            document = self.ok(self.client.get("/api/data-planes/remote/agent/ops/sync", params={"mode": "local"},
                                               headers={**agent_headers, "X-Admin-Key": ""}))
        self.assertEqual(len(document["controls"]), 4)
        self.assertEqual(packages.call_count, 1)
        self.assertEqual(writes.count(effective), 1, "new revisions are written once per poll")
        self.assertEqual({value["revision"] for value in document["controls"].values()}, {1})


class StandaloneAgentTests(RuntimeOpsTestCase):
    def test_the_standalone_linux_agent_is_shown_as_unsupported(self):
        # Symptom: the standalone Linux agent never polls /agent/ops/sync, so its
        # deployments looked supported and run-now/replay commands sat in the
        # queue for 15 minutes before expiring. It now announces itself.
        agent_headers = self.remote_plane()
        item = self.deployment()
        command = self.ok(self.client.post(f"/api/runtime-ops/schedules/{item['id']}/nightly/run-now", json={"reason": "Backfill"}))["command"]
        document = self.ok(self.client.get("/api/data-planes/remote/agent/ops/sync", params={"mode": "standalone"},
                                           headers={**agent_headers, "X-Admin-Key": ""}))
        self.assertEqual(document["controls"], {}, "no intake control documents for an agent that cannot apply them")
        self.assertEqual([value["id"] for value in document["commands"]], [command["id"]])
        self.assertFalse(self.ok(self.client.get(f"/api/runtime-ops/intake/{item['id']}"))["supported"])
        self.assertEqual(ops_common.agent_mode("remote"), "standalone")


class ReplayTests(RuntimeOpsTestCase):
    def failed(self, item, count=1):
        raw = [{"id": f"job-{index}", "taskId": "orders", "starterType": "jms", "entryActivityId": "receive", "mode": "event",
                "inputEncoding": "json", "input": {"order": index}, "fault": {"message": "boom"}} for index in range(count)]
        return failed_jobs.ingest(prod_common.deployment(item["id"]), raw)

    def test_an_edited_payload_is_size_limited(self):
        # Symptom: an edited replay payload of any size was accepted, encrypted
        # into commands.json and sent to the agent (captured inputs are capped).
        self.remote_plane()
        item = self.deployment()
        self.failed(item)
        response = self.client.post("/api/runtime-ops/failed-jobs/replay", json={
            "deploymentId": item["id"], "jobIds": ["job-0"], "reason": "fix payload", "useEditedInput": True,
            "input": {"blob": "x" * (failed_jobs.MAX_INPUT_CHARS + 10)}})
        self.assertEqual(response.status_code, 413, response.text)
        self.assertEqual(runtime_commands.commands(), [])

    def test_a_full_queue_mid_bulk_replay_keeps_the_jobs_consistent(self):
        # Symptom: when the per-deployment queue limit was hit during a bulk
        # replay, the commands already queued were saved but their jobs were not
        # marked REPLAY_QUEUED, so a second click replayed them again.
        self.remote_plane()
        item = self.deployment()
        self.failed(item, 3)
        original = runtime_commands.enqueue
        calls = []

        def limited(*args, **kwargs):
            calls.append(1)
            if len(calls) > 1:
                raise HTTPException(429, "500 commands are already pending for this deployment")
            return original(*args, **kwargs)
        with patch.object(runtime_commands, "enqueue", side_effect=limited):
            result = self.ok(self.client.post("/api/runtime-ops/failed-jobs/replay", json={
                "deploymentId": item["id"], "jobIds": ["job-0", "job-1", "job-2"], "reason": "partner back"}))
        self.assertEqual(len(result["queued"]), 1)
        self.assertEqual(len(result["skipped"]), 2)
        statuses = {job["id"]: job["status"] for job in failed_jobs.jobs(item["id"])}
        self.assertEqual(statuses[result["queued"][0]["jobId"]], "REPLAY_QUEUED")
        self.assertEqual(len(runtime_commands.commands()), 1)


class CapacityTests(RuntimeOpsTestCase):
    def test_capacity_reads_shared_state_once_per_report(self):
        # Symptom: the capacity report re-read commands.json and each failed-job
        # store twice per deployment and opened SQLite once per deployment
        # (about 900 file stats for 200 deployments; linear in deployments).
        self.remote_plane()
        first = self.deployment()
        self.deployment()
        failed_jobs.ingest(prod_common.deployment(first["id"]), [{"id": "job-1", "taskId": "orders", "inputEncoding": "json",
                                                                  "input": {}, "fault": {"message": "boom"}}])
        with patch.object(runtime_commands, "commands", wraps=runtime_commands.commands) as commands, \
                patch.object(failed_jobs, "jobs", wraps=failed_jobs.jobs) as stores, \
                patch.object(prod_common, "metrics_enabled", side_effect=AssertionError("one SQLite connection per deployment")):
            report = self.ok(self.client.get("/api/runtime-ops/capacity"))
        self.assertEqual(commands.call_count, 1)
        self.assertEqual(stores.call_count, 1, "only deployments with a failed-job store are read, once")
        by_id = {value["id"]: value for value in report["deployments"]}
        self.assertEqual(by_id[first["id"]]["queue"]["openFailedJobs"], 1)
        plane = next(value for value in report["planes"] if value["id"] == "remote")
        self.assertEqual(plane["queue"]["openFailedJobs"], 1)

    def test_capacity_with_no_data_at_all(self):
        report = self.ok(self.client.get("/api/runtime-ops/capacity", params={"window": "15m"}))
        self.assertEqual(report["deployments"], [])
        local = next(value for value in report["planes"] if value["id"] == "localhost")
        self.assertEqual((local["jobs"]["jobs"], local["jobs"]["p95Ms"], local["jobs"]["errorRatePercent"]), (0, None, None))
        self.assertEqual(len(local["trend"]), 15)


class RunbookPermissionTests(RuntimeOpsTestCase):
    def test_a_delivery_manager_cannot_unlink_alert_rules_by_editing(self):
        # Symptom: deleting a runbook linked to alert rules is Technology-only,
        # but a delivery-team manager could save the same runbook without its
        # rule links (the console sends none for them) and silently unlink it.
        self.remote_plane()
        payments = self.team()
        item = self.deployment(team="payments", headers=payments)
        rule = self.ok(self.client.post("/api/production/alert-rules", json={"name": "Orders failing", "metric": "deployment-failed",
                                                                             "deploymentId": item["id"]}))
        runbook = self.ok(self.client.post("/api/runtime-ops/runbooks", json={
            "name": "Shed load", "deploymentId": item["id"], "ruleIds": [rule["id"]], "actions": [{"type": "pause-intake"}]}))
        response = self.client.put(f"/api/runtime-ops/runbooks/{runbook['id']}", headers=payments, json={
            "name": "Shed load", "deploymentId": item["id"], "actions": [{"type": "pause-intake"}]})
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(self.ok(self.client.get("/api/runtime-ops/runbooks"))[0]["ruleIds"], [rule["id"]])


if __name__ == "__main__":
    import unittest
    unittest.main()
