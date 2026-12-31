"""Control Plane runtime operations (/api/runtime-ops/*) end to end.

A real Python Data Plane agent (administrator/agent) talks to the Control Plane
through the FastAPI test client and runs real worker processes from an
uploaded package. The package's ``application/main.py`` is a small stand-in for
the exported engine that implements the same contract as
``backend/app/raw_python_support/runtime_ops.py``: it writes a failed job to
``MINA_FAILED_JOBS_DIR``, reports status with the applied control revision to
``MINA_RUNTIME_STATUS_FILE`` and answers ``--replay-file``. The real engine
contract is covered by backend/tests/test_cp_engine_hooks.py.
"""
import asyncio
import io
import json
import sqlite3
import sys
import tempfile
import time
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from administrator.agent.main import PythonAgent, Settings
from administrator.app import (activity_metrics, alert_rules, failed_jobs, main, ops_common, production, prod_common,
                               runbooks, runtime_commands, runtime_ops, schedules)

FAKE_ENGINE = r'''
import json, os, sys, time, uuid, pathlib

def write(path, value):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name('.' + path.name + '.' + uuid.uuid4().hex + '.tmp')
    temporary.write_text(json.dumps(value), encoding='utf-8')
    os.replace(temporary, path)

arguments = sys.argv[1:]
if '--replay-file' in arguments:
    job = json.load(open(arguments[arguments.index('--replay-file') + 1], encoding='utf-8'))
    with open(pathlib.Path.cwd().parent / 'runs.log', 'a', encoding='utf-8') as stream:
        stream.write(json.dumps({'taskId': job.get('taskId'), 'entry': job.get('entryActivityId'), 'mode': job.get('mode'),
                                 'input': job.get('input'), 'hooks': [key for key in ('MINA_CONTROL_FILE', 'MINA_FAILED_JOBS_DIR') if os.environ.get(key)],
                                 'secretFile': bool(os.environ.get('MINA_SECRET_FILE'))}) + '\n')
    if isinstance(job.get('input'), dict) and job['input'].get('fail'):
        print(json.dumps({'status': 'failed', 'correlationId': 'order-42', 'fault': {'message': 'Partner still down', 'faultCode': 'E503'}}))
        sys.exit(4)
    if job.get('mode') == 'store':
        action = job['input']['action']
        if job['input'].get('storeName') == 'missing':
            print(json.dumps({'status': 'failed', 'fault': {'message': 'Message store missing does not exist', 'faultCode': 'STORE_NOT_FOUND'}}))
            sys.exit(4)
        print(json.dumps({'status': 'completed', 'output': {'action': action, 'items': [{'preview': 'STORE-' + 'CONTENT-1'}]}}))
        sys.exit(0)
    print(json.dumps({'status': 'completed', 'correlationId': 'order-42', 'durationMs': 3.5, 'output': {'echo': job.get('input')}}))
    sys.exit(0)

failed = os.environ.get('MINA_FAILED_JOBS_DIR')
if failed:
    write(pathlib.Path(failed) / ('20261219T000000-' + uuid.uuid4().hex + '.json'), {
        'id': uuid.uuid4().hex, 'format': 'mina-failed-job', 'taskId': 'orders', 'taskName': 'Orders', 'starterType': 'jms',
        'entryActivityId': 'receive', 'mode': 'event', 'correlationId': 'order-42', 'runId': 'run-1', 'failedAt': '2026-12-19T00:00:00+00:00',
        'fault': {'message': 'Partner endpoint rejected the order', 'faultCode': 'E503', 'activityId': 'send', 'stack': 'dropped'},
        'inputEncoding': 'json', 'input': {'order': 42, 'marker': 'PAYLOAD-MARKER-123'}, 'inputBytes': 40})
while True:
    revision = None
    try:
        revision = json.loads(open(os.environ['MINA_CONTROL_FILE'], encoding='utf-8').read()).get('revision')
        paused = json.loads(open(os.environ['MINA_CONTROL_FILE'], encoding='utf-8').read())['starters'].get('orders', {}).get('paused', False)
    except Exception:
        paused = False
    if os.environ.get('MINA_RUNTIME_STATUS_FILE'):
        write(os.environ['MINA_RUNTIME_STATUS_FILE'], {'instanceId': os.environ.get('MINA_INSTANCE_ID'), 'pid': os.getpid(),
              'updatedAt': '2026-12-19T00:00:00+00:00', 'controlRevision': revision,              
              'stores': {'stores': [{'name': 'orders-out', 'active': False, 'waiting': 2, 'failed': 'x', 'reason': 'down', 'secret': 'EVIL'}, 7],
                         'golden': [{'domain': 'customer', 'records': 5, 'quarantined': 1}]},
              'endpoints': [{'endpoint': 'https://a.example', 'error': 'refused', 'retryInSeconds': 9, 'failures': 1}],
              'starters': {'orders': {'type': 'jms', 'paused': paused, 'inFlight': 1, 'admitted': 7, 'completed': 6, 'failed': 1,
                                      'breaker': 'OPEN', 'waitingFor': 'paused' if paused else None, 'evil': '<script>'}}})
    time.sleep(0.2)
'''

TASKS = [{"id": "orders", "name": "Orders", "kind": "starter", "starter": True, "activityCount": 2,
          "activities": [{"id": "receive", "name": "Receive", "type": "jms"}, {"id": "send", "name": "Send", "type": "rest"}]},
         {"id": "nightly", "name": "Nightly", "kind": "starter", "starter": True, "activityCount": 2,
          "activities": [{"id": "start", "name": "Start", "type": "start"}, {"id": "tick", "name": "Tick", "type": "timer"}]},
         {"id": "api", "name": "API", "kind": "starter", "starter": True, "activityCount": 1,
          "activities": [{"id": "listen", "name": "Listen", "type": "http_listener"}]}]


