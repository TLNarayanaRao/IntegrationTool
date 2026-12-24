"""Studio API hardening: request guard, import overwrite, revisions, ids, prod guard, SOAP faults."""
import asyncio
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app import store
from app.models import Project


def _workspace(directory):
    root = Path(directory)
    return patch.multiple(store, PROJECTS_DIR=root / 'projects', LEGACY_DB=root / 'missing.db')


def _project(name='Orders', **extra):
    return Project(id='orders', name=name, tasks=[{'id': 'main', 'name': 'Main'}], **extra).model_dump()


class InvalidRequestTests(unittest.TestCase):
    """A malformed request is explained (4xx); it never ends as an internal server error."""

    def setUp(self):
        from app.main import app
        self.client = TestClient(app, raise_server_exceptions=False, headers={'origin': 'http://testserver'})

    def test_a_rejected_body_holding_nan_still_gets_an_explanation(self):
        for body in (b'{"a":NaN}', b'{"a":Infinity}'):
            response = self.client.post('/api/studio/port-check', content=body, headers={'content-type': 'application/json'})
            self.assertEqual(response.status_code, 422, response.text)
            self.assertTrue(response.json()['detail'])

    def test_wrong_shapes_are_reported(self):
        SCHEMA = {'type': 'object', 'properties': {'id': {'type': 'string'}}}
        for path, body in (
            ('/api/mapper/schema-impact', {'previous': 'x', 'current': 'x', 'mappings': 'x'}),
            ('/api/transform-script/test', {'script': 'payload', 'input': {}, 'variables': 'x'}),
            ('/api/transform-script/test', {'config': 'x'}),
            ('/api/transform-script/generate', {'sourceSchema': {}, 'targetSchema': {}, 'threshold': 'x'}),
            ('/api/transform-script/generate', {'sourceSchema': SCHEMA, 'targetSchema': SCHEMA, 'weights': 'x'}),
        ):
            with self.subTest(path=path, body=body):
                response = self.client.post(path, json=body)
                self.assertEqual(response.status_code, 400, response.text)
                self.assertTrue(response.json()['detail'])


