"""Several HTTP Starter Tasks on one port in deployed applications: live start and stop, and starts that cannot work."""
import asyncio
import io
import json
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from administrator.agent.main import PythonAgent, Settings
from administrator.app import insight_topology, listeners, live_starters, main, release_insight
from administrator.tests.test_r12_change_control import ChangeControlTestCase

# A worker that follows the control file as the engine does. GET-broken can never start.
WORKER = """
import json, os, time
control, status = os.environ['MINA_STARTERS_FILE'], os.environ['MINA_STARTERS_STATUS_FILE']
seen = None
while True:
    try:
        value = json.load(open(control, encoding='utf-8'))
        if value['revision'] != seen:
            errors = {'broken': 'Port 1 is already in use'} if 'broken' in value['enabled'] and seen else {}
            with open(status + '.w', 'w', encoding='utf-8') as out:
                json.dump({'revision': value['revision'], 'running': [], 'errors': errors}, out)
            os.replace(status + '.w', status)
            seen = value['revision']
    except (OSError, ValueError):
        pass
    time.sleep(.05)
"""


def receiver(task_id, path="/", port=None, methods="GET", kind="rest", operation="receiver"):
    config = {"operation": operation, "resourceId": "api", "methods": methods, "path": path}
    if port is not None:
        config["port"] = port
    return {"id": task_id, "name": f"GET-{task_id}", "kind": "starter",
            "activities": [{"id": f"in-{task_id}", "name": "Receive", "type": kind, "config": config}]}


def package(app_id, tasks, connection=None, properties=()):
    manifest = {"format": "mina-deployment", "formatVersion": 1, "artifact": app_id, "version": "1.0.0", "applicationName": app_id, "applicationId": app_id,
                "target": "on-prem", "environments": ["dev"], "starterTaskIds": [task["id"] for task in tasks], "includedTaskIds": [task["id"] for task in tasks]}
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("application/project.json", json.dumps({"id": app_id}))
        archive.writestr("application/resources/http/api.json", json.dumps({"id": "api", "type": "http", "name": "API server",
                                                                           "config": connection or {"host": "0.0.0.0", "port": 19401}}))
        for task in tasks:
            archive.writestr(f"application/tasks/{task['id']}.json", json.dumps(task))
        archive.writestr("environments/dev.json", json.dumps([{"key": key, "value": value, "data_type": "string"} for key, value in properties]))
    return output.getvalue()


class SharedPortTestCase(ChangeControlTestCase):
    def setUp(self):
        super().setUp()
        script = Path(self.temporary.name) / "worker.py"
        script.write_text(WORKER, encoding="utf-8")
        main.RUNTIME_COMMAND = f'"{sys.executable}" "{script}"'

    def ok(self, response):
        self.assertLess(response.status_code, 300, response.text)
        return response.json()

    def application(self, app_id, tasks, start=True, **options):
        self.ok(self.client.post("/api/packages", files={"file": (f"{app_id}.mpkg", package(app_id, tasks, **options), "application/zip")}))
        item = self.ok(self.client.post("/api/deployments", json={"packageId": f"{app_id}:1.0.0", "environment": "dev", "dataPlaneId": "localhost"}))
        self.addCleanup(self.client.post, f"/api/deployments/{item['id']}/kill")
        if start:
            self.ok(self.client.post(f"/api/deployments/{item['id']}/start"))
        return item["id"]

    def stored(self, deployment_id):
        return next(value for value in main.read_json(main.DEPLOYMENTS_FILE, []) if value["id"] == deployment_id)

    def ready(self, deployment_id):
        end = time.monotonic() + 20
        while not live_starters.supported([Path(value["log"]) for value in self.stored(deployment_id)["instances"]]):
            self.assertLess(time.monotonic(), end)
            time.sleep(.05)
        return [value["pid"] for value in self.stored(deployment_id)["instances"]]