def package_bytes():
    manifest = {"format": "mina-deployment", "formatVersion": 2, "artifact": "orders", "version": "1.0.0",
                "applicationName": "Orders", "applicationId": "orders", "target": "on-prem", "environments": ["dev"],
                "starterTaskIds": ["orders", "nightly", "api"], "includedTaskIds": ["orders", "nightly", "api"],
                "runtime": "python-async-standalone", "pythonSource": {"entrypoint": "application/main.py", "formatVersion": 2},
                "taskInventory": TASKS}
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        for path in ("application/__init__.py", "application/config.py", "application/core.py", "application/registry.py"):
            archive.writestr(path, "# Python application\n")
        archive.writestr("application/main.py", FAKE_ENGINE)
        archive.writestr("environments/dev.json", "[]")
    return output.getvalue()


class RuntimeOpsTestCase(unittest.TestCase):
    def setUp(self):
        # Windows can hold a stopped worker's log handle for a moment after exit.
        self.temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(self.temporary.name)
        main.DATA_DIR = root / "control"
        main.PACKAGES_DIR, main.STAGING_DIR, main.LOGS_DIR = main.DATA_DIR / "packages", main.DATA_DIR / "staging", main.DATA_DIR / "logs"
        for name, file in (("DEPLOYMENTS_FILE", "deployments.json"), ("PACKAGES_FILE", "packages.json"), ("MACHINES_FILE", "machines.json"),
                           ("SECRETS_FILE", "secrets.json"), ("AUDIT_FILE", "audit.json"), ("KEY_FILE", ".secret.key"),
                           ("CAPABILITIES_FILE", "capabilities.json"), ("RESOURCES_FILE", "resources.json"),
                           ("PRINCIPALS_FILE", "principals.json"), ("TEAMS_FILE", "teams.json"), ("TOKENS_FILE", "access-tokens.json"),
                           ("REVISIONS_FILE", "revisions.json"), ("TELEMETRY_FILE", "telemetry-history.json"),
                           ("ALERTS_FILE", "alerts.json"), ("PROCESS_STATES_FILE", "process-states.json")):
            setattr(main, name, main.DATA_DIR / file)
        for target, name, value in ((main, "API_KEY", "admin-test-key"), (main, "ALLOW_ADMIN_KEY_FOR_AGENTS", False),
                                    (main, "ALLOW_DELIVERY_TEAMS_ON_LOCALHOST", False)):
            patcher = patch.object(target, name, value); patcher.start(); self.addCleanup(patcher.stop)
        for mapping in (production.SETTINGS, runtime_ops.SETTINGS):
            patcher = patch.dict(mapping, {"loops": False}); patcher.start(); self.addCleanup(patcher.stop)
        ops_common.clear_status()
        self.agent_root = root / "agent"
        self.client_context = TestClient(main.app, base_url="http://localhost", client=("127.0.0.1", 50000),
                                         headers={"X-Admin-Key": "admin-test-key"})
        self.client = self.client_context.__enter__()
        self.agent = None

    def tearDown(self):
        if self.agent is not None:
            asyncio.run(self.agent.close())
        self.client_context.__exit__(None, None, None)
        self.temporary.cleanup()

    # ------------------------------------------------------------- helpers
    def ok(self, response, *codes):
        self.assertIn(response.status_code, codes or (200,), response.text)
        return response.json()

    def remote_plane(self, plane_id="remote"):
        body = self.ok(self.client.post("/api/data-planes", json={"id": plane_id, "name": plane_id, "type": "agent",
                                                                  "namespaces": ["orders"], "provisionRuntime": True}))
        headers = {"X-Control-Plane-Key": body["agentKey"]}
        self.ok(self.client.post(f"/api/data-planes/{plane_id}/heartbeat", headers=headers, json={}))
        return headers

    def deployment(self, team=None, headers=None):
        query = f"?teamId={team}" if team else ""
        response = self.client.post("/api/packages" + query, headers=headers or {},
                                    files={"file": ("orders-1.0.0.pympkg", package_bytes(), "application/zip")})
        self.assertIn(response.status_code, (200, 409), response.text)
        body = {"packageId": "orders:1.0.0", "environment": "dev", "dataPlaneId": "remote", "namespace": "orders", "secrets": {},
                **({"teamId": team} if team else {})}
        item = self.ok(self.client.post("/api/deployments", json=body, headers=headers or {}))
        self.ok(self.client.post(f"/api/deployments/{item['id']}/start", headers=headers or {}))
        return item

    def real_agent(self, agent_headers, plane_id="remote"):
        agent = PythonAgent(Settings("http://localhost", agent_headers["X-Control-Plane-Key"], plane_id, state_dir=self.agent_root,
                                     poll_seconds=1))
        client = self.client

        async def request(method, path, **kwargs):
            response = client.request(method, path, headers={**kwargs.pop("headers", {}), "x-control-plane-key": agent_headers["X-Control-Plane-Key"],
                                                             "X-Admin-Key": ""}, **kwargs)
            return response
        agent.client = SimpleNamespace(request=request, aclose=AsyncMock())  # the agent's own _request encodes the body
        self.agent = agent
        return agent

    def cycle(self, agent, until=None, attempts=40):
        async def once_and_finish_jobs():  # one event loop, like the agent's run loop
            await agent.once()
            await agent.ops.drain(30)
        for _ in range(attempts):
            asyncio.run(once_and_finish_jobs())
            if until is None or until():
                return
            time.sleep(0.25)
        self.fail("condition not reached")

    def jobs(self, deployment_id, **query):
        return self.ok(self.client.get("/api/runtime-ops/failed-jobs", params={"deploymentId": deployment_id, **query}))

    def runs(self, item):
        path = self.agent_root / item["id"] / "runs.log"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def team(self, team_id="payments", role="Application Manager"):
        team = self.ok(self.client.post("/api/teams", json={"id": team_id, "name": team_id.title(),
                                                            "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "orders"}],
                                                            "initialAccessKey": {"name": "ci", "roles": [role]}}))
        return {"X-Admin-Key": team["initialAccessKey"]["token"]}