class StudioRequestGuardTests(unittest.TestCase):
    def setUp(self):
        from app.main import app
        self.app = app

    def request(self, method, path, host='127.0.0.1:8787', client=('127.0.0.1', 50000), headers=None):
        async def send():
            transport = httpx.ASGITransport(app=self.app, client=client)
            async with httpx.AsyncClient(transport=transport, base_url=f'http://{host}') as http:
                return await http.request(method, path, headers=headers or {})
        return asyncio.run(send())

    def test_rebinding_host_is_rejected_for_reads_and_writes(self):
        for method in ('GET', 'POST'):
            response = self.request(method, '/api/projects', host='attacker.example:8787')
            self.assertEqual(response.status_code, 403, response.text)
            self.assertEqual(response.json()['code'], 'untrusted_request')
        for host in ('127.0.0.1:8787', 'localhost:5173', '[::1]:8787', 'studio.localhost'):
            self.assertEqual(self.request('GET', '/api/projects', host=host).status_code, 200, host)

    def test_health_probe_is_reachable_by_pod_ip_but_only_for_reads(self):
        # Kubernetes httpGet probes send the pod IP as Host.
        self.assertEqual(self.request('GET', '/api/health', host='10.42.0.17:8787').status_code, 200)
        self.assertEqual(self.request('POST', '/api/health', host='10.42.0.17:8787').status_code, 403)

    def test_configured_hosts_allow_server_deployments(self):
        with patch.dict(os.environ, {'MINA_ALLOWED_HOSTS': 'mina.corp.example:443, .studio.example'}):
            self.assertEqual(self.request('GET', '/api/projects', host='mina.corp.example:443').status_code, 200)
            self.assertEqual(self.request('GET', '/api/projects', host='eu.studio.example').status_code, 200)
            self.assertEqual(self.request('GET', '/api/projects', host='mina.corp.example:8443').status_code, 403)

    def test_cross_site_writes_are_rejected_and_same_origin_writes_pass(self):
        path = '/api/schedule-preview'
        rejected = [
            {'Sec-Fetch-Site': 'cross-site'},
            {'Sec-Fetch-Site': 'same-site', 'Origin': 'http://127.0.0.1:3000'},
            {'Origin': 'https://attacker.example'},
            {'Origin': 'http://127.0.0.1:3000'},
            {'Origin': 'null'},
        ]
        for headers in rejected:
            response = self.request('POST', path, headers=headers)
            self.assertEqual(response.status_code, 403, headers)
        # Vite dev proxy keeps the browser's Host and Origin (localhost:5173).
        for host, headers in [('127.0.0.1:8787', {'Origin': 'http://127.0.0.1:8787', 'Sec-Fetch-Site': 'same-origin'}),
                              ('localhost:5173', {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-origin'}),
                              ('127.0.0.1:8787', {})]:
            response = self.request('POST', path, host=host, headers=headers)
            self.assertNotEqual(response.status_code, 403, (host, headers, response.text))

    def test_inbound_listener_routes_are_not_studio_guarded(self):
        response = self.request('POST', '/api/listeners/missing-project/orders', host='api.partner.example',
                                headers={'Origin': 'https://partner.example', 'Sec-Fetch-Site': 'cross-site'})
        self.assertNotEqual(response.status_code, 403)

    def test_desktop_token_still_applies_before_the_guard(self):
        from run_sidecar import DesktopAccess
        token = 'x' * 40
        sidecar = DesktopAccess(self.app, token)

        async def send(headers):
            transport = httpx.ASGITransport(app=sidecar)
            async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1:50123') as http:
                return await http.get('/api/health', headers=headers)
        self.assertEqual(asyncio.run(send({})).status_code, 403)
        self.assertEqual(asyncio.run(send({'X-MINA-Desktop-Token': token})).status_code, 200)


class ProjectImportOverwriteTests(unittest.TestCase):
    def test_import_requires_confirmation_and_backs_up_existing_project(self):
        from app.main import app
        with tempfile.TemporaryDirectory() as directory, _workspace(directory):
            client = TestClient(app)
            first = _project('Orders v1')
            self.assertEqual(client.post('/api/projects', json=first).status_code, 200)
            upload = json.dumps(_project('Orders v2')).encode()
            refused = client.post('/api/projects/import', files={'file': ('orders.json', io.BytesIO(upload), 'application/json')})
            self.assertEqual(refused.status_code, 409, refused.text)
            self.assertEqual(refused.json()['detail']['code'], 'project_exists')
            self.assertEqual(store.get_project('orders').name, 'Orders v1')

            replaced = client.post('/api/projects/import', data={'overwrite': 'true'},
                                   files={'file': ('orders.json', io.BytesIO(upload), 'application/json')})
            self.assertEqual(replaced.status_code, 200, replaced.text)
            self.assertEqual(store.get_project('orders').name, 'Orders v2')
            backups = list((Path(directory) / 'backups' / 'projects').iterdir())
            self.assertEqual(len(backups), 1)
            self.assertEqual(replaced.headers['X-MINA-Project-Backup'], backups[0].name)
            saved = json.loads((backups[0] / 'project.json').read_text(encoding='utf-8'))
            self.assertEqual(saved['name'], 'Orders v1')
            self.assertEqual(replaced.headers['X-MINA-Project-Revision'], store.project_revision('orders'))

    def test_case_only_id_conflict_is_reported_before_asking_to_replace(self):
        from app.main import app
        with tempfile.TemporaryDirectory() as directory, _workspace(directory):
            client = TestClient(app)
            self.assertEqual(client.post('/api/projects', json=_project()).status_code, 200)
            upload = json.dumps({**_project('Upper'), 'id': 'Orders'}).encode()
            for data in ({}, {'overwrite': 'true'}):
                response = client.post('/api/projects/import', data=data,
                                       files={'file': ('orders.json', io.BytesIO(upload), 'application/json')})
                self.assertEqual(response.status_code, 409, response.text)
                self.assertEqual(response.json()['detail']['code'], 'project_id_conflict')

    def test_import_of_new_project_needs_no_confirmation(self):
        from app.main import app
        with tempfile.TemporaryDirectory() as directory, _workspace(directory):
            upload = json.dumps(_project()).encode()
            response = TestClient(app).post('/api/projects/import', files={'file': ('orders.json', io.BytesIO(upload), 'application/json')})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn('X-MINA-Project-Backup', response.headers)


class ProjectRevisionTests(unittest.TestCase):
    def test_stale_revision_is_rejected_and_current_revision_is_returned(self):
        from app.main import app
        with tempfile.TemporaryDirectory() as directory, _workspace(directory):
            client = TestClient(app)
            created = client.post('/api/projects', json=_project())
            base = created.headers['X-MINA-Project-Revision']
            self.assertEqual(client.get('/api/projects/orders').headers['ETag'], f'"{base}"')

            first = client.put('/api/projects/orders', json=_project('Window A'), headers={'If-Match': f'"{base}"'})
            self.assertEqual(first.status_code, 200, first.text)
            newer = first.headers['X-MINA-Project-Revision']
            self.assertNotEqual(newer, base)

            stale = client.put('/api/projects/orders', json={**_project('Window B'), 'expectedRevision': base})
            self.assertEqual(stale.status_code, 409, stale.text)
            self.assertEqual(stale.json()['detail']['code'], 'project_revision_conflict')
            self.assertEqual(stale.json()['detail']['currentRevision'], newer)
            self.assertEqual(store.get_project('orders').name, 'Window A')

            # Without a revision the previous last-write-wins behaviour remains.
            legacy = client.put('/api/projects/orders', json=_project('Window B'))
            self.assertEqual(legacy.status_code, 200)
            self.assertEqual(store.get_project('orders').name, 'Window B')
            self.assertEqual(client.put('/api/projects/orders', json=_project('C'), headers={'If-Match': 'a, b'}).status_code, 400)


class IdentifierAndCorruptProjectTests(unittest.TestCase):
    def test_malformed_ids_are_client_errors_and_corrupt_projects_can_be_deleted(self):
        from app.main import app
        with tempfile.TemporaryDirectory() as directory, _workspace(directory):
            client = TestClient(app, raise_server_exceptions=False)
            for url in ('/api/projects/bad%20id', '/api/projects/CON', '/api/projects/bad%20id/json'):
                response = client.get(url)
                self.assertEqual(response.status_code, 404, (url, response.text))
            self.assertEqual(client.delete('/api/projects/bad%20id').status_code, 404)

            self.assertEqual(client.post('/api/projects', json=_project()).status_code, 200)
            descriptor = store.project_dir('orders') / 'project.json'
            descriptor.write_text('{not json', encoding='utf-8')
            self.assertEqual(client.get('/api/projects/orders').status_code, 409)
            deleted = client.delete('/api/projects/orders')
            self.assertEqual(deleted.status_code, 200, deleted.text)
            self.assertFalse(store.project_dir('orders').exists())


class ProductionGuardTests(unittest.TestCase):
    def test_production_names_are_matched_as_tokens(self):
        from app.main import production_profile
        for name in ('prod', 'PRD', 'Production', 'prod-eu', 'Production EU', 'eu_prod', 'prod2', 'us.prd'):
            self.assertTrue(production_profile(name), name)
        for name in ('local', 'dev', 'qa', 'pre', 'pre-prod', 'nonprod', 'non-prod', 'product', 'preprod', 'reproduce'):
            self.assertFalse(production_profile(name), name)


class SoapPreviewFaultTests(unittest.TestCase):
    def test_failure_returns_generic_fault_without_logs(self):
        from types import SimpleNamespace
        from starlette.requests import Request
        from app.main import _soap_preview_fault
        result = SimpleNamespace(run_id='run-123', logs=[{'message': 'password=secret-value'}])
        for content_type, marker in (('text/xml', b'faultstring'), ('application/soap+xml; charset=utf-8', b'env:Reason')):
            request = Request({'type': 'http', 'method': 'POST', 'path': '/', 'headers': [(b'content-type', content_type.encode())]})
            response = _soap_preview_fault(request, result)
            self.assertEqual(response.status_code, 500)
            self.assertIn(marker, response.body)
            self.assertIn(b'run-123', response.body)
            self.assertNotIn(b'secret-value', response.body)
            self.assertEqual(response.headers['X-MINA-Run-Id'], 'run-123')


class DeploymentEnvironmentOverrideTests(unittest.TestCase):
    def test_reserved_os_names_do_not_override_properties(self):
        from run_deployment import apply_deployment_values, environment_overrides
        project = Project(id='env', name='Env', properties={'qa': [
            dict(key='PATH', data_type='string', value='packaged-path'),
            dict(key='USERNAME', data_type='string', value='packaged-user'),
            dict(key='host', data_type='string', value='packaged-host'),
            dict(key='DB_URL', data_type='string', value='packaged-url'),
            dict(key='runtime.logDirectory', data_type='string', value='packaged-logs')]})
        environ = {'PATH': '/usr/bin', 'USERNAME': 'svc-account', 'MINA_PROP_host': 'override-host',
                   'host': 'ignored-because-prefixed-wins', 'DB_URL': 'jdbc:prod',
                   'ORDERS_SERVICE_HOST': '10.0.0.1', 'runtime.logDirectory': '/var/log/mina',
                   'MINA_SECRET_FILE': '', 'MINA_SECRET_VALUES': ''}
        with patch.dict(os.environ, environ, clear=True):
            apply_deployment_values(project, 'qa')
        values = {item.key: item.value for item in project.properties['qa']}
        self.assertEqual(values['PATH'], 'packaged-path')
        self.assertEqual(values['USERNAME'], 'packaged-user')
        self.assertEqual(values['host'], 'override-host')
        self.assertEqual(values['DB_URL'], 'jdbc:prod')  # documented plain-name override still works
        self.assertEqual(values['runtime.logDirectory'], '/var/log/mina')
        self.assertNotIn('ORDERS_SERVICE_HOST', environment_overrides({'ORDERS_SERVICE_HOST': '10.0.0.1'}))
        self.assertEqual(environment_overrides({'PATH': '/bin', 'MINA_ENV_PROPERTY_OVERRIDES': '1'})['PATH'], '/bin')
        strict = environment_overrides({'DB_URL': 'x', 'a.b': 'y', 'MINA_ENV_PROPERTY_OVERRIDES': '0'})
        self.assertEqual(strict, {'a.b': 'y'})


class ApiDocsClientAddressTests(unittest.TestCase):
    def test_allowlist_uses_trusted_proxy_client_and_rate_limit(self):
        from app.api_docs import HostedAPIDocs, DOCS_PATH
        from app import http_policy
        docs = HostedAPIDocs.__new__(HostedAPIDocs)
        docs.enabled = True
        docs.pending = 0
        docs._policy = None
        docs.connection = {'allowedIps': '203.0.113.0/24', 'trustedProxyCidrs': '10.0.0.0/8',
                           'rateLimitRequests': 2, 'rateLimitWindowSeconds': 60, '_httpScope': 'docs-test'}

        def call(forwarded=None, peer='10.1.2.3'):
            sent = []

            async def send(message):
                sent.append(message)
            headers = [(b'host', b'api.example')] + ([(b'x-forwarded-for', forwarded.encode())] if forwarded else [])
            scope = {'type': 'http', 'method': 'GET', 'path': DOCS_PATH, 'headers': headers, 'client': (peer, 1)}
            with patch('app.api_docs_ui.swagger_html', return_value=(b'<html></html>', 'n')):
                asyncio.run(docs.handle(scope, send))
            return sent[0]['status']
        http_policy._RATES.clear()
        self.assertEqual(call(None), 403)                    # proxy itself is not allowlisted
        self.assertEqual(call('198.51.100.7'), 403)          # forwarded client outside allowlist
        self.assertEqual(call('203.0.113.9'), 200)
        self.assertEqual(call('203.0.113.9, 10.0.0.5'), 200)
        self.assertEqual(call('203.0.113.9'), 429)           # third allowed request in the window
        self.assertEqual(call('203.0.113.9', peer='192.0.2.1'), 403)  # untrusted peer cannot spoof
        http_policy._RATES.clear()


if __name__ == '__main__':
    unittest.main()
