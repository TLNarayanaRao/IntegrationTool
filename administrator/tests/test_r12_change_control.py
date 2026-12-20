"""Change control: change requests, four-eyes approval, scheduling, dry run, freeze
calendar, change policy enforcement, release history/diffs, comparison, conflicts.

Every test uses a temporary data folder; nothing contacts an external service.
"""
import io
import json
import sys
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from administrator.app import change_control, change_requests, main, notifications, production, release_insight


def package_bytes(version="1.0.0", artifact="orders", app_id="orders", port="8080", extra_task=False, timeout="30"):
    manifest = {
        "format": "mina-deployment", "formatVersion": 1,
        "artifact": artifact, "version": version, "applicationName": artifact.title(), "applicationId": app_id,
        "target": "on-prem", "environments": ["dev", "production"],
        "secretKeysByEnvironment": {"dev": ["DB_PASSWORD"], "production": ["DB_PASSWORD"]},
        "starterTaskIds": ["main"], "includedTaskIds": ["main"] + (["audit"] if extra_task else []),
    }
    dev = [{"key": "http.port", "value": port, "data_type": "integer"}, {"key": "timeout", "value": timeout, "data_type": "integer"},
           {"key": "DB_PASSWORD", "value": "", "data_type": "password"}, {"key": "region", "value": "eu", "data_type": "string"}]
    production_values = [{"key": "http.port", "value": port, "data_type": "integer"}, {"key": "timeout", "value": "60", "data_type": "integer"},
                         {"key": "DB_PASSWORD", "value": "", "data_type": "password"}, {"key": "region", "value": "", "data_type": "string"}]
    if extra_task:
        production_values.append({"key": "audit.url", "value": "https://audit.invalid", "data_type": "string"})
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("application/project.json", json.dumps({"id": app_id, "properties": {"dev": dev, "production": production_values}}))
        archive.writestr("application/tasks/main.json", json.dumps({"id": "main", "name": "Main", "kind": "starter",
                                                                    "activities": [{"id": "a1", "name": "Receive", "type": "http"}]
                                                                    + ([{"id": "a2", "name": "Log", "type": "log"}] if extra_task else [])}))
        if extra_task:
            archive.writestr("application/tasks/audit.json", json.dumps({"id": "audit", "name": "Audit", "kind": "subtask", "activities": []}))
        archive.writestr("environments/dev.json", json.dumps(dev))
        archive.writestr("environments/production.json", json.dumps(production_values))
    return output.getvalue()


class ChangeControlTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        main.DATA_DIR = root
        main.PACKAGES_DIR, main.STAGING_DIR, main.LOGS_DIR = root / "packages", root / "staging", root / "logs"
        main.DEPLOYMENTS_FILE, main.PACKAGES_FILE = root / "deployments.json", root / "packages.json"
        main.MACHINES_FILE, main.SECRETS_FILE = root / "machines.json", root / "secrets.json"
        main.AUDIT_FILE, main.KEY_FILE = root / "audit.json", root / ".secret.key"
        main.CAPABILITIES_FILE, main.RESOURCES_FILE, main.PRINCIPALS_FILE = root / "capabilities.json", root / "resources.json", root / "principals.json"
        main.TEAMS_FILE, main.TOKENS_FILE = root / "teams.json", root / "access-tokens.json"
        main.REVISIONS_FILE, main.TELEMETRY_FILE = root / "revisions.json", root / "telemetry-history.json"
        main.ALERTS_FILE, main.PROCESS_STATES_FILE = root / "alerts.json", root / "process-states.json"
        for target, name, value in ((main, "API_KEY", "admin-test-key"), (main, "ALLOW_ADMIN_KEY_FOR_AGENTS", False),
                                    (main, "ALLOW_DELIVERY_TEAMS_ON_LOCALHOST", False)):
            patcher = patch.object(target, name, value); patcher.start(); self.addCleanup(patcher.stop)
        for mapping, values in ((production.SETTINGS, {"loops": False}), (change_control.SETTINGS, {"loops": False}),
                                (notifications.SETTINGS, {"timeoutSeconds": 5.0, "attempts": 1, "backoffSeconds": 0.01})):
            patcher = patch.dict(mapping, values); patcher.start(); self.addCleanup(patcher.stop)
        main.RUNTIME_COMMAND = f'"{sys.executable}" -c "import time; time.sleep(60)"'
        self.client_context = TestClient(main.app, base_url="http://localhost", client=("127.0.0.1", 50000),
                                         headers={"X-Admin-Key": "admin-test-key"})
        self.client = self.client_context.__enter__()
        self.agent = None

    def tearDown(self):
        notifications.drain(10)
        for deployment in main.read_json(main.DEPLOYMENTS_FILE, []):
            main.terminate_instances(deployment, force=True)
        self.client_context.__exit__(None, None, None)
        self.temporary.cleanup()

    # ----------------------------------------------------------------- helpers
    def ok(self, response, *codes):
        self.assertIn(response.status_code, codes or (200,), response.text)
        return response.json()

    def plane(self, plane_id="remote"):
        body = self.ok(self.client.post("/api/data-planes", json={"id": plane_id, "name": plane_id, "type": "agent",
                                                                  "namespaces": ["orders"], "provisionRuntime": True}))
        self.agent = {"X-Control-Plane-Key": body["agentKey"]}
        self.ok(self.client.post(f"/api/data-planes/{plane_id}/heartbeat", headers=self.agent, json={}))

    def upload(self, version="1.0.0", **options):
        artifact = options.get("artifact", "orders")
        response = self.client.post("/api/packages", files={"file": (f"{artifact}-{version}.mpkg", package_bytes(version, **options), "application/zip")})
        self.assertIn(response.status_code, (200, 409), response.text)

    def deploy(self, version="1.0.0", environment="dev", artifact="orders", start=True, headers=None):
        item = self.ok(self.client.post("/api/deployments", headers=headers or {}, json={
            "packageId": f"{artifact}:{version}", "environment": environment, "dataPlaneId": "remote", "namespace": "orders",
            "secrets": {"DB_PASSWORD": "p"}}))
        if start:
            self.ok(self.client.post(f"/api/deployments/{item['id']}/start", headers=headers or {}))
            self.report(item["id"])
        return item

    def report(self, deployment_id, status="HEALTHY"):
        generation = self.stored(deployment_id)["runtimeGeneration"]
        self.ok(self.client.post(f"/api/data-planes/remote/agent/deployments/{deployment_id}/report", headers=self.agent, json={
            "state": "RUNNING", "runtimeGeneration": generation, "instances": [{"id": f"{deployment_id[:8]}-1", "state": "RUNNING"}],
            "health": {"status": status, "message": "ok"}}))

    def stored(self, deployment_id):
        return next(value for value in main.read_json(main.DEPLOYMENTS_FILE, []) if value["id"] == deployment_id)

    def team(self, roles=("Application Manager",), name="ci"):
        team = self.client.get("/api/teams").json()
        if not any(value.get("id") == "payments" for value in team):
            self.ok(self.client.post("/api/teams", json={"id": "payments", "name": "Payments",
                                                         "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "orders"}]}))
        token = self.ok(self.client.post("/api/teams/payments/tokens", json={"name": name, "roles": list(roles)}))
        return {"X-Admin-Key": token["token"]}

    def change(self, actions, **extra):
        headers = extra.pop("headers", None) or {}
        body = {"title": "Release", "ticket": "CHG-1", "actions": actions, **extra}
        return self.client.post("/api/change-control/requests", json=body, headers=headers)


class PolicyAndApprovalTests(ChangeControlTestCase):
    def setUp(self):
        super().setUp()
        self.plane()
        self.upload("1.0.0")
        self.upload("1.1.0", extra_task=True, timeout="45")

    def test_dry_run_reports_eligibility_without_changing_anything(self):
        item = self.deploy()
        before = self.stored(item["id"])
        plan = self.ok(self.client.post("/api/change-control/plan", json={"actions": [
            {"deploymentId": item["id"], "action": "upgrade", "packageId": "orders:1.1.0"},
            {"deploymentId": item["id"], "action": "start"},
            {"deploymentId": "missing", "action": "stop"}]}))
        self.assertEqual(plan["eligible"], 1)
        self.assertTrue(plan["actions"][0]["eligible"], plan["actions"][0])
        self.assertIn("Cannot start a deployment in RUNNING state", plan["actions"][1]["problems"])
        self.assertIn("Deployment not found", plan["actions"][2]["problems"])
        self.assertEqual(self.stored(item["id"])["packageId"], before["packageId"])
        self.assertFalse(plan["protected"])
        self.assertEqual(plan["requiredApprovals"], 0)

    def test_unprotected_change_is_auto_approved_and_executes_an_upgrade(self):
        item = self.deploy()
        created = self.ok(self.change([{"deploymentId": item["id"], "action": "upgrade", "packageId": "orders:1.1.0"}]))
        self.assertEqual(created["status"], "APPROVED")
        done = self.ok(self.client.post(f"/api/change-control/requests/{created['id']}/execute", json={}))
        self.assertEqual(done["status"], "COMPLETED", done)
        self.assertEqual(self.stored(item["id"])["packageId"], "orders:1.1.0")
        audit = [value["action"] for value in main.read_json(main.AUDIT_FILE, [])]
        self.assertIn("change-request.create", audit)
        self.assertIn("change-request.completed", audit)

    def test_production_change_needs_ticket_and_two_distinct_approvers(self):
        item = self.deploy(environment="production")
        missing_ticket = self.change([{"deploymentId": item["id"], "action": "restart"}], ticket="")
        self.assertEqual(missing_ticket.status_code, 422, missing_ticket.text)
        created = self.ok(self.change([{"deploymentId": item["id"], "action": "restart"}]))
        self.assertEqual(created["status"], "PENDING_APPROVAL")
        self.assertEqual(created["requiredApprovals"], 2)
        self.assertTrue(created["protected"])
        change_id = created["id"]
        # Four-eyes: the requester (the admin key owner) cannot approve.
        self.assertEqual(self.client.post(f"/api/change-control/requests/{change_id}/approve", json={}).status_code, 403)
        self.assertEqual(self.client.post(f"/api/change-control/requests/{change_id}/execute", json={}).status_code, 409)
        manager = self.team(("Application Manager",), "manager")
        self.assertEqual(self.client.post(f"/api/change-control/requests/{change_id}/approve", headers=manager, json={}).status_code, 404)
        # Technology Team approvers via scoped principals are modelled by the Release Approver role on the owning team;
        # here the deployment belongs to the Technology Team, so approve with two other Technology identities.
        first = {"principalId": "p1", "name": "Alice", "teamId": main.TECHNOLOGY_TEAM_ID, "controlPlaneAccess": True, "roles": ["Owner"]}
        second = {"principalId": "p2", "name": "Bob", "teamId": main.TECHNOLOGY_TEAM_ID, "controlPlaneAccess": True, "roles": ["Owner"]}
        for identity, expected in ((first, 200), (first, 409), (second, 200)):
            with patch.object(main, "technology_identity", lambda identity=identity: dict(identity)):
                response = self.client.post(f"/api/change-control/requests/{change_id}/approve", json={"comment": "ok"})
            self.assertEqual(response.status_code, expected, response.text)
        record = self.ok(self.client.get(f"/api/change-control/requests/{change_id}"))
        self.assertEqual(record["status"], "APPROVED")
        self.assertEqual([value["by"]["name"] for value in record["approvals"]], ["Alice", "Bob"])
        self.assertTrue(all(value["at"] for value in record["approvals"]))
        done = self.ok(self.client.post(f"/api/change-control/requests/{change_id}/execute", json={}))
        self.assertEqual(done["status"], "COMPLETED", done)

    def test_reject_requires_a_reason_and_closes_the_change(self):
        item = self.deploy(environment="production")
        change_id = self.ok(self.change([{"deploymentId": item["id"], "action": "restart"}]))["id"]
        other = {"principalId": "p9", "name": "Carol", "teamId": main.TECHNOLOGY_TEAM_ID, "controlPlaneAccess": True, "roles": ["Owner"]}
        with patch.object(main, "technology_identity", lambda: dict(other)):
            self.assertEqual(self.client.post(f"/api/change-control/requests/{change_id}/reject", json={}).status_code, 422)
            rejected = self.ok(self.client.post(f"/api/change-control/requests/{change_id}/reject", json={"comment": "not tested"}))
        self.assertEqual(rejected["status"], "REJECTED")
        self.assertEqual(self.client.post(f"/api/change-control/requests/{change_id}/cancel", json={}).status_code, 409)

    def test_delivery_team_isolation_and_viewer_is_read_only(self):
        manager = self.team(("Application Manager",), "manager")
        viewer = self.team(("Application Viewer",), "viewer")
        self.upload_team = self.client.post("/api/packages?teamId=payments", files={"file": ("o.mpkg", package_bytes("1.0.0"), "application/zip")})
        own = self.deploy(headers=manager)
        technology = self.deploy()
        self.assertEqual(self.change([{"deploymentId": technology["id"], "action": "restart"}], headers=manager).status_code, 404)
        self.assertEqual(self.change([{"deploymentId": own["id"], "action": "restart"}], headers=viewer).status_code, 403)
        created = self.ok(self.change([{"deploymentId": own["id"], "action": "restart"}], headers=manager))
        self.assertEqual(created["teamId"], "payments")
        listed = self.ok(self.client.get("/api/change-control/requests", headers=viewer))
        self.assertEqual([value["id"] for value in listed], [created["id"]])
        mixed = self.change([{"deploymentId": own["id"], "action": "restart"}, {"deploymentId": technology["id"], "action": "restart"}])
        self.assertEqual(mixed.status_code, 422, mixed.text)

    def test_policy_is_technology_only_and_audited(self):
        manager = self.team()
        self.assertEqual(self.client.put("/api/change-control/policy", headers=manager, json={}).status_code, 403)
        saved = self.ok(self.client.put("/api/change-control/policy", json={"protectedEnvironments": ["production"], "requiredApprovals": 1,
                                                                          "ticketPattern": "CHG-[0-9]+", "requireTicket": True}))
        self.assertEqual(saved["requiredApprovals"], 1)
        self.assertEqual(self.client.put("/api/change-control/policy", json={"ticketPattern": "("}).status_code, 422)
        item = self.deploy(environment="production")
        self.assertEqual(self.change([{"deploymentId": item["id"], "action": "restart"}], ticket="JIRA-1").status_code, 422)
        self.assertIn("change-policy.update", [value["action"] for value in main.read_json(main.AUDIT_FILE, [])])


class ScheduleAndFreezeTests(ChangeControlTestCase):
    def setUp(self):
        super().setUp()
        self.plane()
        self.upload("1.0.0")

    def test_scheduled_change_runs_when_due_and_expires_after_not_after(self):
        item = self.deploy()
        future = datetime.now(timezone.utc) + timedelta(hours=1)
        created = self.ok(self.change([{"deploymentId": item["id"], "action": "stop"}], scheduledFor=future.isoformat()))
        self.assertEqual(change_requests.tick(), 0)
        self.assertEqual(self.stored(item["id"])["state"], "RUNNING")
        values = change_requests.requests()
        values[0]["scheduledFor"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        change_requests.save(values)
        self.assertEqual(change_requests.tick(), 1)
        self.assertEqual(self.stored(item["id"])["state"], "STOPPED")
        record = self.ok(self.client.get(f"/api/change-control/requests/{created['id']}"))
        self.assertEqual(record["status"], "COMPLETED")
        self.assertEqual(record["trigger"], "schedule")
        late = self.ok(self.change([{"deploymentId": item["id"], "action": "start"}], scheduledFor=future.isoformat(),
                                   notAfter=(future + timedelta(hours=1)).isoformat()))
        values = change_requests.requests()
        target = next(value for value in values if value["id"] == late["id"])
        target["notAfter"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        change_requests.save(values)
        change_requests.tick()
        self.assertEqual(self.ok(self.client.get(f"/api/change-control/requests/{late['id']}"))["status"], "EXPIRED")
        self.assertEqual(self.change([{"deploymentId": item["id"], "action": "start"}],
                                     scheduledFor=(datetime.now(timezone.utc) + timedelta(days=400)).isoformat()).status_code, 422)

    def test_weekly_freeze_blocks_direct_changes_and_override_is_audited(self):
        item = self.deploy()
        now = datetime.now(timezone.utc)
        start, end = (now - timedelta(minutes=5)).strftime("%H:%M"), (now + timedelta(minutes=30)).strftime("%H:%M")
        rule = self.ok(self.client.post("/api/change-control/freeze-calendar", json={
            "name": "Weekend freeze", "kind": "weekly", "days": [now.weekday(), (now.weekday() - 1) % 7], "start": start, "end": end,
            "environments": ["dev"]}))
        listed = self.ok(self.client.get("/api/change-control/freeze-calendar"))
        self.assertTrue(listed[0]["activeNow"], listed)
        blocked = self.client.post(f"/api/deployments/{item['id']}/restart")
        self.assertEqual(blocked.status_code, 423, blocked.text)
        self.assertEqual(blocked.json()["freezeRuleId"], rule["id"])
        # Stop stays allowed as a mitigation.
        self.ok(self.client.post(f"/api/deployments/{item['id']}/stop"))
        # New deployments in a frozen environment are refused (the body is read and replayed).
        refused = self.client.post("/api/deployments", json={"packageId": "orders:1.0.0", "environment": "dev", "dataPlaneId": "remote",
                                                              "namespace": "orders", "secrets": {"DB_PASSWORD": "p"}})
        self.assertEqual(refused.status_code, 423, refused.text)
        allowed = self.client.post("/api/deployments", json={"packageId": "orders:1.0.0", "environment": "production", "dataPlaneId": "remote",
                                                              "namespace": "orders", "secrets": {"DB_PASSWORD": "p"}})
        self.assertEqual(allowed.status_code, 200, allowed.text)
        overridden = self.client.post(f"/api/deployments/{item['id']}/start", headers={"X-MINA-Freeze-Override": "hotfix INC-7"})
        self.assertEqual(overridden.status_code, 200, overridden.text)
        events = [value for value in main.read_json(main.AUDIT_FILE, []) if value["action"] == "change-freeze.override"]
        self.assertTrue(events and "hotfix INC-7" in events[-1]["detail"])
        # A delivery team cannot override.
        manager = self.team()
        upcoming = self.ok(self.client.get("/api/change-control/freeze-calendar/upcoming?days=7", headers=manager))
        self.assertTrue(upcoming)
        self.assertTrue(all(value["dataPlaneIds"] == [] for value in upcoming))
        self.assertEqual(self.client.post("/api/change-control/freeze-calendar", headers=manager, json={"name": "x", "days": [0], "start": "01:00", "end": "02:00"}).status_code, 403)

    def test_freeze_defers_scheduled_change_and_emergency_execute_is_technology_only(self):
        item = self.deploy()
        now = datetime.now(timezone.utc)
        self.ok(self.client.post("/api/change-control/freeze-calendar", json={
            "name": "Year end", "kind": "dates", "startsAt": (now - timedelta(hours=1)).isoformat(), "endsAt": (now + timedelta(hours=2)).isoformat()}))
        plan = self.ok(self.client.post("/api/change-control/plan", json={"actions": [{"deploymentId": item["id"], "action": "restart"}]}))
        self.assertFalse(plan["actions"][0]["eligible"])
        self.assertEqual(plan["actions"][0]["freeze"]["source"], "calendar")
        later = self.ok(self.client.post("/api/change-control/plan", json={"scheduledFor": (now + timedelta(hours=3)).isoformat(),
                                                                          "actions": [{"deploymentId": item["id"], "action": "restart"}]}))
        self.assertTrue(later["actions"][0]["eligible"], later)
        created = self.ok(self.change([{"deploymentId": item["id"], "action": "restart"}], scheduledFor=(now - timedelta(seconds=1) + timedelta(seconds=2)).isoformat()))
        values = change_requests.requests()
        values[-1]["scheduledFor"] = (now - timedelta(seconds=5)).isoformat()
        change_requests.save(values)
        self.assertEqual(change_requests.tick(), 0)
        record = self.ok(self.client.get(f"/api/change-control/requests/{created['id']}"))
        self.assertEqual(record["status"], "APPROVED")
        self.assertEqual(record["history"][-1]["event"], "deferred")
        change_requests.tick()
        self.assertEqual(sum(value["event"] == "deferred" for value in self.ok(self.client.get(f"/api/change-control/requests/{created['id']}"))["history"]), 1)
        self.assertEqual(self.client.post(f"/api/change-control/requests/{created['id']}/execute", json={}).status_code, 423)
        self.assertEqual(self.client.post(f"/api/change-control/requests/{created['id']}/execute", json={"emergency": True}).status_code, 422)
        done = self.ok(self.client.post(f"/api/change-control/requests/{created['id']}/execute",
                                        json={"emergency": True, "emergencyReason": "Sev1 INC-9"}))
        self.assertEqual(done["status"], "COMPLETED", done)
        self.assertEqual(done["emergencyOverride"], "Sev1 INC-9")
        self.assertIn("change-request.freeze-override", [value["action"] for value in main.read_json(main.AUDIT_FILE, [])])

    def test_enforcement_requires_change_requests_for_protected_environments(self):
        production_item = self.deploy(environment="production")
        dev_item = self.deploy()
        self.ok(self.client.put("/api/change-control/policy", json={"protectedEnvironments": ["production"], "requiredApprovals": 0,
                                                                  "enforceDirectChanges": True, "requireTicket": False}))
        refused = self.client.post(f"/api/deployments/{production_item['id']}/restart")
        self.assertEqual(refused.status_code, 428, refused.text)
        self.ok(self.client.post(f"/api/deployments/{dev_item['id']}/restart"))
        self.ok(self.client.post(f"/api/deployments/{production_item['id']}/stop"))
        overridden = self.client.post(f"/api/deployments/{production_item['id']}/start", headers={"X-MINA-Change-Override": "outage"})
        self.assertEqual(overridden.status_code, 200, overridden.text)
        self.assertIn("change-policy.override", [value["action"] for value in main.read_json(main.AUDIT_FILE, [])])
        created = self.ok(self.change([{"deploymentId": production_item["id"], "action": "restart"}]))
        self.assertEqual(self.ok(self.client.post(f"/api/change-control/requests/{created['id']}/execute", json={}))["status"], "COMPLETED")


class ReleaseInsightTests(ChangeControlTestCase):
    def setUp(self):
        super().setUp()
        self.plane()
        self.upload("1.0.0")
        self.upload("1.1.0", extra_task=True, timeout="45")

    def test_package_diff_covers_tasks_properties_and_files_without_secret_values(self):
        diff = self.ok(self.client.get("/api/change-control/diff/packages?from=orders:1.0.0&to=orders:1.1.0"))
        tasks = {value["id"]: value for value in diff["tasks"]}
        self.assertEqual(tasks["audit"]["change"], "added")
        self.assertEqual(tasks["main"]["change"], "changed")
        self.assertIn("a2:log", tasks["main"]["activitiesAdded"])
        properties = {(value["environment"], value["key"]): value for value in diff["properties"]}
        self.assertEqual(properties[("dev", "timeout")]["from"], "30")
        self.assertEqual(properties[("dev", "timeout")]["to"], "45")
        self.assertEqual(properties[("production", "audit.url")]["change"], "added")
        self.assertTrue(any(value["path"] == "application/tasks/audit.json" and value["change"] == "added" for value in diff["files"]))
        self.assertTrue(diff["sameApplication"])
        self.assertEqual(self.client.get("/api/change-control/diff/packages?from=orders:9&to=orders:1.1.0").status_code, 404)

    def test_environment_comparison_flags_missing_blank_and_secret_values(self):
        item = self.deploy(version="1.1.0", environment="production", start=False)
        result = self.ok(self.client.get("/api/change-control/compare/environments?packageId=orders:1.1.0"))
        rows = {value["key"]: value for value in result["properties"]}
        self.assertEqual(rows["audit.url"]["missingIn"], ["dev"])
        self.assertEqual(rows["region"]["blankIn"], ["production"])
        self.assertTrue(rows["timeout"]["differs"])
        self.assertTrue(rows["DB_PASSWORD"]["secret"])
        self.assertIsNone(rows["DB_PASSWORD"]["values"]["dev"]["value"])
        self.assertEqual(result["deployments"][0]["deploymentId"], item["id"])
        self.assertEqual(result["deployments"][0]["missingSecrets"], [])
        self.assertEqual(self.client.get("/api/change-control/compare/environments?packageId=orders:1.1.0&environments=qa").status_code, 404)

    def test_release_history_diff_and_rollback_to_an_earlier_revision(self):
        item = self.deploy()
        upgrade = self.ok(self.change([{"deploymentId": item["id"], "action": "upgrade", "packageId": "orders:1.1.0"}]))
        self.ok(self.client.post(f"/api/change-control/requests/{upgrade['id']}/execute", json={}))
        self.assertEqual(self.stored(item["id"])["packageId"], "orders:1.1.0")
        history = self.ok(self.client.get(f"/api/change-control/releases/{item['id']}"))
        self.assertEqual([value["packageId"] for value in history["versions"]], ["orders:1.1.0", "orders:1.0.0"])
        first = history["revisions"][-1]
        self.assertEqual(first["state"]["packageId"], "orders:1.0.0")
        self.assertTrue(first["rollbackable"])
        self.assertEqual(len(history["changeRequests"]), 1)
        # The start revision has a partial snapshot; folding still knows its package version.
        start_revision = next(value for value in history["revisions"] if value["action"] == "deployment.start")
        self.assertEqual(start_revision["state"]["packageId"], "orders:1.0.0")
        diff = self.ok(self.client.get(f"/api/change-control/diff/revisions/{item['id']}?from={start_revision['revision']}&to=current"))
        self.assertIn("packageId", [value["field"] for value in diff["changes"]])
        self.assertEqual(diff["packageDiff"]["summary"]["tasksChanged"], 2)
        rollback = self.ok(self.change([{"deploymentId": item["id"], "action": "revert", "revision": start_revision["revision"]}]))
        plan = rollback["plan"][0]
        self.assertTrue(plan["eligible"], plan)
        done = self.ok(self.client.post(f"/api/change-control/requests/{rollback['id']}/execute", json={}))
        self.assertEqual(done["status"], "COMPLETED", done)
        self.assertEqual(self.stored(item["id"])["packageId"], "orders:1.0.0")
        self.assertIn("orders:1.1.0 → orders:1.0.0", done["results"][0]["detail"])

    def test_port_conflicts_are_reported_and_warned_in_dry_runs(self):
        self.upload("2.0.0", artifact="billing", app_id="billing", port="8080")
        self.upload("2.0.1", artifact="billing", app_id="billing", port="9090")
        orders = self.deploy()
        billing = self.deploy(version="2.0.0", artifact="billing", start=False)
        self.assertTrue(release_insight.port_key("http.port"))
        self.assertTrue(release_insight.port_key("listenPort"))
        self.assertFalse(release_insight.port_key("transport"))
        conflicts = self.ok(self.client.get("/api/change-control/conflicts"))
        self.assertEqual(conflicts["portConflicts"][0]["port"], 8080)
        self.assertEqual(conflicts["portConflicts"][0]["severity"], "warning")
        plan = self.ok(self.client.post("/api/change-control/plan", json={"actions": [{"deploymentId": billing["id"], "action": "start"}]}))
        self.assertTrue(plan["actions"][0]["portConflicts"])
        self.assertEqual(plan["actions"][0]["portConflicts"][0]["deploymentId"], orders["id"])
        upgrade = self.ok(self.client.post("/api/change-control/plan", json={"actions": [
            {"deploymentId": billing["id"], "action": "upgrade", "packageId": "billing:2.0.1"}]}))
        self.assertNotIn("portConflicts", upgrade["actions"][0])

    def test_compare_deployments_hides_secret_values(self):
        left = self.deploy(start=False)
        right = self.deploy(version="1.1.0", environment="production", start=False)
        result = self.ok(self.client.get(f"/api/change-control/compare/deployments?left={left['id']}&right={right['id']}"))
        fields = {value["field"] for value in result["changes"]}
        self.assertIn("packageId", fields)
        self.assertIn("environment", fields)
        self.assertNotIn("p", json.dumps(result["secretNames"]))
        self.assertNotIn("DB_PASSWORD", [value["key"] for value in result["properties"]])


class CalendarUnitTests(unittest.TestCase):
    def test_weekly_window_crossing_midnight(self):
        rule = {"kind": "weekly", "days": [4], "start": "22:00", "end": "06:00", "enabled": True}
        friday = datetime(2026, 12, 18, 23, 0, tzinfo=timezone.utc)  # a Friday
        start = friday - timedelta(days=1)
        intervals = change_control.weekly_intervals(rule, start, start + timedelta(days=3))
        self.assertEqual(intervals[0][0], datetime(2026, 12, 18, 22, 0, tzinfo=timezone.utc))
        self.assertEqual(intervals[0][1], datetime(2026, 12, 19, 6, 0, tzinfo=timezone.utc))
        saturday_morning = datetime(2026, 12, 19, 5, 0, tzinfo=timezone.utc)
        self.assertTrue(any(a <= saturday_morning < b for a, b in change_control.weekly_intervals(rule, saturday_morning, saturday_morning + timedelta(seconds=1))))
        self.assertFalse(any(a <= saturday_morning + timedelta(hours=2) < b for a, b in change_control.weekly_intervals(
            rule, saturday_morning + timedelta(hours=2), saturday_morning + timedelta(hours=2, seconds=1))))

    def test_scope_matching(self):
        rule = {"environments": ["Production"], "dataPlaneIds": ["p1"]}
        self.assertTrue(change_control.rule_scope_matches(rule, environment="production", plane_id="p1"))
        self.assertFalse(change_control.rule_scope_matches(rule, environment="dev", plane_id="p1"))
        self.assertFalse(change_control.rule_scope_matches(rule, environment="production", plane_id="p2"))
        self.assertTrue(change_control.rule_scope_matches({}, environment=None, plane_id=None))


if __name__ == "__main__":
    unittest.main()