class StoreOperationTests(RuntimeOpsTestCase):
    def stores(self, **kwargs):
        return self.ok(self.client.get("/api/runtime-ops/stores", **kwargs))

    def ask(self, item, agent, codes=(200,), **payload):
        queued = self.ok(self.client.post(f"/api/runtime-ops/stores/{item['id']}/actions", json=payload), *codes)
        url = f"/api/runtime-ops/stores/results/{queued['commandId']}"
        self.cycle(agent, until=lambda: self.ok(self.client.get(url))["finished"])
        return self.ok(self.client.get(url)), url

    def test_stores_are_reported_browsed_and_controlled_through_a_real_agent(self):
        agent_headers = self.remote_plane()
        item = self.deployment()
        agent = self.real_agent(agent_headers)
        self.cycle(agent, until=lambda: any(row["stores"] for row in self.stores()))
        row = self.stores()[0]
        self.assertEqual([(value["name"], value["active"], value["waiting"], value["failed"]) for value in row["stores"]], [("orders-out", False, 2, 0)])
        self.assertEqual((row["golden"], row["endpoints"][0]["endpoint"]), ([{"domain": "customer", "records": 5, "quarantined": 1}], "https://a.example"))
        self.assertNotIn("EVIL", json.dumps(row))

        browsed, url = self.ask(item, agent, action="browse", storeName="orders-out")
        self.assertEqual((browsed["status"], browsed["output"]["items"][0]["preview"]), ("SUCCEEDED", "STORE-CONTENT-1"))
        # Content is held in memory for the person who asked only.
        for path in main.DATA_DIR.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"STORE-CONTENT-1", path.read_bytes(), path)
        self.assertNotIn("STORE-CONTENT-1", (self.agent_root / "runtime-ops-journal.json").read_text(encoding="utf-8"))
        self.assertEqual(self.ok(self.client.get("/api/runtime-ops/commands")), [])
        other = self.team()
        self.assertEqual(self.client.get(url, headers=other).status_code, 404)

        actions = f"/api/runtime-ops/stores/{item['id']}/actions"
        self.assertEqual(self.client.post(actions, json={"action": "activate", "storeName": "orders-out"}).status_code, 422)
        self.assertEqual(self.client.post(actions, json={"action": "drop", "storeName": "orders-out", "reason": "clean up"}).status_code, 422)
        self.assertEqual(self.client.post(actions, json={"action": "merge", "goldenDomain": "c", "goldenId": "1", "reason": "same"}).status_code, 422)
        done, _url = self.ask(item, agent, action="activate", storeName="orders-out", reason="Partner is back")
        self.assertEqual(done["output"]["action"], "activate")
        command = self.ok(self.client.get("/api/runtime-ops/commands"))[0]
        self.assertEqual((command["origin"]["label"], command["status"]), ("activate orders-out", "SUCCEEDED"))
        audit = self.ok(self.client.get("/api/audit"))
        self.assertIn("store.activate", json.dumps(audit))
        failed, _url = self.ask(item, agent, action="browse", storeName="missing")
        self.assertEqual((failed["status"], failed["message"], failed["output"]), ("FAILED", "Message store missing does not exist", None))

    def test_viewers_see_counts_but_no_content(self):
        self.remote_plane()
        viewer = self.team(role="Application Viewer")
        item = self.deployment(team="payments")
        self.assertEqual(len(self.stores(headers=viewer)), 1)
        self.assertEqual(self.client.post(f"/api/runtime-ops/stores/{item['id']}/actions", headers=viewer,
                                          json={"action": "browse", "storeName": "s"}).status_code, 403)


