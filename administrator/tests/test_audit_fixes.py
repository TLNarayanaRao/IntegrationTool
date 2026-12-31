"""Regression tests for the 2026-12-18 product audit (Administrator rows)."""
import asyncio
import hashlib
import io
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient

from administrator.app import main
from administrator.app.compat import worker_environment
from administrator.agent.main import DeploymentFailure, PythonAgent, Settings

ROOT = Path(__file__).resolve().parents[2]


def package_bytes(version="1.2.3"):
    manifest = {
        "format": "mina-deployment", "formatVersion": 1,
        "artifact": "orders", "version": version, "applicationName": "Orders", "applicationId": "orders",
        "target": "on-prem", "environments": ["dev", "production"],
        "secretKeysByEnvironment": {"dev": ["DB_PASSWORD"], "production": ["DB_PASSWORD", "API_KEY"]},
        "starterTaskIds": ["main"], "includedTaskIds": ["main"],
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("application/project.json", json.dumps({"id": "orders", "properties": {"dev": [], "production": []}}))
        archive.writestr("application/tasks/main.json", json.dumps({"id": "main", "name": "Main", "kind": "starter", "activities": []}))
        archive.writestr("environments/dev.json", json.dumps([]))
        archive.writestr("environments/production.json", json.dumps([]))
    return output.getvalue()


class ControlPlaneAuditTests(unittest.TestCase):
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
        main.REVISIONS_FILE = root / "revisions.json"
        main.TELEMETRY_FILE = root / "telemetry-history.json"
        main.ALERTS_FILE, main.PROCESS_STATES_FILE = root / "alerts.json", root / "process-states.json"
        for name, value in (("API_KEY", "admin-test-key"), ("ALLOW_ADMIN_KEY_FOR_AGENTS", False),
                            ("ALLOW_DELIVERY_TEAMS_ON_LOCALHOST", False)):
            patcher = patch.object(main, name, value); patcher.start(); self.addCleanup(patcher.stop)
        main.RUNTIME_COMMAND = f'"{sys.executable}" -c "import time; time.sleep(60)"'
        self.client_context = TestClient(main.app, base_url="http://localhost", client=("127.0.0.1", 50000),
                                         headers={"X-Admin-Key": "admin-test-key"})
        self.client = self.client_context.__enter__()

    def tearDown(self):
        for deployment in main.read_json(main.DEPLOYMENTS_FILE, []):
            main.terminate_instances(deployment, force=True)
        self.client_context.__exit__(None, None, None)
        self.temporary.cleanup()

    def upload(self, body=None, overwrite=False):
        return self.client.post("/api/packages" + ("?overwrite=true" if overwrite else ""),
                                files={"file": ("orders.mpkg", body or package_bytes(), "application/zip")})

    def remote_plane(self, plane_id="remote", **extra):
        response = self.client.post("/api/data-planes", json={"id": plane_id, "name": plane_id, "type": "agent",
                                                              "namespaces": ["orders"], "provisionRuntime": True, **extra})
        self.assertEqual(response.status_code, 200, response.text)
        return {"X-Control-Plane-Key": response.json()["agentKey"]}

    def deploy(self, **target):
        self.assertIn(self.upload().status_code, (200, 409))
        body = {"packageId": "orders:1.2.3", "environment": "dev", "secrets": {"DB_PASSWORD": "fixture"}, **target}
        response = self.client.post("/api/deployments", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    # 1. XSS: agent-reported values are normalized before storage and rendering.
    def test_agent_reports_are_normalized_to_known_states_and_numbers(self):
        agent = self.remote_plane()
        item = self.deploy(dataPlaneId="remote", namespace="orders")
        self.client.post(f"/api/deployments/{item['id']}/start")
        hostile = 'x" onmouseover="alert(1)'
        report = self.client.post(f"/api/data-planes/remote/agent/deployments/{item['id']}/report", headers=agent, json={
            "state": "RUNNING", "runtimeGeneration": main.read_json(main.DEPLOYMENTS_FILE, [])[0]["runtimeGeneration"],
            "instances": [{"id": "abc-1", "state": hostile, "pid": "<b>1</b>", "threads": [{"pid": "x"}]}],
            "health": {"status": hostile, "message": "m", "source": hostile, "checks": [{"instanceId": "abc-1", "status": hostile}]},
            "logs": [{"instanceId": "abc-1", "lines": ["ok"]}]})
        self.assertEqual(report.status_code, 200, report.text)
        stored = main.read_json(main.DEPLOYMENTS_FILE, [])[0]
        self.assertEqual(stored["instances"][0]["state"], "UNKNOWN")
        self.assertNotIn("pid", stored["instances"][0])
        self.assertEqual(stored["healthReport"]["status"], "UNKNOWN")
        self.assertNotIn("source", stored["healthReport"])
        self.assertEqual(stored["healthReport"]["checks"][0]["status"], "UNKNOWN")
        bad_id = self.client.post(f"/api/data-planes/remote/agent/deployments/{item['id']}/report", headers=agent,
                                  json={"instances": [{"id": '"><img src=x>'}]})
        self.assertEqual(bad_id.status_code, 422)
        # Older stored reports are re-validated when read.
        self.assertEqual(main.deployment_health({"state": "RUNNING", "dataPlaneId": "remote",
                                                 "healthReport": {"status": hostile, "checkedAt": main.now()}})["status"], "UNKNOWN")
        heartbeat = self.client.post("/api/data-planes/remote/heartbeat", headers=agent, json={
            "cpuPercent": "<img src=x onerror=alert(1)>", "memoryPercent": 40, "agentVersion": "<b>" * 100,
            "telemetry": {"system": {"cpuPercent": "<svg>", "diskPercent": 12.5},
                          "execution": {"tasks": [{"name": "<i>t</i>", "total": "<b>", "completed": 2}]}}})
        self.assertEqual(heartbeat.status_code, 200, heartbeat.text)
        plane = heartbeat.json()
        self.assertIsNone(plane["cpuPercent"])
        self.assertEqual(plane["memoryPercent"], 40)
        self.assertLessEqual(len(plane["agentVersion"]), 64)
        self.assertEqual(plane["telemetry"]["system"], {"diskPercent": 12.5})
        self.assertEqual(plane["telemetry"]["execution"]["tasks"][0]["total"], 0)

    @unittest.skipUnless(shutil.which("node"), "node is required to evaluate admin.js helpers")
    def test_admin_console_status_class_and_inline_handlers_are_escaped(self):
        source = (ROOT / "administrator/web/admin.js").read_text(encoding="utf-8")
        status = re.search(r"function status\(value\)\{.*?\}(?=\r?\nfunction panel)", source, re.S).group(0)
        helpers = re.search(r"const q=s=>.*?jsArg=v=>esc\(JSON\.stringify\(String\(v\?\?''\)\)\);", source, re.S).group(0)
        script = helpers + "\n" + status + "\nconsole.log(JSON.stringify([status('x\" onmouseover=\"alert(1)'),status('RUNNING'),jsArg(\"a');alert(1);('\")]))"
        output = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(output[0], '<span class="state unknown">x&quot; onmouseover=&quot;alert(1)</span>')
        self.assertEqual(output[1], '<span class="state running">RUNNING</span>')
        self.assertEqual(output[2], '&quot;a&#39;);alert(1);(&#39;&quot;')
        self.assertIsNone(re.search(r"on[a-z]+=\"[^\"]*'\$\{(?:esc\(|x\.)", source))

    # 2. Tenant isolation on the localhost plane.
    def test_delivery_teams_cannot_use_localhost_without_explicit_opt_in(self):
        team = {"id": "delivery-a", "name": "Delivery A", "namespaceScopes": [{"dataPlaneId": "localhost", "namespace": "default"}]}
        refused = self.client.post("/api/teams", json=team)
        self.assertEqual(refused.status_code, 400)
        self.assertIn("MINA_ADMIN_ALLOW_DELIVERY_TEAMS_ON_LOCALHOST", refused.json()["detail"])
        with patch.object(main, "ALLOW_DELIVERY_TEAMS_ON_LOCALHOST", True):
            self.assertEqual(self.client.post("/api/teams", json=team).status_code, 200)
            self.assertTrue(main.team_can_use_namespace("delivery-a", "localhost", "default"))
        # Scopes saved while opted in stop working once the switch is off.
        self.assertFalse(main.team_can_use_namespace("delivery-a", "localhost", "default"))
        self.assertTrue(main.team_can_use_namespace(main.TECHNOLOGY_TEAM_ID, "localhost", "default"))

    def test_worker_environment_drops_control_plane_settings(self):
        values = {"MINA_ADMIN_DATA_DIR": "/srv/mina", "FABRIC_ADMIN_WEB": "/srv/web", "MINA_ADMIN_TEAM_TOKEN_DAYS": "1", "KEEP": "1"}
        with patch.dict(os.environ, values):
            environment = worker_environment()
        self.assertEqual(environment["KEEP"], "1")
        self.assertFalse([name for name in environment if name.upper().startswith(("MINA_ADMIN_", "FABRIC_ADMIN_"))])

    # 3. Required secrets are re-checked by restore, revert and start.
    def test_restore_of_undeployed_deployment_requires_secrets(self):
        item = self.deploy()
        path = f"/api/deployments/{item['id']}"
        self.assertEqual(self.client.post(f"{path}/undeploy").status_code, 200)
        backup = self.client.get(f"{path}/backup").content
        refused = self.client.post(f"{path}/restore", files={"file": ("backup.zip", backup, "application/zip")})
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertIn("DB_PASSWORD", refused.json()["detail"])
        self.assertEqual(self.client.get(path).json()["state"], "UNDEPLOYED")
        unknown = self.client.post(f"{path}/restore", files={"file": ("backup.zip", backup, "application/zip")},
                                   data={"secrets": json.dumps({"OTHER": "x"})})
        self.assertEqual(unknown.status_code, 400)
        restored = self.client.post(f"{path}/restore", files={"file": ("backup.zip", backup, "application/zip")},
                                    data={"secrets": json.dumps({"DB_PASSWORD": "restored"})})
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(main.deployment_secret_values(item["id"]), {"DB_PASSWORD": "restored"})

    def test_revert_and_start_refuse_missing_secrets(self):
        item = self.deploy()
        path = f"/api/deployments/{item['id']}"
        production = self.client.put(f"{path}/configuration", json={"environment": "production", "secrets": {"API_KEY": "k"}, "redeploy": False})
        self.assertEqual(production.status_code, 200, production.text)
        self.assertEqual(self.client.put(f"{path}/configuration", json={"environment": "dev", "redeploy": False}).status_code, 200)
        main.save_deployment_secrets(item["id"], {"DB_PASSWORD": "fixture"})
        reverted = self.client.post(f"{path}/revert", json={"revision": production.json()["revision"]})
        self.assertEqual(reverted.status_code, 409, reverted.text)
        self.assertIn("API_KEY", reverted.json()["detail"])
        self.assertEqual(self.client.get(path).json()["environment"], "dev")
        main.save_deployment_secrets(item["id"], {})
        started = self.client.post(f"{path}/start")
        self.assertEqual(started.status_code, 409, started.text)
        self.assertEqual(self.client.get(path).json()["state"], "DEPLOYED")

    # 4. Lifecycle writes are serialized; rolling redeploys do not hold the lock.
    def test_rolling_redeploy_waits_for_workers_outside_the_state_lock(self):
        self.enterContext(patch('administrator.app.deployment_health.LAUNCH_SECONDS', 0))  # this worker command sends no heartbeat
        item = self.deploy()
        path = f"/api/deployments/{item['id']}"
        self.assertEqual(self.client.post(f"{path}/start").status_code, 200)
        observed = {}

        def roll(working, previous, old_secrets):
            acquired = []
            thread = threading.Thread(target=lambda: acquired.append(main.STATE_LOCK.acquire(timeout=2) and (main.STATE_LOCK.release() or True)))
            thread.start(); thread.join()
            observed["lockFree"] = acquired == [True]
            stored = next(value for value in main.read_json(main.DEPLOYMENTS_FILE, []) if value["id"] == item["id"])
            observed["token"] = bool(stored.get("rolloutToken"))
            try:
                main.require_no_rollout(stored)
            except main.HTTPException as error:
                observed["blocked"] = error.status_code
            return True

        with patch.object(main, "roll_local_workers", side_effect=roll):
            result = self.client.put(f"{path}/configuration", json={"rolling": True, "redeploy": True})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(observed, {"lockFree": True, "token": True, "blocked": 409})
        stored = self.client.get(path).json()
        self.assertNotIn("rolloutToken", stored)
        self.assertEqual(stored["message"], "Rolling redeploy completed")

    def test_read_modify_write_routes_are_serialized(self):
        for function in (main.provision_capability, main.update_capability, main.deprovision_capability,
                         main.create_resource, main.delete_resource, main.create_principal, main.update_principal,
                         main.create_alert, main.delete_alert, main.list_alerts):
            self.assertTrue(hasattr(function, "__wrapped__"), function.__name__)

    def test_unregister_removes_team_scopes_for_the_plane(self):
        self.remote_plane("shared", namespaces=["orders", "billing"])
        team = {"id": "delivery-a", "name": "Delivery A", "namespaceScopes": [{"dataPlaneId": "shared", "namespace": "orders"}]}
        self.assertEqual(self.client.post("/api/teams", json=team).status_code, 200)
        self.assertEqual(self.client.delete("/api/data-planes/shared").status_code, 200)
        saved = next(value for value in main.read_json(main.TEAMS_FILE, []) if value["id"] == "delivery-a")
        self.assertEqual(saved["namespaceScopes"], [])
        self.assertEqual(self.client.delete("/api/data-planes/shared").status_code, 404)

    # 5. Redeploy reaches remote planes; package versions are not overwritten in place.
    def test_profile_redeploy_bumps_remote_generation_and_package_revision(self):
        agent = self.remote_plane()
        item = self.deploy(dataPlaneId="remote", namespace="orders")
        self.client.post(f"/api/deployments/{item['id']}/start")
        before = self.client.get("/api/data-planes/remote/agent/deployments", headers=agent).json()[0]
        self.assertTrue(before["packageRevision"])
        updated = self.client.put("/api/packages/orders/1.2.3/environments/dev", json={"values": [{"key": "region", "value": "eu"}], "redeploy": True})
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["redeployed"], [item["id"]])
        after = self.client.get("/api/data-planes/remote/agent/deployments", headers=agent).json()[0]
        self.assertNotEqual(before["runtimeGeneration"], after["runtimeGeneration"])
        self.assertNotEqual(before["packageRevision"], after["packageRevision"])

    def test_package_versions_need_explicit_overwrite_and_no_active_deployments(self):
        self.assertEqual(self.upload().status_code, 200)
        duplicate = self.upload()
        self.assertEqual(duplicate.status_code, 409)
        self.assertIn("already exists", duplicate.json()["detail"])
        self.assertEqual(self.upload(overwrite=True).status_code, 200)
        self.deploy()
        in_use = self.upload(overwrite=True)
        self.assertEqual(in_use.status_code, 409)
        self.assertIn("active deployment", in_use.json()["detail"])

    # 7. Agent routes accept only the plane's agent key.
    def test_admin_key_is_not_an_agent_credential_unless_migration_is_enabled(self):
        agent = self.remote_plane()
        self.assertEqual(self.client.post("/api/data-planes/remote/heartbeat", json={}).status_code, 403)
        self.assertEqual(self.client.get("/api/data-planes/remote/agent/deployments").status_code, 403)
        self.assertEqual(self.client.post("/api/data-planes/remote/heartbeat", headers=agent, json={}).status_code, 200)
        with patch.object(main, "ALLOW_ADMIN_KEY_FOR_AGENTS", True):
            self.assertEqual(self.client.post("/api/data-planes/remote/heartbeat", json={}).status_code, 200)

    # 8. Move applies placement policy.
    def test_move_checks_paused_machines_environment_and_capacity(self):
        self.remote_plane("paused", acceptDeployments=False)
        self.remote_plane("qa-only", environments=["qa"])
        self.remote_plane("tiny", capacity=1)
        item = self.deploy(instances=2)
        path = f"/api/deployments/{item['id']}/move"
        for plane, message in (("paused", "paused"), ("qa-only", "environment"), ("tiny", "slots")):
            moved = self.client.post(path, json={"dataPlaneId": plane, "namespace": "orders"})
            self.assertEqual(moved.status_code, 409, moved.text)
            self.assertIn(message, moved.json()["detail"])
        self.remote_plane("roomy")
        self.assertEqual(self.client.post(path, json={"dataPlaneId": "roomy", "namespace": "orders"}).status_code, 200)

    # Re-review R2: packageRevision follows content and the deployment's own redeploys only.
    def test_profile_edit_without_redeploy_does_not_restart_remote_deployments(self):
        agent = self.remote_plane()
        dev = self.deploy(dataPlaneId="remote", namespace="orders")
        production = self.client.post("/api/deployments", json={
            "packageId": "orders:1.2.3", "environment": "production", "dataPlaneId": "remote", "namespace": "orders",
            "secrets": {"DB_PASSWORD": "p", "API_KEY": "k"}}).json()
        for item in (dev, production):
            self.assertEqual(self.client.post(f"/api/deployments/{item['id']}/start").status_code, 200)
        listing = lambda: {value["id"]: value for value in self.client.get("/api/data-planes/remote/agent/deployments", headers=agent).json()}
        before = listing()
        saved = self.client.put("/api/packages/orders/1.2.3/environments/dev", json={"values": [{"key": "region", "value": "eu"}], "redeploy": False})
        self.assertEqual(saved.status_code, 200, saved.text)
        after = listing()
        for deployment_id in (dev["id"], production["id"]):
            self.assertEqual(before[deployment_id]["packageRevision"], after[deployment_id]["packageRevision"])
            self.assertEqual(before[deployment_id]["runtimeGeneration"], after[deployment_id]["runtimeGeneration"])
        self.assertTrue(after[dev["id"]].get("configurationPending"))
        self.assertFalse(after[production["id"]].get("configurationPending"))
        redeployed = self.client.put("/api/packages/orders/1.2.3/environments/dev", json={"values": [{"key": "region", "value": "us"}], "redeploy": True})
        self.assertEqual(redeployed.json()["redeployed"], [dev["id"]])
        final = listing()
        self.assertNotEqual(after[dev["id"]]["packageRevision"], final[dev["id"]]["packageRevision"])
        self.assertEqual(after[production["id"]]["packageRevision"], final[production["id"]]["packageRevision"])
        self.assertEqual(after[production["id"]]["runtimeGeneration"], final[production["id"]]["runtimeGeneration"])

    # Re-review R4: process start/stop and request authentication do not hold STATE_LOCK.
    def test_lifecycle_process_work_runs_outside_the_state_lock(self):
        item = self.deploy()
        path = f"/api/deployments/{item['id']}"
        observed = []
        real_start, real_stop = main.start_instances, main.terminate_instances

        def lock_free():
            acquired = []
            thread = threading.Thread(target=lambda: acquired.append(main.STATE_LOCK.acquire(timeout=2) and (main.STATE_LOCK.release() or True)))
            thread.start(); thread.join()
            stored = next(value for value in main.read_json(main.DEPLOYMENTS_FILE, []) if value["id"] == item["id"])
            observed.append((acquired == [True], bool(stored.get("rolloutToken"))))

        def start(target): lock_free(); return real_start(target)
        def stop(target, force=False): lock_free(); return real_stop(target, force)
        with patch.object(main, "start_instances", side_effect=start), patch.object(main, "terminate_instances", side_effect=stop):
            self.assertEqual(self.client.post(f"{path}/start").status_code, 200)
            self.assertEqual(self.client.post(f"{path}/stop").status_code, 200)
        self.assertEqual(observed, [(True, True), (True, True)])
        stored = self.client.get(path).json()
        self.assertEqual(stored["state"], "STOPPED")
        self.assertNotIn("rolloutToken", stored)

    def test_authentication_and_package_inspection_run_off_the_event_loop(self):
        calls = {}
        def on_loop():
            try:
                asyncio.get_running_loop(); return True
            except RuntimeError:
                return False
        real_identity, real_inspect = main.resolve_identity, main.inspect_archive
        def identity(request):
            calls["identity"] = on_loop(); return real_identity(request)
        def inspect(body):
            calls["inspect"] = on_loop(); return real_inspect(body)
        with patch.object(main, "resolve_identity", side_effect=identity), patch.object(main, "inspect_archive", side_effect=inspect):
            self.assertEqual(self.upload().status_code, 200)
        self.assertEqual(calls, {"identity": False, "inspect": False})

    # Re-review R5: a version revert works when a rolling upgrade is not possible.
    def test_version_revert_without_rolling_for_remote_and_stopped_deployments(self):
        self.remote_plane()
        self.assertEqual(self.upload(package_bytes("1.3.0")).status_code, 200)
        remote = self.deploy(dataPlaneId="remote", namespace="orders")
        local = self.deploy()
        self.assertEqual(self.client.post(f"/api/deployments/{remote['id']}/start").status_code, 200)
        for item in (remote, local):
            generation = self.client.get(f"/api/deployments/{item['id']}").json().get("runtimeGeneration")
            revision = main.record_revision("deployment", item["id"], "deployment.configuration",
                                            {"packageId": "orders:1.3.0", "environment": "dev", "instances": 1},
                                            actor="test", team_id=main.TECHNOLOGY_TEAM_ID)
            reverted = self.client.post(f"/api/deployments/{item['id']}/revert", json={"revision": revision["revision"]})
            self.assertEqual(reverted.status_code, 200, reverted.text)
            stored = self.client.get(f"/api/deployments/{item['id']}").json()
            self.assertEqual(stored["packageId"], "orders:1.3.0")
            if item is remote:
                self.assertEqual(stored["state"], "RUNNING")
                self.assertNotEqual(stored["runtimeGeneration"], generation)
            else:
                self.assertEqual(stored["state"], "DEPLOYED")

    # Re-review R6: teams that already had a localhost scope remain editable.
    def test_existing_localhost_scope_is_grandfathered_on_team_update(self):
        self.remote_plane()
        main.write_json(main.TEAMS_FILE, [*main.read_json(main.TEAMS_FILE, []), {
            "id": "legacy", "name": "Legacy", "kind": "delivery", "status": "ACTIVE", "controlPlaneAccess": False,
            "namespaceScopes": [{"dataPlaneId": "localhost", "namespace": "default"}]}])
        scopes = [{"dataPlaneId": "localhost", "namespace": "default"}, {"dataPlaneId": "remote", "namespace": "orders"}]
        updated = self.client.put("/api/teams/legacy", json={"name": "Legacy renamed", "namespaceScopes": scopes})
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertFalse(main.team_can_use_namespace("legacy", "localhost", "default"))
        created = self.client.post("/api/teams", json={"id": "fresh", "name": "Fresh", "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "orders"}]})
        self.assertEqual(created.status_code, 409)  # remote/orders is now isolated for Legacy
        added = self.client.put("/api/teams/legacy", json={"name": "Legacy", "namespaceScopes": scopes[1:]})
        self.assertEqual(added.status_code, 200, added.text)
        readded = self.client.put("/api/teams/legacy", json={"name": "Legacy", "namespaceScopes": scopes})
        self.assertEqual(readded.status_code, 400)

    # Re-review R7: planes registered before agent keys keep working with the admin key.
    def test_legacy_plane_without_agent_key_accepts_admin_key_with_warning(self):
        self.remote_plane("legacy")
        machines = main.read_json(main.MACHINES_FILE, [])
        for machine in machines:
            if machine["id"] == "legacy": machine.pop("agentKeyHash")
        main.write_json(main.MACHINES_FILE, machines)
        self.assertEqual(self.client.post("/api/data-planes/legacy/heartbeat", json={}).status_code, 200)
        self.assertEqual(self.client.get("/api/data-planes/legacy/agent/deployments").status_code, 200)
        plane = next(value for value in self.client.get("/api/data-planes").json() if value["id"] == "legacy")
        self.assertIn("agent key", plane["agentKeyWarning"])
        key = self.client.post("/api/data-planes/legacy/agent-key").json()["agentKey"]
        self.assertEqual(self.client.post("/api/data-planes/legacy/heartbeat", json={}).status_code, 403)
        self.assertEqual(self.client.post("/api/data-planes/legacy/heartbeat", headers={"X-Control-Plane-Key": key}, json={}).status_code, 200)
        plane = next(value for value in self.client.get("/api/data-planes").json() if value["id"] == "legacy")
        self.assertNotIn("agentKeyWarning", plane)

    # Re-review R10: a rollout that lost its claim keeps the restored old workers.
    def test_rolling_conflict_restores_secrets_and_keeps_restored_workers(self):
        self.enterContext(patch('administrator.app.deployment_health.LAUNCH_SECONDS', 0))  # this worker command sends no heartbeat
        item = self.deploy()
        path = f"/api/deployments/{item['id']}"
        self.assertEqual(self.client.post(f"{path}/start").status_code, 200)

        def roll(working, previous, old_secrets):
            deployments = main.read_json(main.DEPLOYMENTS_FILE, [])
            next(value for value in deployments if value["id"] == item["id"])["rolloutToken"] = "someone-else"
            main.write_json(main.DEPLOYMENTS_FILE, deployments)
            return False

        with patch.object(main, "roll_local_workers", side_effect=roll), patch.object(main, "terminate_instances") as terminate:
            result = self.client.put(f"{path}/configuration", json={"rolling": True, "redeploy": True, "secrets": {"DB_PASSWORD": "new"}})
        self.assertEqual(result.status_code, 409, result.text)
        self.assertIn("previous workers were restored", result.json()["detail"])
        terminate.assert_not_called()
        self.assertEqual(main.deployment_secret_values(item["id"]), {"DB_PASSWORD": "fixture"})

    # 9. Low-severity items.
    def test_new_team_tokens_expire_by_default(self):
        self.remote_plane()
        team = self.client.post("/api/teams", json={"id": "delivery-a", "name": "Delivery A", "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "orders"}],
                                                    "initialAccessKey": {"name": "First"}}).json()
        self.assertTrue(team["initialAccessKey"]["expiresAt"])
        self.assertIsNotNone(main.token_expiry(team["initialAccessKey"]["expiresAt"]).tzinfo)
        legacy = {"id": "legacy", "teamId": "delivery-a", "tokenHash": main.token_hash("ifcp_legacy"), "status": "ACTIVE", "roles": ["Application Viewer"]}
        main.write_json(main.TOKENS_FILE, [*main.read_json(main.TOKENS_FILE, []), legacy])
        self.assertEqual(self.client.get("/api/session", headers={"X-Admin-Key": "", "X-Control-Plane-Key": "ifcp_legacy"}).status_code, 200)

    def test_admin_console_has_sign_out(self):
        page = (ROOT / "administrator/web/index.html").read_text(encoding="utf-8")
        script = (ROOT / "administrator/web/admin.js").read_text(encoding="utf-8")
        self.assertIn('id="signOut"', page)
        self.assertIn("q('#signOut')?.addEventListener('click',async()=>{", script)
        handler = script[script.index("q('#signOut')?.addEventListener"):].split("\n", 1)[0]
        # Directory sessions are revoked on the server; the stored credential is always forgotten.
        self.assertIn("/api/auth/logout", handler)
        self.assertIn("localStorage.removeItem('mina-control-plane-key')", handler)


class Response:
    def __init__(self, body, digest):
        self.content, self.headers = body, ({"x-mina-package-sha256": digest} if digest is not None else {})


class AgentAuditTests(unittest.TestCase):
    def agent(self, folder, mode="local"):
        return PythonAgent(Settings("https://control.example", "mina-agent_unit", "remote", mode=mode, state_dir=Path(folder),
                                    namespaces=("orders",)))

    def test_python_agent_requires_and_verifies_package_digest(self):
        body = b"package"
        with tempfile.TemporaryDirectory() as folder:
            agent = self.agent(folder)
            for digest, message in ((None, "did not send"), ("", "did not send"), ("0" * 64, "mismatch")):
                async def request(*_args, **_kwargs): return Response(body, digest)
                agent._request = request
                with self.subTest(digest=digest), self.assertRaisesRegex(ValueError, message):
                    asyncio.run(agent._package({"id": "11111111-2222"}))
            async def request(*_args, **_kwargs): return Response(body, hashlib.sha256(body).hexdigest())
            agent._request = request
            self.assertEqual(asyncio.run(agent._package({"id": "11111111-2222"}))[0], body)
            asyncio.run(agent.close())

    def test_revision_annotation_is_keyed_and_tracks_package_revision(self):
        values = {"packageId": "orders:1", "secrets": {"DB_PASSWORD": "guessable"}}
        with tempfile.TemporaryDirectory() as folder:
            agent = self.agent(folder)
            keyed = agent._revision(values)
            self.assertNotEqual(keyed, hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest())
            self.assertNotEqual(keyed, agent._revision({**values, "packageRevision": "two"}))
            asyncio.run(agent.close())

    def test_kubernetes_agent_deletes_stopped_and_unlisted_but_not_failed_workloads(self):
        from kubernetes.client.exceptions import ApiException
        with tempfile.TemporaryDirectory() as folder:
            agent = self.agent(folder, "kubernetes")
            core, apps = Mock(), Mock()
            core.delete_namespaced_secret.side_effect = ApiException(status=404)
            entry = lambda deployment_id: SimpleNamespace(metadata=SimpleNamespace(labels={"mina-deployment": deployment_id}))
            apps.list_namespaced_deployment.return_value = SimpleNamespace(items=[entry("kept-1"), entry("gone-1")])
            core.list_namespaced_secret.return_value = SimpleNamespace(items=[entry("orphan-secret")])
            core.list_namespaced_service.return_value = SimpleNamespace(items=[])
            agent._k8s = (core, apps)
            asyncio.run(agent._reconcile_kubernetes({"id": "failed-1", "state": "FAILED", "namespace": "orders"}))
            apps.delete_namespaced_deployment.assert_not_called()
            asyncio.run(agent._reconcile_kubernetes({"id": "stopped-1", "state": "STOPPED", "namespace": "orders"}))
            apps.delete_namespaced_deployment.assert_called_with("mina-stopped-1", "orders")
            apps.delete_namespaced_deployment.reset_mock()
            asyncio.run(agent._cleanup_kubernetes({"kept-1"}))
            deleted = sorted(call.args[0] for call in apps.delete_namespaced_deployment.call_args_list)
            self.assertEqual(deleted, ["mina-gone-1", "mina-orphan-secret"])
            selector = apps.list_namespaced_deployment.call_args.kwargs["label_selector"]
            self.assertIn("mina-data-plane=remote", selector)
            asyncio.run(agent.close())

    def test_transient_reconcile_error_keeps_state_and_workload(self):
        with tempfile.TemporaryDirectory() as folder:
            agent = self.agent(folder, "kubernetes")
            posts = []
            listing = [{"id": "run-1", "state": "RUNNING", "namespace": "orders", "runtimeGeneration": "g1",
                        "pythonSource": {"entrypoint": "application/main.py"}},
                       {"id": "bad-1", "state": "FAILED", "namespace": "orders",
                        "pythonSource": {"entrypoint": "application/main.py"}}]
            async def request(method, path, **kwargs):
                posts.append((method, path, kwargs.get("json")))
                return SimpleNamespace(json=lambda: listing)
            agent._request = request
            agent._heartbeat = AsyncMock()
            agent._reconcile_kubernetes = AsyncMock(side_effect=RuntimeError("API server unavailable"))
            agent._cleanup_kubernetes = AsyncMock()
            asyncio.run(agent.once())
            reports = [body for method, path, body in posts if path.endswith("/report")]
            self.assertEqual(len(reports), 2)
            for body in reports:
                self.assertNotIn("state", body)
                self.assertNotIn("instances", body)
                self.assertEqual(body["health"]["status"], "DEGRADED")
            self.assertEqual(agent._cleanup_kubernetes.call_args.args[0], {"run-1", "bad-1"})
            agent._reconcile_kubernetes = AsyncMock(side_effect=DeploymentFailure("Namespace not permitted"))
            posts.clear(); asyncio.run(agent.once())
            self.assertEqual([body["state"] for method, path, body in posts if path.endswith("/report")], ["FAILED", "FAILED"])
            asyncio.run(agent.close())

    def test_plane_label_is_unique_for_long_ids(self):
        with tempfile.TemporaryDirectory() as folder:
            labels = set()
            for suffix in ("a", "b"):
                agent = PythonAgent(Settings("https://c", "k", "p" * 70 + suffix, mode="kubernetes",
                                             state_dir=Path(folder), namespaces=("orders",)))
                label = agent._plane_label(); labels.add(label)
                self.assertLessEqual(len(label), 63)
                self.assertRegex(label, r"^[A-Za-z0-9][A-Za-z0-9_.-]*[A-Za-z0-9]$")
                asyncio.run(agent.close())
            self.assertEqual(len(labels), 2)
            self.assertEqual(self.agent(folder)._plane_label(), "remote")


class LinuxAgentAuditTests(unittest.TestCase):
    def load(self, ini_text, **environment):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        ini = root / "agent.ini"
        ini.write_text(ini_text, encoding="utf-8")
        values = {"MINA_CONFIG_FILE": str(ini), "MINA_INSTALL_ROOT": str(root), "MINA_AGENT_ROOT": str(root / "state"),
                  "MINA_AGENT_KEY": "", "ADMIN_KEY": "", "CONTROL_PLANE_URL": "", "MINA_ALLOW_INSECURE_HTTP": "",
                  "MINA_AGENT_ALLOW_ADMIN_KEY": "", **environment}
        with patch.dict(os.environ, values):
            for name, value in values.items():
                if not value: os.environ.pop(name, None)
            return runpy.run_path(str(ROOT / "scripts/linux/remote-data-plane-agent.py"))

    def test_linux_agent_defaults_to_https_and_refuses_plain_http(self):
        agent = self.load("[control-plane]\n[data-plane]\nid=qa\nagent_key=mina-agent_x\n")
        self.assertTrue(agent["BASE"].startswith("https://"))
        self.assertEqual(agent["check_transport"]([]), "mina-agent_x")
        insecure = self.load("[control-plane]\ncontrol_plane_url=http://cp.example:19080\n[data-plane]\nid=qa\nagent_key=mina-agent_x\n")
        with self.assertRaisesRegex(SystemExit, "plain HTTP"):
            insecure["check_transport"]([])
        self.assertEqual(insecure["check_transport"](["--allow-insecure-http"]), "mina-agent_x")

    def test_linux_agent_does_not_fall_back_to_admin_key(self):
        agent = self.load("[control-plane]\nadmin_key=owner\n[data-plane]\nid=qa\n")
        self.assertEqual(agent["KEY"], "")
        self.assertEqual(agent["check_transport"]([]), "")
        self.assertEqual(agent["check_transport"](["--allow-admin-key"]), "owner")

    def test_linux_agent_verifies_package_digest_and_redownloads_changed_revision(self):
        agent = self.load("[control-plane]\n[data-plane]\nid=qa\nagent_key=mina-agent_x\n")
        body = io.BytesIO()
        with zipfile.ZipFile(body, "w") as archive:
            archive.writestr("application/project.json", "{}")
        blob = body.getvalue()
        namespace = agent["start"].__globals__
        with patch.dict(namespace, {"call_response": Mock(return_value=(blob, {}))}):
            with self.assertRaisesRegex(RuntimeError, "digest"):
                namespace["download_package"]("qa-1")
        fetch = Mock(return_value=(blob, {"x-mina-package-sha256": hashlib.sha256(blob).hexdigest()}))
        process = Mock(pid=1); process.poll.return_value = None
        deployment = {"id": "qa-1", "state": "RUNNING", "environment": "qa", "runtimeGeneration": "g", "packageRevision": "one"}
        with patch.dict(namespace, {"call_response": fetch, "json_call": Mock()}), \
                patch.object(subprocess, "Popen", return_value=process), patch("os.killpg", create=True):
            namespace["reconcile"]([deployment])
            namespace["reconcile"]([deployment])
            self.assertEqual(fetch.call_count, 1)
            namespace["reconcile"]([{**deployment, "packageRevision": "two"}])
            self.assertEqual(fetch.call_count, 2)


if __name__ == "__main__":
    unittest.main()
