import io
import csv
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from unittest.mock import patch
from pathlib import Path

from fastapi.testclient import TestClient

from administrator.app import main


def package_bytes(*, unsafe=False, target="on-prem", package_format="mina-deployment", lookups=False, version="1.2.3", table="Countries"):
    manifest = {
        "format": package_format, "formatVersion": 1,
        "artifact": "orders", "version": version, "applicationName": "Orders",
        "target": target, "environments": ["dev", "production"],
        "secretKeysByEnvironment": {"dev": ["DB_PASSWORD"], "production": ["DB_PASSWORD", "API_KEY"]},
        "starterTaskIds": ["main"], "includedTaskIds": ["main", "shared"],
    }
    if lookups:
        manifest.update(applicationId="orders", runtimeLookupVersion=1, runtimeLookupTables=[table])
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("application/project.json", json.dumps({"id": "orders", "properties":{"dev":[], "production":[]}}))
        archive.writestr("application/tasks/main.json", json.dumps({"id": "main", "name":"Orders Receiver", "kind":"starter", "activities":[{"id":"start", "name":"Start", "type":"start"}]}))
        archive.writestr("application/tasks/shared.json", json.dumps({"id": "shared", "name":"Shared Mapping", "kind":"subtask", "activities":[]}))
        archive.writestr("environments/dev.json", json.dumps([]))
        archive.writestr("environments/production.json", json.dumps([]))
        if unsafe:
            archive.writestr("../outside.txt", "unsafe")
    return output.getvalue()