class FailedJobReplayTests(RuntimeOpsTestCase):
    def test_failed_job_is_uploaded_inspected_replayed_and_audited_through_a_real_agent(self):
        agent_headers = self.remote_plane()
        item = self.deployment()
        agent = self.real_agent(agent_headers)
        self.cycle(agent, until=lambda: self.jobs(item["id"])["total"] == 1)
        listing = self.jobs(item["id"])
        job = listing["items"][0]
        self.assertEqual((job["taskId"], job["kind"], job["status"], job["correlationId"]), ("orders", "message", "NEW", "order-42"))
        self.assertEqual(job["fault"], {"message": "Partner endpoint rejected the order", "faultCode": "E503", "activityId": "send"})
        self.assertNotIn("sealedInput", json.dumps(listing))
        self.assertNotIn("PAYLOAD-MARKER-123", json.dumps(listing))
        self.assertEqual(self.jobs(item["id"], deadLetter="true")["total"], 1)
        # Inputs are encrypted at rest.
        stored = (main.DATA_DIR / "production" / "runtime-ops" / "failed-jobs" / f"{item['id']}.json").read_text(encoding="utf-8")
        self.assertNotIn("PAYLOAD-MARKER-123", stored)
        detail = self.ok(self.client.get(f"/api/runtime-ops/failed-jobs/{item['id']}/{job['id']}"))
        self.assertEqual(detail["input"]["marker"], "PAYLOAD-MARKER-123")
        # Uploaded files are deleted from the data plane once stored.
        self.assertFalse(list((self.agent_root / item["id"] / "runtime-ops" / "failed").glob("*.json")))

        self.assertEqual(self.client.post("/api/runtime-ops/failed-jobs/replay", json={
            "deploymentId": item["id"], "jobIds": [job["id"]], "reason": ""}).status_code, 422)
        queued = self.ok(self.client.post("/api/runtime-ops/failed-jobs/replay", json={
            "deploymentId": item["id"], "jobIds": [job["id"]], "reason": "Partner is back"}))
        self.assertEqual(len(queued["queued"]), 1)
        again = self.ok(self.client.post("/api/runtime-ops/failed-jobs/replay", json={
            "deploymentId": item["id"], "jobIds": [job["id"]], "reason": "double click"}))
        self.assertEqual((again["queued"], again["skipped"][0]["reason"]), ([], "A replay of this job is already pending"))
        self.cycle(agent, until=lambda: self.jobs(item["id"])["items"][0]["status"] == "REPLAYED")
        runs = self.runs(item)
        self.assertEqual(len(runs), 1)
        self.assertEqual((runs[0]["taskId"], runs[0]["entry"], runs[0]["mode"], runs[0]["input"]["order"]), ("orders", "receive", "event", 42))
        self.assertEqual(runs[0]["hooks"], [], "a replay must not capture failures or take part in intake controls")
        self.assertTrue(runs[0]["secretFile"])
        command = self.ok(self.client.get("/api/runtime-ops/commands", params={"deploymentId": item["id"]}))[0]
        self.assertEqual((command["status"], command["result"]["correlationId"]), ("SUCCEEDED", "order-42"))
        self.assertNotIn("sealedInput", command)

        edited = self.ok(self.client.post("/api/runtime-ops/failed-jobs/replay", json={
            "deploymentId": item["id"], "jobIds": [job["id"]], "reason": "Try corrected payload", "useEditedInput": True,
            "input": {"order": 42, "fail": True}}))
        self.assertEqual(len(edited["queued"]), 1)
        self.cycle(agent, until=lambda: self.jobs(item["id"])["items"][0]["status"] == "REPLAY_FAILED")
        detail = self.ok(self.client.get(f"/api/runtime-ops/failed-jobs/{item['id']}/{job['id']}"))
        self.assertEqual([value["status"] for value in detail["replays"]], ["SUCCEEDED", "FAILED"])
        self.assertTrue(detail["replays"][1]["editedInput"])
        self.assertEqual(detail["replays"][1]["result"]["fault"]["message"], "Partner still down")
        actions = [event["action"] for event in self.ok(self.client.get("/api/audit"))]
        self.assertGreaterEqual(actions.count("failed-job.replay"), 2)
        self.assertIn("failed-job.view", actions)
        closed = self.ok(self.client.post("/api/runtime-ops/failed-jobs/close", json={
            "deploymentId": item["id"], "jobIds": [job["id"]], "outcome": "DISCARDED", "reason": "Handled manually"}))
        self.assertEqual(closed["updated"], [job["id"]])
        self.assertNotIn("input", self.ok(self.client.get(f"/api/runtime-ops/failed-jobs/{item['id']}/{job['id']}")))

    def test_unusual_inputs_never_block_the_failed_job_inbox(self):
        agent_headers = self.remote_plane()
        item = self.deployment()
        agent = self.real_agent(agent_headers)
        folder = self.agent_root / item["id"] / "runtime-ops" / "failed"
        folder.mkdir(parents=True, exist_ok=True)
        base = {"taskId": "orders", "inputEncoding": "json", "failedAt": "2026-12-24T10:00:00Z"}
        # A record written by an older engine: NaN is not JSON and stopped every later upload.
        (folder / "a.json").write_text(json.dumps({**base, "id": "nan-job", "input": {"amount": float("nan")}}), encoding="utf-8")
        (folder / "b.json").write_text(json.dumps({**base, "id": "half-job", "input": {"text": "a\ud800b"},
                                                   "fault": {"message": "bad \udc00"}}), encoding="utf-8")
        asyncio.run(agent.ops._upload_failed_jobs(item["id"]))
        self.assertEqual({job["id"] for job in self.jobs(item["id"])["items"]}, {"nan-job", "half-job"})
        self.assertFalse(list(folder.glob("*.json")))
        for job_id, expected in (("nan-job", {"amount": "NaN"}), ("half-job", {"text": "a\ud800b"})):
            self.assertEqual(self.ok(self.client.get(f"/api/runtime-ops/failed-jobs/{item['id']}/{job_id}"))["input"], expected)
        for text in ('{"text":"\\ud800"}', '{"n":NaN}'):
            body = f'{{"deploymentId":"{item["id"]}","jobIds":["nan-job"],"reason":"edited","useEditedInput":true,"input":{text}}}'
            response = self.client.post("/api/runtime-ops/failed-jobs/replay", content=body, headers={"Content-Type": "application/json"})
            self.assertEqual(response.status_code, 422, response.text)

    def test_a_redelivered_command_is_never_run_twice(self):
        agent_headers = self.remote_plane()
        item = self.deployment()
        agent = self.real_agent(agent_headers)
        self.cycle(agent, until=lambda: self.jobs(item["id"])["total"] == 1)
        command = self.ok(self.client.post(f"/api/runtime-ops/schedules/{item['id']}/nightly/run-now", json={"reason": "Catch up"}))["command"]
        original = agent.ops._result
        lost = []

        async def lose_first(command_id, status, result):
            if not lost:
                lost.append(command_id)
                raise OSError("connection reset")
            await original(command_id, status, result)
        agent.ops._result = lose_first
        self.cycle(agent, until=lambda: bool(lost))
        stored = next(value for value in runtime_commands.commands() if value["id"] == command["id"])
        self.assertEqual(stored["status"], "DELIVERED")
        self.cycle(agent, until=lambda: next(value for value in runtime_commands.commands() if value["id"] == command["id"])["status"] == "SUCCEEDED")
        runs = self.runs(item)
        self.assertEqual(len(runs), 1, runs)
        self.assertEqual((runs[0]["taskId"], runs[0]["entry"], runs[0]["mode"]), ("nightly", "tick", "event"))
        self.assertTrue(runs[0]["input"]["manualRun"])

    def test_agent_restart_mid_job_reports_unknown_instead_of_rerunning(self):
        agent_headers = self.remote_plane()
        item = self.deployment()
        agent = self.real_agent(agent_headers)
        self.cycle(agent, until=lambda: self.jobs(item["id"])["total"] == 1)
        command = self.ok(self.client.post(f"/api/runtime-ops/schedules/{item['id']}/nightly/run-now", json={"reason": "Catch up"}))["command"]
        delivered = runtime_commands.deliver("remote")
        journal = agent.ops.journal()
        journal[delivered[0]["id"]] = {"state": "running", "at": time.time()}  # the previous agent process died mid-job
        agent.ops._save_journal(journal)
        self.cycle(agent, until=lambda: next(value for value in runtime_commands.commands() if value["id"] == command["id"])["status"] == "UNKNOWN")
        self.assertEqual(self.runs(item), [])

    def test_offline_agents_expire_commands_and_leases_end_unknown(self):
        self.remote_plane()
        item = self.deployment()
        main_item = prod_common.deployment(item["id"])
        identity = main.technology_identity()
        first = runtime_commands.enqueue(main_item, {"taskId": "orders", "mode": "task", "inputEncoding": "json"}, {}, identity=identity,
                                         reason="test", origin={"kind": "run-now", "id": "orders"}, expires_in=30)
        second = runtime_commands.enqueue(main_item, {"taskId": "orders", "mode": "task", "inputEncoding": "json"}, {}, identity=identity,
                                          reason="test", origin={"kind": "run-now", "id": "orders"})
        runtime_commands.deliver("remote")
        values = runtime_commands.commands()
        past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        for value in values:
            value.update(expiresAt=past, leaseUntil=past)
        values[0]["status"] = "QUEUED"
        ops_common.save(runtime_commands.COMMANDS_FILE, values)
        self.assertEqual(runtime_commands.expire(), 2)
        statuses = {value["id"]: value["status"] for value in runtime_commands.commands()}
        self.assertEqual((statuses[first["id"]], statuses[second["id"]]), ("EXPIRED", "UNKNOWN"))
        self.assertTrue(all("sealedInput" not in value for value in runtime_commands.commands()))

    def test_tenant_isolation_roles_and_agent_keys(self):
        agent_headers = self.remote_plane()
        item = self.deployment()
        other = self.remote_plane("other")
        payments = self.team()
        viewer = {"X-Admin-Key": self.ok(self.client.post("/api/teams/payments/tokens", json={"name": "viewer", "roles": ["Application Viewer"]}))["token"]}
        agent = self.real_agent(agent_headers)
        self.cycle(agent, until=lambda: self.jobs(item["id"])["total"] == 1)
        job_id = self.jobs(item["id"])["items"][0]["id"]
        # Another team cannot see or touch the Technology Team's deployment.
        self.assertEqual(self.client.get("/api/runtime-ops/failed-jobs", params={"deploymentId": item["id"]}, headers=payments).status_code, 404)
        self.assertEqual(self.client.get(f"/api/runtime-ops/failed-jobs/{item['id']}/{job_id}", headers=payments).status_code, 404)
        self.assertEqual(self.client.post("/api/runtime-ops/failed-jobs/replay", headers=payments, json={
            "deploymentId": item["id"], "jobIds": [job_id], "reason": "steal"}).status_code, 404)
        self.assertEqual(self.client.put(f"/api/runtime-ops/intake/{item['id']}/orders", headers=payments,
                                         json={"paused": True, "reason": "x" * 5}).status_code, 404)
        self.assertEqual(self.jobs_for(payments)["total"], 0)
        # A team deployment: managers act, viewers read only.
        team_item = self.deployment(team="payments", headers=payments)
        self.assertEqual(self.client.put(f"/api/runtime-ops/intake/{team_item['id']}/orders", headers=viewer,
                                         json={"paused": True, "reason": "viewer"}).status_code, 403)
        self.ok(self.client.put(f"/api/runtime-ops/intake/{team_item['id']}/orders", headers=payments, json={"paused": True, "reason": "manager"}))
        self.ok(self.client.get(f"/api/runtime-ops/intake/{team_item['id']}", headers=viewer))
        # Agent keys: only their own plane, only agent routes.
        self.assertEqual(self.client.get("/api/data-planes/remote/agent/ops/sync", headers={**other, "X-Admin-Key": ""}).status_code, 401)
        self.assertEqual(self.client.get("/api/runtime-ops/failed-jobs", headers={**agent_headers, "X-Admin-Key": ""}).status_code, 401)
        self.assertEqual(self.client.post(f"/api/data-planes/other/agent/ops/deployments/{item['id']}/failed-jobs",
                                          headers={**other, "X-Admin-Key": ""}, json={"jobs": []}).status_code, 404)

    def jobs_for(self, headers):
        return self.ok(self.client.get("/api/runtime-ops/failed-jobs", headers=headers))