class LiveStartStopTests(SharedPortTestCase):
    def test_a_starter_stops_and_starts_in_the_running_worker(self):
        item = self.application("orders", [receiver("a", "/a"), receiver("b", "/b")])
        workers = self.ready(item)
        for action, state in (("stop", "STOPPED"), ("start", "STARTED")):
            answer = self.ok(self.client.post(f"/api/deployments/{item}/starters/a/{action}"))
            self.assertEqual((answer["state"], answer["workersRestarted"]), (state, False))
            self.assertEqual([value["pid"] for value in self.stored(item)["instances"]], workers)

    def test_a_starter_that_cannot_start_leaves_the_application_running(self):
        item = self.application("orders", [receiver("a", "/a"), receiver("broken", "/b")])
        workers = self.ready(item)
        self.ok(self.client.post(f"/api/deployments/{item}/starters/broken/stop"))
        answer = self.client.post(f"/api/deployments/{item}/starters/broken/start")
        self.assertEqual(answer.status_code, 409)
        self.assertIn("already in use The other Starter Tasks keep running", answer.text.replace("use.", "use"))
        stored = self.stored(item)
        self.assertEqual((stored["state"], stored["starterStates"]["broken"], [value["pid"] for value in stored["instances"]]), ("RUNNING", "STOPPED", workers))
        self.assertNotIn("rolloutToken", stored)

    def test_an_older_export_restarts(self):
        main.RUNTIME_COMMAND = f'"{sys.executable}" -c "import time; time.sleep(60)"'
        item = self.application("orders", [receiver("a", "/a"), receiver("b", "/b")])
        before = self.stored(item)["instances"][0]["pid"]
        self.assertTrue(self.ok(self.client.post(f"/api/deployments/{item}/starters/a/stop"))["workersRestarted"])
        self.assertNotEqual(self.stored(item)["instances"][0]["pid"], before)

    def test_files_of_a_deleted_deployment_are_removed_with_its_logs(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            live_starters.prepare(folder / "12345678-1.log", ["a"])
            (folder / "12345678-1.starters-status").write_text("{}", encoding="utf-8")
            self.assertEqual(len(main.log_files.instance_files(folder, "12345678")), 2)


class RefusedStartTests(SharedPortTestCase):
    def test_a_port_of_another_running_application(self):
        self.application("orders", [receiver("a", "/a")])
        billing = self.application("billing", [receiver("bill", "/bill")], start=False)
        refused = self.client.post(f"/api/deployments/{billing}/start")
        self.assertEqual(refused.status_code, 409)
        self.assertIn("GET-bill needs port 19401, which orders (dev) uses on this machine", refused.text)
        self.assertEqual(self.stored(billing)["state"], "DEPLOYED")
        clash, = self.ok(self.client.get("/api/change-control/conflicts"))["portConflicts"]
        self.assertEqual((clash["port"], clash["severity"]), (19401, "warning"))
        warnings = self.ok(self.client.post("/api/deployments/preflight", json={"packageId": "billing:1.0.0", "environment": "dev", "dataPlaneId": "localhost"}))["warnings"]
        self.assertTrue(any("needs port 19401" in value for value in warnings), warnings)

    def test_different_addresses_can_use_the_same_port(self):
        self.application("orders", [receiver("a", "/a")], connection={"host": "127.0.0.1", "port": 19401})
        self.application("billing", [receiver("bill", "/bill")], connection={"host": "127.0.0.2", "port": 19401})

    def test_one_endpoint_for_two_starters(self):
        item = self.application("orders", [receiver("a", "/x/{id}"), receiver("b", "/x/{key}/", methods=["POST", "GET"])], start=False)
        refused = self.client.post(f"/api/deployments/{item}/start")
        self.assertIn("GET-a and GET-b both answer GET /x/{key} on port 19401", refused.text)
        self.ok(self.client.post(f"/api/deployments/{item}/starters/b/stop"))
        self.ok(self.client.post(f"/api/deployments/{item}/start"))
        self.assertEqual(self.client.post(f"/api/deployments/{item}/starters/b/start").status_code, 409)
        self.assertEqual(self.stored(item)["starterStates"]["b"], "STOPPED")

    def test_several_instances_on_one_machine(self):
        item = self.application("orders", [receiver("a", "/a")], start=False)
        refused = self.client.put(f"/api/deployments/{item}/configuration", json={"instances": 2, "redeploy": False})
        self.assertEqual(refused.status_code, 409)
        self.assertIn("only one of them can use the port", refused.text)
        with patch.object(release_insight, "plane_types", return_value={"localhost": "kubernetes"}):
            self.assertIsNone(listeners.instances_problem([{"task": "a", "port": 1}], "localhost", 2))
        timer = self.application("nightly", [{"id": "t", "name": "Nightly", "kind": "starter", "activities": [{"id": "x", "type": "timer", "config": {}}]}], start=False)
        self.ok(self.client.put(f"/api/deployments/{timer}/configuration", json={"instances": 2, "redeploy": False}))


class ListenerReadingTests(SharedPortTestCase):
    def of(self, deployment_id):
        return listeners.of(self.stored(deployment_id))

    def test_the_port_of_a_property_and_of_the_activity(self):
        item = self.application("orders", [receiver("a", "/a"), receiver("b", "/b", port="19555"), receiver("c", "/c", port="${secret.port}")], start=False,
                                connection={"port": "${properties.http.listen}", "basePath": "/v1"}, properties=[("http.listen", "19444"), ("db.port", "5432")])
        found = {value["taskId"]: value for value in self.of(item)}
        self.assertEqual((found["a"]["port"], found["a"]["path"], found["a"]["key"]), (19444, "/v1/a", "http.listen"))
        self.assertEqual((found["b"]["port"], found["c"]["port"]), (19555, None))

    def test_a_client_port_is_not_a_listener(self):
        first = self.application("orders", [receiver("a", "/a")], start=False, properties=[("db.port", "5432")])
        self.assertEqual(release_insight.listener_ports(self.stored(first)), {19401: "API server"})

    def test_a_stopped_starter_and_a_client_call_do_not_listen(self):
        item = self.application("orders", [receiver("a", "/a"), receiver("call", "/x", operation="invoke")], start=False)
        self.assertEqual([value["taskId"] for value in self.of(item)], ["a"])
        self.ok(self.client.post(f"/api/deployments/{item}/starters/a/stop"))
        self.assertEqual(self.of(item), [])

    def test_exported_python_sources_are_read(self):
        source = "Activity(id='in', type='rest', name='Receive', config=dict(operation='receiver', resourceId='api', methods='GET', path='/a', more={'x-y': dict(z=[1, -2])}))\n" \
                 "TaskDefinition(id='a', name='GET-a', kind='starter', activities=[step])\n"
        task = listeners._python_task(source)
        self.assertEqual((task["id"], task["activities"][0]["config"]["more"]), ("a", {"x-y": {"z": [1, -2]}}))
        model = insight_topology.parse_python_project("SharedResource(id='api', type='http', name='API', config=dict(host='h', port=8081, tls=dict(on=True)))")
        self.assertEqual(model["resources"][0]["config"], {"host": "h", "port": 8081, "tls": {"on": True}})
        for unsafe in ("dict(a=open('x'))", "dict(**values)", "dict([('a', 1)])", "{**x}"):
            self.assertEqual(insight_topology.parse_python_project(f"SharedResource(id='api', config={unsafe})")["resources"][0]["config"], {})


class AgentTests(unittest.TestCase):
    ITEM = {"id": "11111111-2222-3333-4444-555555555555", "applicationId": "orders", "packageId": "orders:1.0.0", "state": "RUNNING", "environment": "dev",
            "runtimeGeneration": "g1", "starterStates": {"a": "STARTED", "b": "STARTED"}, "desiredInstances": 1}

    def test_generations_tell_what_changed(self):
        item = {"runtimeGeneration": "g1"}
        live_starters.next_generation(item)
        live_starters.next_generation(item)
        self.assertNotEqual(item["runtimeGeneration"], "g1")  # older agents restart
        self.assertEqual(live_starters.base_generation(item), "g1")
        item["runtimeGeneration"] = "g9"  # a restart by the operator
        self.assertEqual(live_starters.base_generation(item), "g9")
        item["configurationPending"] = True
        live_starters.next_generation(item)
        self.assertEqual(live_starters.base_generation(item), item["runtimeGeneration"])

    def run_agent(self, answer):
        """Reconcile twice with a stopped Starter Task in between; the number of starts and the reports."""
        class Process:
            pid, returncode = 12345, None
            def poll(self): return self.returncode
            def terminate(self): self.returncode = 0
            def kill(self): self.returncode = -9
            def wait(self, timeout=None): return 0
        started, reports = [], []

        async def scenario(folder):
            agent = PythonAgent(Settings("https://control.example", "agent-key", "remote-host", state_dir=folder))

            async def package_of(_item):
                body = io.BytesIO()
                with zipfile.ZipFile(body, "w") as archive:
                    archive.writestr("application/main.py", "")
                return body.getvalue(), ""

            async def report(_item, **values):
                reports.append(values)
            agent._package, agent._report = package_of, report
            item = json.loads(json.dumps(self.ITEM))
            await agent._reconcile_local(item)
            log = agent._deployment_dir(item["id"]) / "instance-1.log"
            status = log.with_suffix(live_starters.STATUS_SUFFIX)
            if answer is not None:
                status.write_text(json.dumps({"revision": "old", "running": ["a", "b"], "errors": {}}), encoding="utf-8")
            item["starterStates"]["b"] = "STOPPED"
            live_starters.next_generation(item)

            async def worker():
                for _ in range(100):
                    control = live_starters._read(log.with_suffix(live_starters.CONTROL_SUFFIX)) or {}
                    if control.get("enabled") == ["a"] and answer is not None:
                        return status.write_text(json.dumps({"revision": control["revision"], "running": ["a"], "errors": answer}), encoding="utf-8")
                    await asyncio.sleep(.03)
            task = asyncio.create_task(worker())
            await agent._reconcile_local(item)
            await agent._reconcile_local(item)
            task.cancel()
            await agent.close()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name, \
                patch("administrator.agent.main.extract_python_package", side_effect=lambda _body, target, _digest: target.mkdir(parents=True) or {"applicationId": "orders"}), \
                patch("administrator.agent.main.subprocess.Popen", side_effect=lambda *args, **kwargs: started.append(kwargs) or Process()):
            asyncio.run(scenario(Path(name)))
        return started, reports

    def test_the_agent_switches_a_starter_in_the_running_worker(self):
        started, reports = self.run_agent({})
        self.assertEqual(len(started), 1)
        self.assertIn("MINA_STARTERS_FILE", started[0]["env"])
        self.assertEqual(reports[-1]["state"], "RUNNING")

    def test_the_agent_restarts_an_older_export(self):
        started, _reports = self.run_agent(None)
        self.assertEqual([value["env"]["MINA_ENABLED_STARTERS"] for value in started], ['["a", "b"]', '["a"]'])

    def test_the_agent_reports_a_starter_that_could_not_start(self):
        started, _reports = self.run_agent({"a": "Port 1 is already in use"})
        self.assertEqual(len(started), 1)
        with tempfile.TemporaryDirectory() as name:
            log = Path(name) / "instance-1.log"
            log.with_suffix(live_starters.STATUS_SUFFIX).write_text(json.dumps({"errors": {"a": "Port 1 is already in use"}}), encoding="utf-8")
            health = live_starters.with_errors({"status": "HEALTHY", "message": "ok"}, [log])
            self.assertEqual((health["status"], health["message"]), ("DEGRADED", "Starter Task a could not start: Port 1 is already in use"))
            self.assertEqual(live_starters.with_errors({"status": "UNHEALTHY"}, [log]), {"status": "UNHEALTHY"})


if __name__ == "__main__":
    unittest.main()