def python_package_bytes():
    manifest = {
        "format": "mina-deployment", "formatVersion": 2,
        "artifact": "python-orders", "version": "1.0.0", "applicationName": "Python Orders", "target": "on-prem",
        "environments": ["dev"], "starterTaskIds": ["main"], "includedTaskIds": ["main"],
        "pythonSource": {"entrypoint": "application/python/project.py", "formatVersion": 1},
        "taskInventory": [{"id": "main", "name": "Orders Receiver", "kind": "starter", "starter": True, "activityCount": 1, "activities": [{"id": "start", "name": "Start", "type": "start"}]}],
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("application/python/project.py", "def build_project():\n    return None\n")
        archive.writestr("environments/dev.json", json.dumps([]))
    return output.getvalue()


def raw_python_package_bytes():
    manifest = {
        "format": "mina-deployment", "formatVersion": 2,
        "artifact": "raw-orders", "version": "1.0.0", "applicationName": "Raw Orders", "target": "on-prem",
        "environments": ["dev"], "starterTaskIds": ["main"], "includedTaskIds": ["main"],
        "runtime": "python-async-standalone",
        "pythonSource": {"entrypoint": "application/main.py", "formatVersion": 2},
        "taskInventory": [{"id": "main", "name": "Main", "kind": "starter", "starter": True, "activityCount": 1, "activities": []}],
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        for path in ("application/__init__.py", "application/config.py", "application/core.py", "application/registry.py", "application/main.py"):
            archive.writestr(path, "# Python application\n")
    return output.getvalue()


class AdministratorTests(unittest.TestCase):
    def test_raw_python_package_uses_direct_entrypoint(self):
        manifest, _ = main.inspect_archive(raw_python_package_bytes())
        self.assertEqual(manifest['runtime'], 'python-async-standalone')
        self.assertEqual(manifest['pythonSource']['entrypoint'], 'application/main.py')

    def test_raw_python_runtime_arguments_do_not_use_mina_worker(self):
        item = {'packageStoragePath': 'team/raw-orders/1.0.0', 'environment': 'dev',
                'pythonSource': {'entrypoint': 'application/main.py', 'formatVersion': 2}}
        with patch.object(main, 'RUNTIME_COMMAND', ''):
            self.assertEqual(main.runtime_arguments(item, 'instance-1'),
                             [sys.executable, '-m', 'application.main', '--environment', 'dev'])

    def test_frozen_control_plane_uses_configured_interpreter_for_python_archives(self):
        item = {'packageStoragePath': 'team/raw-orders/1.0.0', 'environment': 'dev',
                'pythonSource': {'entrypoint': 'application/main.py', 'formatVersion': 2}}
        with patch.object(sys, 'frozen', True, create=True), patch.object(main, 'env_value', return_value=''):
            with self.assertRaises(main.HTTPException) as failure:
                main.runtime_arguments(item, 'instance-1')
            self.assertEqual(failure.exception.status_code, 409)
        with patch.object(sys, 'frozen', True, create=True), \
                patch.object(main, 'env_value', return_value='/opt/mina runtime/bin/python'):
            self.assertEqual(main.runtime_arguments(item, 'instance-1'),
                             ['/opt/mina runtime/bin/python', '-m', 'application.main', '--environment', 'dev'])

    def test_frozen_linux_workers_use_original_library_search_path(self):
        with patch.object(sys, 'platform', 'linux'), patch.object(sys, 'frozen', True, create=True):
            with patch.dict('os.environ', {'LD_LIBRARY_PATH': '/bundle/_internal', 'LD_LIBRARY_PATH_ORIG': '/approved/lib'}, clear=True):
                self.assertEqual(main.worker_environment(), {'LD_LIBRARY_PATH': '/approved/lib'})
            with patch.dict('os.environ', {'LD_LIBRARY_PATH': '/bundle/_internal'}, clear=True):
                self.assertNotIn('LD_LIBRARY_PATH', main.worker_environment())

    def test_administrator_version_accepts_build_or_runtime_override(self):
        with patch.dict("os.environ", {"MINA_ADMIN_VERSION": "3.4.5"}):
            self.assertEqual(main.administrator_version(), "3.4.5")

    def test_control_desk_assets_are_served(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("/control-desk.js", page.text)
        self.assertIn("/control-desk.css", page.text)
        self.assertEqual(self.client.get("/control-desk.js").status_code, 200)

    def test_health_monitor_records_stalled_worker_and_recovery_without_state_change(self):
        from administrator.app.deployment_health import prepare_worker_heartbeat

        instance = {'id': 'orders-1', 'state': 'RUNNING'}
        deployment = {'id': 'orders', 'state': 'RUNNING', 'machine': 'localhost', 'instances': [instance]}
        main.write_json(main.DEPLOYMENTS_FILE, [deployment])
        marker = Path(prepare_worker_heartbeat(main.LOGS_DIR / 'orders-1.log')['MINA_WORKER_HEARTBEAT_FILE'])
        url = '/api/deployments/orders/health?history=true'
        with patch.object(main, 'instance_running', return_value=True):
            self.assertEqual(self.client.get(url).json()['source'], 'process')
            marker.touch()
            main.sample_deployment_health()
            old = time.time() - 60
            os.utime(marker, (old, old))
            main.sample_deployment_health()
            main.sample_deployment_health()
            health = self.client.get(url).json()
            self.assertEqual(health['status'], 'UNRESPONSIVE')
            self.assertEqual(health['checks'][0]['instanceId'], 'orders-1')
            self.assertEqual([row['status'] for row in health['history']], ['HEALTHY', 'UNRESPONSIVE'])
            self.assertTrue(health['sampledAt'])
            report = self.client.get('/api/deployment-health').json()['deployments'][0]
            self.assertTrue(report['needsAttention'])
            self.assertEqual(report['state'], 'RUNNING')
            marker.touch()
            main.sample_deployment_health()
            self.assertEqual(self.client.get(url).json()['history'][-1]['status'], 'HEALTHY')
            prepare_worker_heartbeat(main.LOGS_DIR / 'orders-1.log')
            self.assertFalse(marker.exists())
            deployment['healthCheckEnabled'] = False
            main.write_json(main.DEPLOYMENTS_FILE, [deployment])
            self.assertFalse(self.client.get('/api/deployment-health').json()['deployments'][0]['needsAttention'])

    def test_stale_agent_report_separate_from_worker_health(self):
        item = {'state': 'RUNNING', 'dataPlaneId': 'remote', 'healthReport': {
            'status': 'UNRESPONSIVE', 'checkedAt': main.now(), 'source': 'runtime-heartbeat'}}
        self.assertEqual(main.deployment_health(item)['status'], 'UNRESPONSIVE')
        item['healthReport']['checkedAt'] = '2000-01-01T00:00:00Z'
        self.assertEqual(main.deployment_health(item)['status'], 'STALE')
        item.pop('healthReport')
        item['updatedAt'] = '2000-01-01T00:00:00Z'
        self.assertEqual(main.deployment_health(item)['status'], 'STALE')
        item['state'] = 'STOPPED'
        self.assertEqual(main.deployment_health(item)['status'], 'PENDING')

    def test_register_and_rotate_machine_agent_key_with_capacity(self):
        scope = {"id":"qa-secondary", "name":"QA Secondary", "type":"agent", "capacity":1,
                 "namespaces":["orders"], "environments":["dev"], "provisionRuntime":True}
        added = self.client.post("/api/data-planes", json=scope)
        self.assertEqual(added.status_code, 200, added.text)
        self.assertEqual(added.headers["Cache-Control"], "no-store")
        token = added.json()["agentKey"]
        auth = {"X-Control-Plane-Key":token}
        self.assertNotIn(token, main.MACHINES_FILE.read_text())
        self.assertEqual(self.client.post('/api/data-planes/qa-secondary/heartbeat', headers=auth, json={}).status_code, 200)
        self.assertEqual(self.client.post('/api/data-planes/localhost/heartbeat', headers=auth, json={}).status_code, 401)
        self.assertEqual(self.client.get('/api/data-planes/qa-secondary/agent/deployments', headers=auth).status_code, 200)
        self.assertEqual(self.client.post('/api/data-planes/qa-secondary/heartbeat', headers=auth,
                                         json={'telemetry':{'system':[]}}).status_code, 422)
        self.assertEqual(self.client.get('/api/packages', headers=auth).status_code, 401)
        self.assertNotIn("agentKeyHash", self.client.get('/api/data-planes/qa-secondary').json())
        self.assertEqual(self.client.get("/api/capabilities?dataPlaneId=qa-secondary").json()[0]["health"], "RUNNING")
        package = self.upload().json()
        request = {"packageId":package["packageId"], "environment":"dev", "machine":"QA Secondary",
                   "namespace":"orders", "secrets":{"DB_PASSWORD":"fixture"}}
        deployed = self.client.post("/api/deployments", json=request)
        self.assertEqual(deployed.status_code, 200, deployed.text)
        self.assertEqual(deployed.json()["machine"], "qa-secondary")
        report = f"/api/data-planes/qa-secondary/agent/deployments/{deployed.json()['id']}/report"
        self.assertEqual(self.client.post(report, headers=auth, json={'instances':['invalid']}).status_code, 422)
        self.assertEqual(self.client.post("/api/deployments", json=request).status_code, 409)
        self.assertEqual(self.client.get('/api/data-planes/qa-secondary').json()['freeSlots'], 0)
        self.assertEqual(self.client.put('/api/data-planes/qa-secondary', json={**scope, "acceptDeployments":False}).status_code, 200)
        self.assertEqual(self.client.post(f"/api/deployments/{deployed.json()['id']}/start").status_code, 409)
        self.assertEqual(self.client.post(f"/api/deployments/{deployed.json()['id']}/undeploy").status_code, 200)
        self.assertEqual(self.client.get('/api/data-planes/qa-secondary').json()['freeSlots'], 1)
        rotated = self.client.post('/api/data-planes/qa-secondary/agent-key').json()['agentKey']
        self.assertEqual(self.client.post('/api/data-planes/qa-secondary/heartbeat', headers=auth, json={}).status_code, 401)
        self.assertEqual(self.client.post('/api/data-planes/qa-secondary/heartbeat', headers={"X-Control-Plane-Key":rotated}, json={}).status_code, 200)

    def test_worker_survives_control_plane_owner_change_and_checks_kill_identity(self):
        package = self.upload().json()
        item = self.client.post('/api/deployments', json={"packageId":package['packageId'], "environment":"dev",
                                 "secrets":{"DB_PASSWORD":"fixture"}}).json()
        path = f"/api/deployments/{item['id']}"
        worker = self.client.post(f"{path}/start").json()["instances"][0]
        handle = main.PROCESS_HANDLES.pop(worker["id"])
        try:
            with patch.object(main, "RUN_ID", "replacement-control-plane"):
                main.reconcile_instances()
                self.assertEqual(self.client.get(path).json()["state"], "RUNNING")
                report = self.client.get(f"/api/operator/runtime-workers?deploymentId={item['id']}").json()["workers"][0]
                self.assertEqual(report["pid"], handle.pid)
                self.assertTrue(report["threads"])
                kill_path = f"{path}/instances/{worker['id']}/kill"
                self.assertEqual(self.client.post(kill_path, params={"expectedPid":handle.pid+1, "expectedStart":report["startedAt"]}).status_code, 409)
                self.assertIsNone(handle.poll())
                result = self.client.post(kill_path, params={"expectedPid":handle.pid, "expectedStart":report["startedAt"]})
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(self.client.get(path).json()["state"], "STOPPED")
        finally:
            if handle.poll() is None:
                handle.kill()
            handle.wait(timeout=10)

    def setUp(self):
        # Windows can release a just-killed worker's log handle a moment late under load;
        # a leftover temp file must not turn a passing test into an error.
        self.temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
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
        # Without these two the suite wrote into the real administrator/data
        # (one more "High CPU" alert rule per run).
        main.ALERTS_FILE, main.PROCESS_STATES_FILE = root / "alerts.json", root / "process-states.json"
        access = patch.object(main, "API_KEY", "admin-test-key")
        access.start()
        self.addCleanup(access.stop)
        main.RUNTIME_COMMAND = f'"{sys.executable}" -c "import time; time.sleep(60)"'
        self.client_context = TestClient(main.app, base_url='http://localhost', client=('127.0.0.1', 50000),
                                         headers={'X-Admin-Key': 'admin-test-key'})
        self.client = self.client_context.__enter__()

    def tearDown(self):
        for deployment in main.read_json(main.DEPLOYMENTS_FILE, []):
            main.terminate_instances(deployment, force=True)
        self.client_context.__exit__(None, None, None)
        self.temporary.cleanup()

    def upload(self, body=None, overwrite=False):
        return self.client.post("/api/packages" + ("?overwrite=true" if overwrite else ""), files={"file": ("orders.mpkg", body or package_bytes(), "application/zip")})

    def test_preflight_requires_secret_names_and_does_not_create_deployment(self):
        self.assertEqual(self.upload().status_code, 200)
        target = {"packageId": "orders:1.2.3", "environment": "dev", "dataPlaneId": "localhost"}
        endpoint = "/api/deployments/preflight"
        missing = self.client.post(endpoint, json=target)
        self.assertEqual(missing.status_code, 200, missing.text)
        self.assertFalse(missing.json()["ready"])
        self.assertEqual(missing.json()["missingSecrets"], ["DB_PASSWORD"])
        ready = self.client.post(endpoint, json={**target, "configuredSecretNames": ["DB_PASSWORD"]})
        self.assertEqual(ready.status_code, 200, ready.text)
        self.assertTrue(ready.json()["ready"])
        self.assertEqual(self.client.get("/api/deployments").json(), [])
        self.assertEqual(main.read_json(main.SECRETS_FILE, {}), {})
        self.assertEqual(self.client.post(endpoint, json={**target, "environment": "unknown"}).status_code, 400)
        self.assertEqual(self.client.post("/api/deployments", json=target).status_code, 422)
        deployed = self.client.post("/api/deployments", json={**target, "secrets": {"DB_PASSWORD": "example-only"}})
        self.assertEqual(deployed.status_code, 200, deployed.text)
        repeated = self.client.post(endpoint, json={**target, "configuredSecretNames": ["DB_PASSWORD"]}).json()
        self.assertTrue(any("already have" in warning for warning in repeated["warnings"]))
        self.assertEqual(len(self.client.get("/api/deployments").json()), 1)

    def test_lookup_version_chain_and_conflicts(self):
        for version in ('1.2.3','2.0.0','3.0.0'):
            self.assertEqual(self.upload(package_bytes(lookups=True, version=version)).status_code, 200)
        target = dict(environment='dev', secrets={'DB_PASSWORD':'test'})
        def deploy(version, **options):
            return self.client.post('/api/deployments', json={**target, 'packageId':'orders:'+version, **options})
        def endpoint(item):
            return '/api/deployments/'+item['id']+'/lookup-tables'
        first = deploy('1.2.3').json()
        edit = dict(environment='dev', packageId=first['packageId'], revision=0, table='Countries',
                    key='CA', value=False, action='add')
        self.assertEqual(self.client.put(endpoint(first),json=edit).status_code,200)
        check = self.client.post('/api/deployments/preflight',json=dict(environment='dev',packageId='orders:2.0.0',
                                 configuredSecretNames=['DB_PASSWORD'])).json()
        self.assertEqual(check['lookupSource'],dict(lookupSourceId=first['id'],lookupSourceRevision=1))
        edit.update(revision=1,value=0,action='update')
        self.assertEqual(self.client.put(endpoint(first),json=edit).status_code,200)
        self.assertEqual(deploy('2.0.0',**check['lookupSource']).status_code,409)
        self.assertEqual(deploy('2.0.0',lookupSourceId=first['id'],environment='production',
                                 secrets={'DB_PASSWORD':'x','API_KEY':'y'}).status_code,409)
        self.assertEqual(self.client.post('/api/deployments/'+first['id']+'/undeploy').status_code,200)
        second = deploy('2.0.0').json()
        self.assertEqual(second['lookupSourceId'],first['id'])
        self.assertEqual(self.client.get(endpoint(second)).json()['revision'],2)
        edit.update(revision=2,packageId=second['packageId'],value='new')
        self.assertEqual(self.client.put(endpoint(second),json=edit).status_code,200)
        self.assertEqual(self.client.get(endpoint(first)).json()['tables']['Countries']['CA'],0)
        third = deploy('3.0.0').json()
        self.assertEqual(third['lookupSourceId'],second['id'])
        self.assertEqual(self.client.get(endpoint(third)).json()['tables']['Countries']['CA'],'new')
        parallel = deploy('3.0.0').json()
        self.assertEqual(self.client.get(endpoint(parallel)).json()['tables'],{})
        self.assertEqual(deploy('1.2.3').status_code,409)
        rollback = deploy('1.2.3',lookupSourceId=third['id']).json()
        self.assertEqual(self.client.get(endpoint(rollback)).json()['tables']['Countries']['CA'],'new')
        clean = deploy('2.0.0',lookupSourceId='none').json()
        self.assertEqual(self.client.get(endpoint(clean)).json()['tables'],{})

    def test_inactive_lookup_survives_missing_table_and_rollback(self):
        self.assertEqual(self.upload(package_bytes(lookups=True)).status_code,200)
        self.assertEqual(self.upload(package_bytes(lookups=True, version='2.0.0', table='Regions')).status_code,200)
        def deploy(version):
            response = self.client.post('/api/deployments',json=dict(packageId='orders:'+version,
                                        environment='dev', secrets={'DB_PASSWORD':'test'}))
            self.assertEqual(response.status_code,200,response.text)
            return '/api/deployments/'+response.json()['id']+'/lookup-tables'
        first = deploy('1.2.3')
        edit = dict(environment='dev', packageId='orders:1.2.3', revision=0, table='Countries',
                    key='CA', value='Canada', action='add')
        self.assertEqual(self.client.put(first,json=edit).status_code,200)
        second = deploy('2.0.0')
        self.assertEqual(self.client.get(second).json()['names'],['Regions'])
        self.assertEqual(self.client.put(second,json={**edit,'packageId':'orders:2.0.0','revision':1}).status_code,400)
        restored = self.client.get(deploy('1.2.3')).json()
        self.assertEqual(restored['names'],['Countries'])
        self.assertEqual(restored['tables']['Countries']['CA'],'Canada')

    def test_lookup_source_scope(self):
        source = dict(id='source', teamId='team', applicationId='app', target='on-prem',
                      namespace='default', environment='dev', packageId='app:1', state='STOPPED')
        target = main.DeploymentRequest(packageId='app:2', environment='dev', lookupSourceId='source')
        for field in ('teamId','applicationId','target','namespace','environment'):
            with self.subTest(field=field), self.assertRaises(main.HTTPException) as error:
                main.previous_lookups(target, 'team', source, [{**source,field:'other'}])
            self.assertEqual(error.exception.status_code,409)

    def test_live_lookup_overrides_and_revisions(self):
        self.assertEqual(self.upload(package_bytes(lookups=True)).status_code,200)
        deployment = self.client.post('/api/deployments',json={'packageId':'orders:1.2.3','environment':'dev',
            'secrets':{'DB_PASSWORD':'test'}}).json()
        endpoint = f"/api/deployments/{deployment['id']}/lookup-tables"
        self.assertEqual(self.client.get(endpoint).json()['names'],['Countries'])
        edit = dict(environment='dev', packageId='orders:1.2.3', revision=0, table='Countries', key='CA',
                    value='Canada', action='add')
        self.assertEqual(self.client.put(endpoint,json={**edit,'environment':'production'}).status_code,409)
        self.assertEqual(self.client.put(endpoint,json={**edit,'table':'other'}).status_code,400)
        self.assertEqual(self.client.put(endpoint,json=edit).json(),{'revision':1})
        self.assertEqual(self.client.put(endpoint,json=edit).status_code,409)
        edit.update(revision=1,action='update',value=False)
        self.assertEqual(self.client.put(endpoint,json=edit).json(),{'revision':2})
        self.assertIs(self.client.get(endpoint).json()['tables']['Countries']['CA'],False)
        self.assertNotIn('Canada',main.AUDIT_FILE.read_text())
        edit.update(revision=2,action='remove')
        self.assertEqual(self.client.put(endpoint,json=edit).json(),{'revision':3})
        self.assertEqual(self.client.get(endpoint).json()['tables']['Countries'],{})

    def test_upload_preserves_independent_previous_version(self):
        other = self.upload(package_bytes(version="1.2.3.previous")).json()
        self.assertEqual(self.upload().status_code, 200)
        self.assertTrue((main.stored_package_path(other) / "manifest.json").is_file())

    def test_nested_manifests_are_not_deployments(self):
        data = io.BytesIO(package_bytes())
        with zipfile.ZipFile(data, "a") as archive:
            archive.writestr("assets/manifest.json", '{"artifact":"embedded","version":"2"}')
        self.assertEqual(self.upload(data.getvalue()).status_code, 200)
        self.assertEqual([item["packageId"] for item in main.package_inventory()], ["orders:1.2.3"])

    def test_failed_inventory_commit_restores_package(self):
        original = self.upload().json()
        write = main.write_json
        def fail_index(path, value):
            if path == main.PACKAGES_FILE:
                raise OSError("Inventory write failed")
            return write(path, value)
        with patch.object(main, "write_json", side_effect=fail_index):
            self.assertGreaterEqual(self.upload(package_bytes(target="cloud"), overwrite=True).status_code, 400)
        self.assertEqual(main.read_json(main.stored_package_path(original) / "manifest.json", {})["target"], "on-prem")
        self.assertEqual(main.package_inventory()[0]["sha256"], original["sha256"])

    def test_failed_delete_retains_package(self):
        original = self.upload().json()
        with patch.object(main, "write_json", side_effect=OSError("Inventory write failed")):
            with self.assertRaises(OSError):
                main._commit_package_change(main.stored_package_path(original), None, [])
        self.assertTrue((main.stored_package_path(original) / "manifest.json").is_file())
        self.assertEqual(main.package_inventory(), [original])

    def test_legacy_package_replacement_keeps_original_storage(self):
        root = main.PACKAGES_DIR / "orders" / "1.2.3"
        with zipfile.ZipFile(io.BytesIO(package_bytes())) as archive:
            archive.extractall(root)
        first = main.package_inventory()
        self.assertEqual(len(first), 1)
        updated = self.upload(package_bytes(target="cloud"), overwrite=True).json()
        self.assertEqual(main.stored_package_path(updated), root)
        self.assertEqual(main.read_json(root / "manifest.json", {})["target"], "cloud")
        self.assertEqual(main.package_inventory(), [updated])

    def test_package_storage_aliases_are_not_overwrites(self):
        original = self.upload(package_bytes(version="1.0-QA")).json()
        for version in ("1.0-qa", "1.0+QA"):
            self.assertEqual(self.upload(package_bytes(version=version)).status_code, 409)
        self.assertEqual(main.package_inventory(), [original])

    def test_concurrent_uploads_preserve_inventory_and_history(self):
        from concurrent.futures import ThreadPoolExecutor
        versions = [f"1.0.{n}" for n in range(12)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda version: self.upload(package_bytes(version=version)), versions))
        self.assertTrue(all(response.status_code == 200 for response in results))
        self.assertCountEqual([item["version"] for item in main.read_json(main.PACKAGES_FILE, [])], versions)
        self.assertEqual(len(main.read_json(main.REVISIONS_FILE, [])), len(versions))

    def test_concurrent_revisions_after_history_trimming(self):
        from concurrent.futures import ThreadPoolExecutor
        main.write_json(main.REVISIONS_FILE, [{"assetType":"deployment", "assetId":"orders", "revision":517}])
        def save(n):
            main.audit("save", str(n))
            return main.record_revision("deployment", "orders", "save", {"n":n}, actor="qa", team_id="orders")["revision"]
        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertCountEqual(pool.map(save, range(24)), range(518, 542))
        self.assertEqual(len(main.read_json(main.REVISIONS_FILE, [])), 25)
        self.assertCountEqual([item["target"] for item in main.read_json(main.AUDIT_FILE, []) if item["action"] == "save"],
                              [str(n) for n in range(24)])

    def test_package_delete_blocks_deployments_then_removes_archive(self):
        package = self.upload().json()
        url = f"/api/packages/orders/1.2.3?teamId={package['teamId']}"
        destination = main.PACKAGES_DIR / package['storagePath']
        for state in ('RUNNING', 'STOPPED', 'FAILED', 'DEPLOYED'):
            main.write_json(main.DEPLOYMENTS_FILE, [{'id': 'delete-guard', 'packageId': 'orders:1.2.3', 'teamId': package['teamId'], 'state': state, 'instances': []}])
            self.assertEqual(self.client.delete(url).status_code, 409)
            self.assertTrue(destination.exists())
        main.write_json(main.DEPLOYMENTS_FILE, [{'id': 'delete-guard', 'packageId': 'orders:1.2.3', 'teamId': package['teamId'], 'state': 'UNDEPLOYED', 'instances': []}])
        self.assertEqual(self.client.delete(url).status_code, 200)
        self.assertFalse(destination.exists())
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.assertTrue(any(item.get('action') == 'package.delete' for item in main.read_json(main.AUDIT_FILE, [])))

    def test_packages_view_exposes_delete_action(self):
        script = self.client.get('/control-desk.js').text
        self.assertIn('data-desk-package="delete"', script)
        self.assertIn('await deletePackage(button.dataset.package, button.dataset.team)', script)

    def test_package_deployment_secrets_lifecycle_and_audit(self):
        uploaded = self.upload()
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        package = uploaded.json()
        self.assertEqual(package["packageId"], "orders:1.2.3")
        self.assertEqual(package["status"], "VALIDATED")
        self.assertEqual(len(package["sha256"]), 64)
        self.assertEqual(package["starterTaskIds"], ["main"])

        legacy = self.client.post("/api/packages", files={"file": ("orders.mpkg", package_bytes(package_format="integration-fabric-deployment"), "application/zip")})
        self.assertEqual(legacy.status_code, 400, legacy.text)
        retired = self.client.post("/api/packages", files={"file": ("orders.IFPKG", package_bytes(), "application/zip")})
        self.assertEqual(retired.status_code, 400, retired.text)

        missing = self.client.post("/api/deployments", json={"packageId": "orders:1.2.3", "environment": "dev", "machine": "localhost", "instances": 1})
        self.assertEqual(missing.status_code, 422)
        created = self.client.post("/api/deployments", json={"packageId": "orders:1.2.3", "environment": "dev", "machine": "localhost", "instances": 1, "secrets": {"DB_PASSWORD": "do-not-return"}})
        self.assertEqual(created.status_code, 200, created.text)
        deployment_id = created.json()["id"]
        detail = self.client.get(f"/api/deployments/{deployment_id}").json()
        self.assertNotIn("do-not-return", json.dumps(detail))
        self.assertTrue(detail["secrets"][0]["configured"])

        started = self.client.post(f"/api/deployments/{deployment_id}/start")
        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(started.json()["state"], "RUNNING")
        self.assertGreater(started.json()["instances"][0]["pid"], 0)
        invalid = self.client.post(f"/api/deployments/{deployment_id}/start")
        self.assertEqual(invalid.status_code, 409)
        stopped = self.client.post(f"/api/deployments/{deployment_id}/stop")
        self.assertEqual(stopped.json()["state"], "STOPPED")
        undeployed = self.client.post(f"/api/deployments/{deployment_id}/undeploy")
        self.assertEqual(undeployed.json()["state"], "UNDEPLOYED")
        self.assertGreaterEqual(len(self.client.get("/api/audit").json()), 5)

    def test_rolling_failure_restores_configuration_and_keeps_untouched_worker(self):
        self.enterContext(patch('administrator.app.deployment_health.LAUNCH_SECONDS', 0))  # this worker command sends no heartbeat
        self.assertEqual(self.upload().status_code, 200)
        created = self.client.post('/api/deployments', json={
            'packageId': 'orders:1.2.3', 'environment': 'dev', 'machine': 'localhost', 'instances': 2,
            'secrets': {'DB_PASSWORD': 'previous-secret'}}).json()
        url = f"/api/deployments/{created['id']}"
        before = self.client.post(url + '/start').json()
        self.assertEqual(before['state'], 'RUNNING')
        second_pid = before['instances'][1]['pid']
        real_start = main.start_instance

        def fail_candidate(item, ordinal):
            if item['environment'] == 'production':
                raise RuntimeError('Synthetic startup failure')
            return real_start(item, ordinal)

        with patch.object(main, 'start_instance', side_effect=fail_candidate), patch.object(main, 'wait_for_replacement'):
            failed = self.client.put(url + '/configuration', json={
                'environment': 'production', 'secrets': {'DB_PASSWORD': 'new-secret', 'API_KEY': 'new-key'}, 'rolling': True})
        self.assertEqual(failed.status_code, 409, failed.text)
        self.assertIn('previous configuration restored', failed.text)
        actual = self.client.get(url).json()
        self.assertEqual(actual['environment'], 'dev')
        self.assertEqual(actual['state'], 'RUNNING')
        self.assertNotEqual(actual['instances'][0]['pid'], before['instances'][0]['pid'])
        self.assertEqual(actual['instances'][1]['pid'], second_pid)
        self.assertEqual(main.deployment_secret_values(created['id']), {'DB_PASSWORD': 'previous-secret'})

    def test_opt_in_worker_recovery_is_bounded_and_leaves_other_slot_in_place(self):
        self.assertEqual(self.upload().status_code, 200)
        created = self.client.post('/api/deployments', json={
            'packageId': 'orders:1.2.3', 'environment': 'dev', 'machine': 'localhost', 'instances': 2,
            'secrets': {'DB_PASSWORD': 'test'}}).json()
        url = f"/api/deployments/{created['id']}"
        before = self.client.post(url + '/start').json()
        configured = self.client.put(url + '/configuration', json={'restartOnFailure': True, 'redeploy': False})
        self.assertEqual(configured.status_code, 200, configured.text)
        worker = main.PROCESS_HANDLES[before['instances'][0]['id']]
        worker.kill()
        worker.wait(5)
        main.reconcile_instances()
        rows = main.read_json(main.DEPLOYMENTS_FILE, [])
        rows[0]['instances'][0]['restartAfter'] = '2000-01-01T00:00:00+00:00'
        main.write_json(main.DEPLOYMENTS_FILE, rows)
        actual = self.client.get(url).json()
        self.assertNotEqual(actual['instances'][0]['pid'], before['instances'][0]['pid'])
        self.assertEqual(actual['instances'][0]['restartAttempts'], 1)
        self.assertEqual(actual['instances'][1]['pid'], before['instances'][1]['pid'])
        stopped = self.client.post(url + '/stop').json()
        self.assertEqual(stopped['state'], 'STOPPED')
        self.assertEqual(self.client.get(url).json()['state'], 'STOPPED')

    def test_health_reads_and_instance_lifecycle_keep_the_other_worker_running(self):
        self.enterContext(patch('administrator.app.deployment_health.LAUNCH_SECONDS', 0))  # this worker command sends no heartbeat
        package = self.upload().json()
        created = self.client.post("/api/deployments", json={
            "packageId": package["packageId"], "environment": "dev", "machine": "localhost",
            "instances": 2, "secrets": {"DB_PASSWORD": "fixture"},
        })
        self.assertEqual(created.status_code, 200, created.text)
        path = f"/api/deployments/{created.json()['id']}"
        started = self.client.post(f"{path}/start")
        self.assertEqual(started.status_code, 200, started.text)
        first, second = started.json()["instances"]
        first_worker = main.PROCESS_HANDLES[first["id"]]
        second_worker = main.PROCESS_HANDLES[second["id"]]
        self.assertEqual(self.client.get(f"{path}/health").json()["status"], "HEALTHY")
        self.assertEqual(self.client.get(f"{path}/health").json()["status"], "HEALTHY")
        self.assertIsNone(first_worker.poll())
        self.assertIsNone(second_worker.poll())
        instance_path = f"{path}/instances/{first['id']}"
        restarted = self.client.post(f"{instance_path}/restart")
        self.assertEqual(restarted.status_code, 200, restarted.text)
        self.assertIsNotNone(first_worker.poll())
        self.assertIsNot(main.PROCESS_HANDLES[first["id"]], first_worker)
        self.assertIs(main.PROCESS_HANDLES[second["id"]], second_worker)
        self.assertEqual(self.client.post(f"{instance_path}/stop").json()["state"], "STOPPED")
        self.assertIsNone(second_worker.poll())
        self.assertEqual(self.client.post(f"{instance_path}/start").json()["state"], "RUNNING")
        self.assertIs(main.PROCESS_HANDLES[second["id"]], second_worker)
        self.assertEqual(self.client.post(f"{path}/stop").json()["state"], "STOPPED")
        self.assertIsNotNone(second_worker.poll())
        if sys.platform == "win32":
            for instance in (first, second):
                Path(instance["log"]).unlink()

    def test_rejects_unsafe_and_incomplete_packages(self):
        unsafe = self.upload(package_bytes(unsafe=True))
        self.assertEqual(unsafe.status_code, 400)
        self.assertIn("Unsafe package path", unsafe.json()["detail"])
        broken = io.BytesIO()
        with zipfile.ZipFile(broken, "w") as archive:
            archive.writestr("manifest.json", json.dumps({"format": "mina-deployment", "formatVersion": 1}))
        response = self.upload(broken.getvalue())
        self.assertEqual(response.status_code, 400)

    def test_python_source_package_does_not_require_json_application_descriptors(self):
        response = self.client.post("/api/packages", files={"file": ("python-orders.pympkg", python_package_bytes(), "application/zip")})
        self.assertEqual(response.status_code, 200, response.text)
        package = self.client.get("/api/packages/python-orders/1.0.0").json()
        self.assertEqual(package["tasks"][0]["name"], "Orders Receiver")

    def test_cloud_package_is_inventory_only(self):
        self.assertEqual(self.upload(package_bytes(target="cloud")).status_code, 200)
        response = self.client.post("/api/deployments", json={"packageId": "orders:1.2.3", "environment": "dev", "machine": "localhost", "instances": 1, "secrets": {"DB_PASSWORD": "x"}})
        self.assertEqual(response.status_code, 400)
        self.assertIn("Kubernetes", response.json()["detail"])

    def test_package_tasks_profile_revision_configuration_health_and_starter_lifecycle(self):
        self.assertEqual(self.upload().status_code, 200)
        package = self.client.get("/api/packages/orders/1.2.3").json()
        self.assertEqual([task["name"] for task in package["tasks"]], ["Orders Receiver", "Shared Mapping"])
        self.assertTrue(next(task for task in package["tasks"] if task["id"] == "main")["starter"])
        profile = [{"key":"orders.batchSize", "value":25, "data_type":"integer"}, {"key":"DB_PASSWORD", "value":"", "data_type":"password"}]
        updated = self.client.put("/api/packages/orders/1.2.3/environments/dev", json={"values":profile})
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertGreaterEqual(updated.json()["revision"], 2)
        exported = self.client.get("/api/packages/orders/1.2.3/environments/dev")
        self.assertEqual(exported.json(), profile)
        created = self.client.post("/api/deployments", json={"packageId":"orders:1.2.3", "environment":"dev", "machine":"localhost", "secrets":{"DB_PASSWORD":"secret"}})
        self.assertEqual(created.status_code, 200, created.text)
        deployment_id = created.json()["id"]
        configured = self.client.put(f"/api/deployments/{deployment_id}/configuration", json={"instances":2, "healthCheckEnabled":False, "redeploy":False})
        self.assertEqual(configured.status_code, 200, configured.text)
        self.assertEqual(configured.json()["desiredInstances"], 2)
        self.assertEqual(self.client.get(f"/api/deployments/{deployment_id}/health").json()["status"], "DISABLED")
        stopped = self.client.post(f"/api/deployments/{deployment_id}/starters/main/stop")
        self.assertEqual(stopped.status_code, 200, stopped.text)
        self.assertEqual(stopped.json()["state"], "STOPPED")
        revisions = self.client.get(f"/api/revisions/deployment/{deployment_id}").json()
        self.assertGreaterEqual(len(revisions), 3)

    def test_control_plane_data_planes_capabilities_resources_access_and_observability(self):
        overview = self.client.get("/api/control-plane/overview")
        self.assertEqual(overview.status_code, 200, overview.text)
        self.assertEqual(overview.json()["dataPlanes"]["running"], 1)
        self.assertEqual(self.client.get("/api/capabilities").json()[0]["type"], "integration-runtime")

        registered = self.client.post("/api/data-planes", json={"name":"Production Kubernetes", "type":"kubernetes", "host":"cluster.example", "region":"us-west", "namespaces":["integration"], "tags":["production"]})
        self.assertEqual(registered.status_code, 200, registered.text)
        plane_id = registered.json()["id"]
        agent = {"X-Control-Plane-Key": registered.json()["agentKey"]}
        heartbeat = self.client.post(f"/api/data-planes/{plane_id}/heartbeat", headers=agent, json={"cpuPercent":21, "memoryPercent":38, "agentVersion":"1.0.0"})
        self.assertEqual(heartbeat.json()["status"], "ONLINE")
        history = self.client.get(f"/api/operator/telemetry-history?dataPlaneId={plane_id}")
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(history.json()[plane_id][0]["cpuPercent"], 21)
        alert = self.client.post("/api/alerts", json={"name":"High CPU", "type":"resource-threshold", "metric":"cpuPercent", "dataPlaneId":plane_id, "threshold":20})
        self.assertEqual(alert.status_code, 200, alert.text)
        measured = next(item for item in self.client.get("/api/alerts").json() if item["id"] == alert.json()["id"])
        self.assertEqual(measured["state"], "FIRING")
        self.assertEqual(measured["value"], 21)
        # Agent telemetry must not be able to replace Control-Plane-managed
        # namespace assignments with a stale local configuration.
        stale = self.client.post(f"/api/data-planes/{plane_id}/heartbeat", headers=agent, json={"namespaces":["legacy-namespace"]})
        self.assertEqual(stale.status_code, 200, stale.text)
        self.assertEqual(self.client.get(f"/api/data-planes/{plane_id}").json()["namespaces"], ["integration"])
        main.write_json(main.DEPLOYMENTS_FILE, [{"id":"remote-health", "teamId":main.TECHNOLOGY_TEAM_ID, "packageId":"orders:1.2.3", "application":"Orders", "environment":"dev", "dataPlaneId":plane_id, "machine":plane_id, "namespace":"integration", "desiredInstances":1, "instances":[], "state":"RUNNING", "healthCheckEnabled":True}])
        reported = self.client.post(f"/api/data-planes/{plane_id}/heartbeat", headers=agent, json={"deploymentHealth":{"remote-health":{"status":"HEALTHY", "message":"readiness probe passed"}}})
        self.assertEqual(reported.status_code, 200, reported.text)
        self.assertEqual(self.client.get("/api/deployments/remote-health/health").json()["status"], "HEALTHY")
        capability = self.client.post("/api/capabilities", json={"name":"Production Runtime", "type":"integration-runtime", "version":"1.0.0", "dataPlaneId":plane_id, "namespace":"integration"})
        self.assertEqual(capability.status_code, 200, capability.text)
        resource = self.client.post("/api/resources", json={"name":"Global telemetry", "type":"observability", "dataPlaneId":"*", "scope":"global", "configuration":{"metrics":"http://metrics"}})
        self.assertEqual(resource.status_code, 200, resource.text)
        principal = self.client.post("/api/access/principals", json={"name":"Integration Team", "type":"team", "permissions":[{"role":"Application Manager", "scope":"data-plane", "resourceId":plane_id}]})
        self.assertEqual(principal.status_code, 200, principal.text)
        observed = self.client.get(f"/api/observability?dataPlaneId={plane_id}").json()
        self.assertEqual(observed["dataPlanes"][0]["cpuPercent"], 21)
        self.assertEqual(self.client.get("/api/health").json()["component"], "mina-control-plane")

    def test_delivery_team_assets_are_namespace_and_api_isolated(self):
        plane = self.client.post("/api/data-planes", json={"id":"shared-host", "name":"Shared Host", "type":"agent", "host":"qa.example", "namespaces":["team-a", "team-b"]}).json()
        for namespace in ("team-a", "team-b"):
            capability = self.client.post("/api/capabilities", json={"name":f"Runtime {namespace}", "type":"integration-runtime", "dataPlaneId":plane["id"], "namespace":namespace})
            self.assertEqual(capability.status_code, 200, capability.text)
        teams = [self.client.post('/api/teams', json={'id':f'delivery-{letter}', 'name':f'Delivery {letter.upper()}',
                 'namespaceScopes':[{'dataPlaneId':plane['id'], 'namespace':f'team-{letter}'}],
                 'initialAccessKey':{'name':'First key'}}) for letter in ('a', 'b')]
        for response in teams:
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers.get('Cache-Control'), 'no-store')
        team_a, team_b = (response.json() for response in teams)
        duplicate = self.client.post("/api/teams", json={"id":"delivery-c", "name":"Delivery C", "namespaceScopes":[{"dataPlaneId":plane["id"], "namespace":"team-a"}]})
        self.assertEqual(duplicate.status_code, 409)
        token_a, token_b = (team['initialAccessKey']['token'] for team in (team_a, team_b))
        self.assertNotEqual(token_a, token_b)
        self.assertNotIn(token_a, main.TOKENS_FILE.read_text())
        team_keys = self.client.get(f"/api/teams/{team_a['id']}/tokens").json()
        self.assertEqual([item['id'] for item in team_keys], [team_a['initialAccessKey']['id']])
        self.assertNotIn('tokenHash', team_keys[0])
        self.assertNotIn('initialAccessKey', self.client.get('/api/teams').json()[-1])
        viewer = self.client.post(f"/api/teams/{team_a['id']}/tokens", json={"name":"Team A viewer", "roles":["Application Viewer"]}).json()["token"]
        headers_a, headers_b = {"x-control-plane-key":token_a}, {"x-control-plane-key":token_b}

        uploaded_a = self.client.post("/api/packages", headers=headers_a, files={"file":("orders.mpkg", package_bytes(), "application/zip")})
        uploaded_b = self.client.post("/api/packages", headers=headers_b, files={"file":("orders.mpkg", package_bytes(), "application/zip")})
        self.assertEqual(uploaded_a.json()["teamId"], team_a["id"])
        self.assertEqual(uploaded_b.json()["teamId"], team_b["id"])
        path = "/api/packages/orders/1.2.3"
        self.assertEqual(self.client.get(path).status_code, 409)
        self.assertEqual(self.client.delete(path).status_code, 409)
        self.assertEqual(self.client.get(path + "/environments/dev").status_code, 409)
        self.assertEqual(self.client.get(path, params={"teamId":team_b["id"]}).json()["teamId"], team_b["id"])
        self.assertEqual(len(self.client.get("/api/packages", headers=headers_a).json()), 1)
        self.assertEqual(len(self.client.get("/api/packages", headers=headers_b).json()), 1)
        self.assertEqual(len(self.client.get("/api/packages").json()), 2)

        wrong_namespace = self.client.post("/api/deployments", headers=headers_a, json={"packageId":"orders:1.2.3", "environment":"dev", "dataPlaneId":plane["id"], "namespace":"team-b", "secrets":{"DB_PASSWORD":"x"}})
        self.assertEqual(wrong_namespace.status_code, 403)
        preflight = {"packageId":"orders:1.2.3", "environment":"dev", "dataPlaneId":plane["id"], "namespace":"team-a", "configuredSecretNames":["DB_PASSWORD"]}
        self.assertTrue(self.client.post("/api/deployments/preflight", headers=headers_a, json=preflight).json()["ready"])
        self.assertEqual(self.client.post("/api/deployments/preflight", headers=headers_b, json=preflight).status_code, 403)
        self.assertEqual(self.client.post("/api/deployments/preflight", headers={"x-control-plane-key":viewer}, json=preflight).status_code, 403)
        deployed = self.client.post("/api/deployments", headers=headers_a, json={"packageId":"orders:1.2.3", "environment":"dev", "dataPlaneId":plane["id"], "namespace":"team-a", "secrets":{"DB_PASSWORD":"x"}})
        self.assertEqual(deployed.status_code, 200, deployed.text)
        deployment_id = deployed.json()["id"]
        lookups = f"/api/deployments/{deployment_id}/lookup-tables"
        self.assertEqual(self.client.get(lookups,headers=headers_b).status_code,404)
        self.assertEqual(self.client.put(lookups,headers={'X-Control-Plane-Key':viewer},json={
            'environment':'dev','packageId':'orders:1.2.3','revision':0,'table':'Codes','key':'A','value':1,'action':'add'}).status_code,403)
        self.assertEqual(self.client.get(f"/api/deployments/{deployment_id}", headers=headers_b).status_code, 404)
        main.sample_deployment_health()
        self.assertEqual(self.client.get(f"/api/deployments/{deployment_id}/health?history=true", headers=headers_b).status_code, 404)
        self.assertTrue(self.client.get(f"/api/deployments/{deployment_id}/health?history=true", headers=headers_a).json()['history'])
        self.assertEqual(self.client.get('/api/deployment-health', headers=headers_b).json()['deployments'], [])
        self.assertEqual(self.client.get('/api/deployment-health?teamId=delivery-a', headers=headers_b).status_code, 403)
        self.assertEqual(self.client.get('/api/deployment-health?teamId=delivery-a').json()['deployments'][0]['id'], deployment_id)
        self.assertEqual(self.client.get("/api/data-planes", headers=headers_a).status_code, 403)
        self.assertEqual(self.client.get("/api/control-plane/overview", headers=headers_a).status_code, 403)
        self.assertEqual(self.client.get("/api/observability", headers=headers_b).json()["summary"]["applications"], 0)
        self.assertEqual(self.client.get('/api/operator/metrics', headers=headers_a).json()['dataPlanes'], [])
        targets = self.client.get('/api/deployment-targets', headers=headers_a).json()
        self.assertEqual(targets['dataPlanes'][0]['namespaces'], ['team-a'])
        self.assertEqual([item['namespace'] for item in targets['capabilities']], ['team-a'])
        self.assertEqual(self.client.get('/api/deployment-targets?teamId=delivery-b', headers=headers_a).status_code, 403)
        self.assertFalse(self.client.get('/api/deployment-targets', headers={'X-Control-Plane-Key':viewer}).json()['canDeploy'])
        viewer_upload = self.client.post("/api/packages", headers={"x-control-plane-key":viewer}, files={"file":("orders.mpkg", package_bytes(), "application/zip")})
        self.assertEqual(viewer_upload.status_code, 403)

        metrics = f'/api/deployments/{deployment_id}/activity-metrics'
        self.assertEqual(self.client.get(metrics, headers=headers_b).status_code, 404)
        self.assertEqual(self.client.put(metrics, headers={'X-Control-Plane-Key':viewer}, json={'enabled':True}).status_code, 403)
        with patch.object(main, 'now', return_value='2020-01-01T00:00:00+00:00'):
            self.assertTrue(self.client.put(metrics, headers=headers_a, json={'enabled':True}).json()['enabled'])
        remote = f'/api/data-planes/{plane["id"]}/agent/deployments/{deployment_id}/activity-metrics'
        batch = {'source':'worker-log', 'instance':'worker-one', 'start':0, 'end':120, 'events':[
            {'kind':'activity', 'time':'2020-03-05T08:00:00Z', 'activityId':'map', 'taskId':'main',
             'activityName':'=private formula', 'durationMs':12.75, 'payload':'do not store'},
            {'kind':'activity', 'time':'2025-10-15T08:00:00Z', 'activityId':'map', 'taskId':'main',
             'durationMs':7, 'level':'ERROR'},
            {'kind':'activity', 'time':'2019-12-31T08:00:00Z', 'activityId':'old', 'durationMs':10}]}
        self.assertEqual(self.client.post(remote, headers=headers_a, json=batch).status_code, 403)
        # The Technology admin key is not an agent credential.
        self.assertEqual(self.client.post(remote, json=batch).status_code, 403)
        agent_headers = {'X-Control-Plane-Key': plane['agentKey']}
        for _ in range(2):
            result = self.client.post(remote, headers=agent_headers, json=batch)
            self.assertEqual(result.json(), {'offset':120}, result.text)
        self.assertEqual(self.client.get(metrics, headers=headers_a).json()['count'], 2)
        self.assertEqual(self.client.get(metrics + '?start=2020-03-05&end=2020-03-05', headers=headers_a).json()['count'], 1)
        self.assertEqual(self.client.get(metrics + '?start=2021-01-01&end=2020-01-01', headers=headers_a).status_code, 422)
        with patch.object(main, 'now', return_value='2025-12-01T00:00:00+00:00'):
            self.assertFalse(self.client.put(metrics, headers=headers_a, json={'enabled':False}).json()['enabled'])
        batch.update(start=120, end=240, events=[{**batch['events'][0], 'time':'2025-12-01T01:00:00Z'}])
        self.assertEqual(self.client.post(remote, headers=agent_headers, json=batch).json(), {'offset':240})
        report = self.client.get(metrics + '?format=csv', headers={'X-Control-Plane-Key':viewer})
        self.assertEqual(report.status_code, 200)
        rows = list(csv.DictReader(report.text.splitlines()))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['Activity name'], "'=private formula")
        self.assertNotIn('do not store', report.text)
        def deploy_more(headers, namespace):
            response = self.client.post('/api/deployments', headers=headers, json={"packageId":"orders:1.2.3",
                "environment":"dev", "dataPlaneId":plane['id'], "namespace":namespace, "secrets":{"DB_PASSWORD":"x"}})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        another = deploy_more(headers_a, "team-a")
        self.assertEqual([deployed.json()["application"], another["application"],
                          deploy_more(headers_a, "team-a")["application"], deploy_more(headers_b, "team-b")["application"]],
                         ["Orders", "Orders_2", "Orders_3", "Orders"])
        self.assertEqual(another["applicationName"], "Orders")
        lifecycle = f"/api/deployments/{another['id']}"
        self.assertEqual(self.client.post(lifecycle+"/start", headers=headers_b).status_code, 404)
        for action in ("start", "stop", "undeploy"):
            self.assertEqual(self.client.post(lifecycle+"/"+action, headers=headers_a).status_code, 200)
        self.assertEqual(self.client.delete(f"/api/teams/{team_a['id']}/tokens/{team_a['initialAccessKey']['id']}").status_code, 200)
        self.assertEqual(self.client.get(metrics, headers=headers_a).status_code, 401)

    def test_technology_api_key_is_required_when_configured(self):
        main.API_KEY = "technology-secret"
        del self.client.headers["x-admin-key"]
        self.assertEqual(self.client.get("/api/teams").status_code, 401)
        authorized = self.client.get("/api/teams", headers={"x-admin-key":"technology-secret"})
        self.assertEqual(authorized.status_code, 200, authorized.text)
        self.assertEqual(authorized.json()[0]["id"], main.TECHNOLOGY_TEAM_ID)


if __name__ == "__main__":
    unittest.main()