class IntakeAndScheduleTests(RuntimeOpsTestCase):
    def test_intake_controls_are_versioned_applied_hot_and_rolled_back(self):
        agent_headers = self.remote_plane()
        item = self.deployment()
        agent = self.real_agent(agent_headers)
        self.cycle(agent, until=lambda: self.jobs(item["id"])["total"] == 1)
        workers = list(agent.processes[item["id"]])
        view = self.ok(self.client.get(f"/api/runtime-ops/intake/{item['id']}"))
        kinds = {row["taskId"]: row["kind"] for row in view["starters"]}
        self.assertEqual(kinds, {"orders": "message", "nightly": "timer", "api": "http"})
        updated = self.ok(self.client.put(f"/api/runtime-ops/intake/{item['id']}/orders", json={
            "paused": True, "maxConcurrent": 4, "ratePerMinute": 120, "breaker": {"failureThreshold": 5, "cooldownSeconds": 30},
            "reason": "Partner maintenance", "expectedRevision": 0}))
        self.assertEqual(updated["revision"], 1)
        self.assertEqual(self.client.put(f"/api/runtime-ops/intake/{item['id']}/orders", json={
            "paused": False, "reason": "stale editor", "expectedRevision": 0}).status_code, 409)
        control = self.agent_root / item["id"] / "runtime-ops" / "controls.json"
        self.cycle(agent, until=lambda: self.ok(self.client.get(f"/api/runtime-ops/intake/{item['id']}"))["applied"])
        document = json.loads(control.read_text(encoding="utf-8"))
        self.assertEqual(document["starters"]["orders"], {"paused": True, "reason": "operator", "maxConcurrent": 4, "ratePerMinute": 120,
                                                          "breaker": {"failureThreshold": 5, "cooldownSeconds": 30}})
        self.assertEqual(agent.processes[item["id"]], workers, "intake controls must apply without restarting workers")
        view = self.ok(self.client.get(f"/api/runtime-ops/intake/{item['id']}"))
        status = next(row for row in view["starters"] if row["taskId"] == "orders")["status"]
        self.assertEqual((status["paused"], status["waitingFor"], status["breaker"]), (True, "paused", "OPEN"))
        self.assertNotIn("<script>", json.dumps(view))
        overview = self.ok(self.client.get("/api/runtime-ops/overview"))
        self.assertEqual((overview["pausedStarters"], overview["openBreakers"]), (1, 1))
        self.ok(self.client.post(f"/api/runtime-ops/intake/{item['id']}/pause-all", json={"reason": "Incident 7"}))
        doc = self.ok(self.client.get(f"/api/runtime-ops/intake/{item['id']}"))
        self.assertEqual(sorted(task for task, value in ((row["taskId"], row["effective"]) for row in doc["starters"]) if value.get("paused")),
                         ["api", "orders"])  # listeners and HTTP, not timers
        rolled = self.ok(self.client.post(f"/api/runtime-ops/intake/{item['id']}/rollback", json={"revision": 0, "reason": "All clear"}))
        self.assertEqual((rolled["revision"], [row["settings"] for row in rolled["starters"]]), (3, [{}, {}, {}]))
        self.assertEqual([entry["revision"] for entry in rolled["history"]], [3, 2, 1])
        actions = [event["action"] for event in self.ok(self.client.get("/api/audit"))]
        for action in ("intake.update", "intake.pause-all", "intake.rollback"):
            self.assertIn(action, actions)

    def test_blackouts_maintenance_pause_resume_and_run_now(self):
        self.remote_plane()
        item = self.deployment()
        now = datetime.now(timezone.utc)
        start = (now - timedelta(minutes=5)).strftime("%H:%M")
        end = (now + timedelta(minutes=30)).strftime("%H:%M")
        self.assertEqual(self.client.post(f"/api/runtime-ops/schedules/{item['id']}/blackouts", json={
            "name": "bad", "type": "daily", "dailyStart": "25:00", "dailyEnd": "01:00"}).status_code, 422)
        view = self.ok(self.client.post(f"/api/runtime-ops/schedules/{item['id']}/blackouts", json={
            "name": "Month-end close", "type": "daily", "dailyStart": start, "dailyEnd": end, "days": list(range(7))}))
        timer = view["timers"][0]
        self.assertEqual((timer["taskId"], timer["effectivePaused"]), ("nightly", True))
        self.assertTrue(timer["nextBlackout"]["active"])
        effective = self.ok(self.client.get(f"/api/runtime-ops/intake/{item['id']}"))
        nightly = next(row for row in effective["starters"] if row["taskId"] == "nightly")
        self.assertEqual(nightly["effective"], {"paused": True, "reason": "blackout window 'Month-end close'"})
        orders = next(row for row in effective["starters"] if row["taskId"] == "orders")
        self.assertEqual(orders["effective"], {}, "an empty starter list covers timers only")
        blackout_id = view["blackouts"][0]["id"]
        self.ok(self.client.delete(f"/api/runtime-ops/schedules/{item['id']}/blackouts/{blackout_id}"))
        self.assertFalse(self.ok(self.client.get(f"/api/runtime-ops/schedules/{item['id']}"))["timers"][0]["effectivePaused"])
        # Maintenance windows pause timers when asked to.
        self.ok(self.client.put(f"/api/runtime-ops/schedules/{item['id']}/settings", json={"pauseDuringMaintenance": True}))
        self.ok(self.client.post("/api/production/maintenance-windows", json={
            "name": "DB patching", "startsAt": (now - timedelta(minutes=1)).isoformat(), "endsAt": (now + timedelta(hours=1)).isoformat(),
            "deploymentIds": [item["id"]], "suppressAlerts": True}))
        timer = self.ok(self.client.get(f"/api/runtime-ops/schedules/{item['id']}"))["timers"][0]
        self.assertEqual(timer["pausedBecause"], "maintenance window 'DB patching'")
        self.ok(self.client.put(f"/api/runtime-ops/schedules/{item['id']}/settings", json={"pauseDuringMaintenance": False}))
        # Manual pause / resume with reasons.
        self.ok(self.client.post(f"/api/runtime-ops/schedules/{item['id']}/nightly/pause", json={"reason": "Source system frozen"}))
        timer = self.ok(self.client.get(f"/api/runtime-ops/schedules/{item['id']}"))["timers"][0]
        self.assertEqual((timer["paused"], timer["pauseReason"]), (True, "Source system frozen"))
        self.ok(self.client.post(f"/api/runtime-ops/schedules/{item['id']}/nightly/resume", json={"reason": "Unfrozen"}))
        self.assertFalse(self.ok(self.client.get(f"/api/runtime-ops/schedules/{item['id']}"))["timers"][0]["effectivePaused"])
        run = self.ok(self.client.post(f"/api/runtime-ops/schedules/{item['id']}/nightly/run-now", json={"reason": "Backfill"}))
        self.assertEqual(run["command"]["spec"], {"taskId": "nightly", "entryActivityId": "tick", "mode": "event", "inputEncoding": "json"})
        self.assertEqual(run["command"]["status"], "QUEUED")
        actions = [event["action"] for event in self.ok(self.client.get("/api/audit"))]
        for action in ("schedule.blackout.create", "schedule.blackout.delete", "schedule.pause", "schedule.resume", "schedule.run-now", "schedule.settings"):
            self.assertIn(action, actions)

    def test_blackout_occurrences_cross_midnight(self):
        blackout = {"type": "daily", "dailyStart": "22:00", "dailyEnd": "02:00", "days": [0]}  # Monday night
        monday_late = datetime(2026, 12, 14, 23, 0, tzinfo=timezone.utc)
        tuesday_early = datetime(2026, 12, 15, 1, 30, tzinfo=timezone.utc)
        tuesday_late = datetime(2026, 12, 15, 23, 0, tzinfo=timezone.utc)
        self.assertIsNotNone(schedules.occurrence(blackout, monday_late))
        self.assertIsNotNone(schedules.occurrence(blackout, tuesday_early))
        self.assertIsNone(schedules.occurrence(blackout, tuesday_late))
        self.assertEqual(schedules.next_occurrence(blackout, tuesday_late)[0], datetime(2026, 12, 21, 22, 0, tzinfo=timezone.utc))


class LocalhostRuntimeTests(RuntimeOpsTestCase):
    def test_localhost_workers_get_hooks_and_the_control_plane_collects_and_replays(self):
        item = {"id": "0123456789abcdef-local", "dataPlaneId": "localhost", "machine": "localhost", "state": "RUNNING",
                "environment": "dev", "teamId": "technology-team", "application": "Orders", "packageId": "orders:1.0.0",
                "packageStoragePath": "orders/1.0.0", "pythonSource": {"entrypoint": "application/main.py"},
                "instances": [{"id": "01234567-1", "state": "RUNNING"}]}
        main.write_json(main.DEPLOYMENTS_FILE, [item])
        package = main.PACKAGES_DIR / "orders" / "1.0.0"
        with zipfile.ZipFile(io.BytesIO(package_bytes())) as archive:
            archive.extractall(package)
        environment = runtime_ops.worker_environment(item, "01234567-1")
        self.assertTrue(Path(environment["MINA_CONTROL_FILE"]).is_file())
        failed = Path(environment["MINA_FAILED_JOBS_DIR"])
        failed.mkdir(parents=True)
        (failed / "a.json").write_text(json.dumps({"id": "job-1", "taskId": "orders", "starterType": "jms", "entryActivityId": "receive",
                                                   "mode": "event", "inputEncoding": "json", "input": {"order": 1},
                                                   "fault": {"message": "boom"}}), encoding="utf-8")
        (failed / "torn.json").write_text("{", encoding="utf-8")
        Path(environment["MINA_RUNTIME_STATUS_FILE"]).write_text(json.dumps({"instanceId": "01234567-1", "controlRevision": 1,
                                                                              "starters": {"orders": {"inFlight": 2}}}), encoding="utf-8")
        with patch.object(main, "RUNTIME_COMMAND", ""):
            runtime_ops.tick()
            self.assertFalse(list(failed.glob("*.json")), "collected and torn files are removed")
            self.assertEqual(ops_common.merged_starter_status(item["id"])["orders"]["inFlight"], 2)
            result = self.ok(self.client.post("/api/runtime-ops/failed-jobs/replay", json={
                "deploymentId": item["id"], "jobIds": ["job-1"], "reason": "local replay"}))
            self.assertEqual(len(result["queued"]), 1)
            runtime_commands.run_local_commands(wait=True)
        job = self.jobs(item["id"])["items"][0]
        self.assertEqual(job["status"], "REPLAYED")
        # The same environment hook is used by main.start_instance for localhost workers.
        self.assertIn(runtime_ops.worker_environment, main.WORKER_ENV_HOOKS)


class RunbookAndCapacityTests(RuntimeOpsTestCase):
    def test_automatic_runbook_runs_once_per_incident_and_respects_permissions(self):
        self.remote_plane()
        item = self.deployment()
        rule = self.ok(self.client.post("/api/production/alert-rules", json={"name": "Orders failing", "metric": "deployment-failed",
                                                                             "deploymentId": item["id"]}))
        payments = self.team()
        self.assertEqual(self.client.post("/api/runtime-ops/runbooks", headers=payments, json={
            "name": "x", "ruleIds": [rule["id"]], "automatic": True, "actions": [{"type": "pause-intake"}]}).status_code, 403)
        self.assertEqual(self.client.post("/api/runtime-ops/runbooks", json={
            "name": "x", "automatic": True, "actions": [{"type": "pause-intake"}]}).status_code, 422)
        self.assertEqual(self.client.post("/api/runtime-ops/runbooks", json={
            "name": "x", "deploymentId": item["id"], "actions": [{"type": "rm -rf"}]}).status_code, 422)
        runbook = self.ok(self.client.post("/api/runtime-ops/runbooks", json={
            "name": "Shed load", "steps": ["Check the partner status page", "Page the partner on-call"], "ruleIds": [rule["id"]],
            "automatic": True, "actions": [{"type": "pause-intake", "kinds": ["message"]}, {"type": "replay-failed"}]}))
        self.assertEqual(self.ok(self.client.get("/api/runtime-ops/runbooks", params={"ruleId": rule["id"]}))[0]["id"], runbook["id"])
        prod_common.save(alert_rules.INCIDENTS_FILE, [{"id": "incident-1", "ruleId": rule["id"], "ruleName": "Orders failing",
                                                       "status": "FIRING", "targetName": "Orders", "scope": {"deploymentId": item["id"]}}])
        self.assertEqual(self.ok(self.client.post("/api/runtime-ops/tick"))["runbooks"], 1)
        self.assertEqual(self.ok(self.client.post("/api/runtime-ops/tick"))["runbooks"], 0, "once per incident")
        run = self.ok(self.client.get("/api/runtime-ops/runbook-runs"))[0]
        self.assertEqual((run["trigger"], run["status"], run["deploymentId"]), ("alert", "SUCCEEDED", item["id"]))
        self.assertEqual([(value["type"], value["status"]) for value in run["actions"]], [("pause-intake", "OK"), ("replay-failed", "SKIPPED")])
        intake = self.ok(self.client.get(f"/api/runtime-ops/intake/{item['id']}"))
        self.assertTrue(next(row for row in intake["starters"] if row["taskId"] == "orders")["settings"]["paused"])
        self.assertFalse(next(row for row in intake["starters"] if row["taskId"] == "api")["settings"])
        self.assertIn("runbook.run", [event["action"] for event in self.ok(self.client.get("/api/audit"))])

    def test_manual_dry_run_changes_nothing_and_restart_respects_a_freeze(self):
        self.remote_plane()
        item = self.deployment()
        runbook = self.ok(self.client.post("/api/runtime-ops/runbooks", json={
            "name": "Bounce", "deploymentId": item["id"], "actions": [{"type": "restart"}, {"type": "resume-intake"}]}))
        generation = prod_common.deployment(item["id"])["runtimeGeneration"]
        dry = self.ok(self.client.post(f"/api/runtime-ops/runbooks/{runbook['id']}/run", json={"reason": "rehearsal", "dryRun": True}))
        self.assertEqual((dry["status"], [value["status"] for value in dry["actions"]]), ("DRY_RUN", ["SKIPPED", "SKIPPED"]))
        self.assertEqual(prod_common.deployment(item["id"])["runtimeGeneration"], generation)
        now = datetime.now(timezone.utc)
        self.ok(self.client.post("/api/production/maintenance-windows", json={
            "name": "Freeze", "startsAt": (now - timedelta(minutes=1)).isoformat(), "endsAt": (now + timedelta(hours=1)).isoformat(),
            "freezeChanges": True, "suppressAlerts": False}))
        frozen = self.ok(self.client.post(f"/api/runtime-ops/runbooks/{runbook['id']}/run", json={"reason": "bounce"}))
        self.assertEqual(frozen["actions"][0]["status"], "SKIPPED")
        self.assertIn("Change freeze", frozen["actions"][0]["detail"])
        self.assertEqual(prod_common.deployment(item["id"])["runtimeGeneration"], generation)

    def test_capacity_reports_job_percentiles_trend_and_queue(self):
        self.remote_plane()
        item = self.deployment()
        path = main.metrics_path()
        now = datetime.now(timezone.utc)
        with activity_metrics.database(path) as connection:
            for index in range(100):
                moment = prod_common.metric_time(now - timedelta(minutes=index % 50))
                for step in range(2):  # two activities per job
                    connection.execute("INSERT INTO timings (deployment,time,instance,task,activity,name,type,operation,correlation,failed,duration) "
                                       "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (item["id"], moment, "w-1", "orders", f"a{step}", "A", "log", "",
                                                                         f"job-{index}", int(index < 5 and step == 1), (index + 1) / 2))
        report = self.ok(self.client.get("/api/runtime-ops/capacity", params={"window": "1h"}))
        plane = next(value for value in report["planes"] if value["id"] == "remote")
        self.assertEqual((plane["jobs"]["jobs"], plane["jobs"]["failed"]), (100, 5))
        self.assertEqual((plane["jobs"]["p50Ms"], plane["jobs"]["p95Ms"], plane["jobs"]["p99Ms"]), (50.0, 95.0, 99.0))
        self.assertEqual(sum(point["jobs"] for point in plane["trend"]), 100)
        self.assertIn("host", plane)
        self.assertEqual(self.client.get("/api/runtime-ops/capacity", params={"window": "1y"}).status_code, 422)
        payments = self.team()
        delivery = self.ok(self.client.get("/api/runtime-ops/capacity", headers=payments))
        self.assertFalse(delivery["hostMetrics"])
        self.assertEqual(delivery["deployments"], [])
        self.assertTrue(all("host" not in value for value in delivery["planes"]))


if __name__ == "__main__":
    unittest.main()
