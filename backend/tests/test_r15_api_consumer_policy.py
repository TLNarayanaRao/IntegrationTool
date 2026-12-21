"""API management on the data plane: consumer keys, plans and lifecycle in the HTTP listener.

Every listener test runs a real listener on 127.0.0.1: in this process (the
shared ASGI listener), as the managed worker (run_deployment.py) and as an
exported engine (run.py). Without a policy file the listener must behave
exactly as before.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from unittest.mock import patch

from app import api_consumer_policy as policy_module
from app.http_server import serve

BACKEND = Path(__file__).resolve().parents[1]
KEY = 'mina-api_' + 'A' * 43
OTHER_KEY = 'mina-api_' + 'B' * 43


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def policy(apis=(), keys=(), deployment=None):
    return {'format': 'mina-api-policy', 'version': 1, 'deploymentId': deployment, 'apis': list(apis), 'keys': list(keys)}


def call(port, path, method='GET', headers=None, body=None):
    request = urllib.request.Request(f'http://127.0.0.1:{port}{path}', data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as error:
        return error.code, {k.lower(): v for k, v in error.headers.items()}, error.read()


class Listener:
    """The shared listener (http_server.serve) on a free loopback port, in a thread."""

    def __init__(self, activities):
        self.port = free_port()
        connection = {'host': '127.0.0.1', 'port': self.port}
        self.routes = [((name, None), connection, activity) for name, activity in activities]
        self.seen = []
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    async def handler(self, metadata, payload):
        self.seen.append(payload)
        return {'statusCode': 200, 'body': {'route': metadata[0], 'headers': sorted(payload['headers']),
                                             'pairs': sorted(pair['name'] for pair in payload['headerPairs'])}}

    def _run(self):
        asyncio.set_event_loop(self.loop)
        started = asyncio.Event()

        async def main():
            self.task = asyncio.current_task()
            waiter = asyncio.create_task(started.wait())
            server = asyncio.create_task(serve(self.routes, self.handler, started))
            await waiter
            self.ready.set()
            await server
        try:
            self.loop.run_until_complete(main())
        except (asyncio.CancelledError, Exception):
            pass

    def __enter__(self):
        self.thread.start()
        if not self.ready.wait(30):
            raise RuntimeError('listener did not start')
        return self

    def __exit__(self, *_):
        self.loop.call_soon_threadsafe(self.task.cancel)
        self.thread.join(30)
        self.loop.close()


ROUTES = [('orders', {'path': '/orders/{id}', 'methods': 'GET,POST'}), ('status', {'path': '/status', 'methods': 'GET'})]


class PolicyFixture(unittest.TestCase):
    def setUp(self):
        policy_module.reset()
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'api-policy.json'
        self.usage = Path(self.folder.name) / 'api-usage'
        variables = patch.dict(os.environ, {'MINA_API_POLICY_FILE': str(self.path), 'MINA_API_USAGE_DIR': str(self.usage)})
        variables.start()
        self.addCleanup(variables.stop)
        self.addCleanup(policy_module.reset)
        checks = patch.object(policy_module, 'CHECK_SECONDS', 0)
        checks.start()
        self.addCleanup(checks.stop)

    def write(self, document):
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(document) if isinstance(document, dict) else document, encoding='utf-8')
        temporary.replace(self.path)


class BackwardCompatibility(unittest.TestCase):
    def setUp(self):
        policy_module.reset()
        self.addCleanup(policy_module.reset)

    def exchange(self, environment):
        with patch.dict(os.environ, environment, clear=False):
            for name in ('MINA_API_POLICY_FILE', 'MINA_API_USAGE_DIR'):
                if name not in environment:
                    os.environ.pop(name, None)
            with Listener(ROUTES) as listener:
                outcomes = [call(listener.port, '/orders/7', headers={'X-API-Key': KEY, 'X-Trace': '1'}),
                            call(listener.port, '/status', method='POST'), call(listener.port, '/missing'),
                            call(listener.port, '/orders/7', method='OPTIONS', headers={'Origin': 'http://x', 'Access-Control-Request-Method': 'GET'})]
        return [(status, {key.lower(): value for key, value in headers.items() if key.lower() != 'date'}, body) for status, headers, body in outcomes]

    def test_no_policy_variable_and_missing_policy_file_behave_exactly_as_before(self):
        with tempfile.TemporaryDirectory() as folder:
            baseline = self.exchange({})
            configured = self.exchange({'MINA_API_POLICY_FILE': str(Path(folder) / 'absent.json'),
                                        'MINA_API_USAGE_DIR': str(Path(folder) / 'usage')})
            self.assertEqual(baseline, configured)
            self.assertFalse((Path(folder) / 'usage').exists(), 'no usage is recorded without a policy')
        # The task still receives an X-API-Key header when no policy is active (legacy contract).
        self.assertEqual(baseline[0][0], 200)
        self.assertIn('x-api-key', json.loads(baseline[0][2])['headers'])

    def test_admit_is_a_no_op_without_a_policy(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('MINA_API_POLICY_FILE', None)
            headers = {'x-api-key': KEY}
            self.assertIsNone(policy_module.admit({'path': '/orders/{id}'}, 'GET', headers, [('x-api-key', KEY)]))
            self.assertEqual(headers, {'x-api-key': KEY})


class ListenerEnforcement(PolicyFixture):
    def keyed(self, **extra):
        return policy(apis=[{'id': 'api-orders', 'route': 'GET /orders/{id}', 'access': 'key'},
                            {'id': 'api-status', 'route': 'GET /status', 'access': 'open'}],
                      keys=[{'id': 'k1', 'consumerId': 'c1', 'hash': digest(KEY), 'routes': '*', **extra}])

    def test_key_required_route_refuses_missing_and_wrong_keys_and_hides_the_key_from_the_task(self):
        self.write(self.keyed())
        with Listener(ROUTES) as listener:
            status, headers, _ = call(listener.port, '/orders/1')
            self.assertEqual(status, 401)
            self.assertEqual(call(listener.port, '/orders/1', headers={'X-API-Key': OTHER_KEY})[0], 401)
            status, headers, body = call(listener.port, '/orders/1', headers={'X-API-Key': KEY, 'X-Trace': 'yes'})
            self.assertEqual(status, 200, body)
            answer = json.loads(body)
            self.assertNotIn('x-api-key', answer['headers'])
            self.assertNotIn('x-api-key', answer['pairs'])
            self.assertIn('x-trace', answer['headers'])
            # HEAD shares the GET route; an open route accepts anonymous calls even with an unknown key.
            self.assertEqual(call(listener.port, '/orders/1', method='HEAD')[0], 401)
            self.assertEqual(call(listener.port, '/status', headers={'X-API-Key': OTHER_KEY})[0], 200)
            # A second X-API-Key header is ambiguous (urllib sends one header per name: use a raw request).
            with socket.create_connection(('127.0.0.1', listener.port), timeout=10) as raw:
                raw.sendall(b'GET /orders/1 HTTP/1.1\r\nHost: x\r\nX-API-Key: ' + KEY.encode() + b'\r\nX-API-Key: ' + KEY.encode() + b'\r\nConnection: close\r\n\r\n')
                reply = raw.recv(4096)
            self.assertTrue(reply.startswith(b'HTTP/1.1 400'), reply[:80])
            # CORS preflight never needs a key.
            self.assertEqual(call(listener.port, '/orders/1', method='OPTIONS',
                                  headers={'Origin': 'http://x', 'Access-Control-Request-Method': 'GET'})[0], 204)

    def test_key_scope_expiry_and_post_route(self):
        expired = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        self.write(policy(apis=[{'id': 'a', 'route': 'GET /orders/{id}', 'access': 'key'},
                                {'id': 'b', 'route': 'POST /orders/{id}', 'access': 'key'}],
                          keys=[{'id': 'k1', 'consumerId': 'c1', 'hash': digest(KEY), 'routes': ['GET /orders/{id}']},
                                {'id': 'k2', 'consumerId': 'c2', 'hash': digest(OTHER_KEY), 'routes': '*', 'expiresAt': expired}]))
        with Listener(ROUTES) as listener:
            self.assertEqual(call(listener.port, '/orders/1', headers={'X-API-Key': KEY})[0], 200)
            status, _, body = call(listener.port, '/orders/1', method='POST', headers={'X-API-Key': KEY, 'Content-Type': 'application/json'}, body=b'{}')
            self.assertEqual(status, 403, body)
            status, _, body = call(listener.port, '/orders/1', headers={'X-API-Key': OTHER_KEY})
            self.assertEqual(status, 401)
            self.assertIn(b'expired', body)

    def test_plan_rate_limit_and_daily_quota(self):
        self.write(self.keyed(ratePerMinute=2))
        with Listener(ROUTES) as listener:
            first = call(listener.port, '/orders/1', headers={'X-API-Key': KEY})
            self.assertEqual(first[0], 200)
            self.assertEqual(first[1].get('ratelimit-limit'), '2')
            self.assertEqual(first[1].get('ratelimit-remaining'), '1')
            self.assertEqual(call(listener.port, '/orders/1', headers={'X-API-Key': KEY})[0], 200)
            status, headers, _ = call(listener.port, '/orders/1', headers={'X-API-Key': KEY})
            if status == 200:  # the minute rolled over between calls; try once more
                status, headers, _ = call(listener.port, '/orders/1', headers={'X-API-Key': KEY})
            self.assertEqual(status, 429)
            self.assertTrue(1 <= int(headers['retry-after']) <= 60)
            # Anonymous calls to the open route are not throttled by the key's plan.
            self.assertEqual(call(listener.port, '/status')[0], 200)
        policy_module.reset()
        self.write(self.keyed(dailyQuota=1))
        with Listener(ROUTES) as listener:
            self.assertEqual(call(listener.port, '/orders/1', headers={'X-API-Key': KEY})[0], 200)
            status, headers, body = call(listener.port, '/orders/1', headers={'X-API-Key': KEY})
            self.assertEqual(status, 429)
            self.assertIn(b'Daily', body)
            self.assertGreater(int(headers['retry-after']), 0)

    def test_deprecated_and_retired_routes(self):
        sunset = datetime.now(timezone.utc) + timedelta(days=30)
        self.write(policy(apis=[{'id': 'a', 'route': 'GET /orders/{id}', 'state': 'deprecated', 'deprecatedAt': '2026-01-01T00:00:00+00:00',
                                 'sunsetAt': sunset.isoformat(), 'link': 'https://docs.example.test/orders-v1',
                                 'successor': 'https://api.example.test/v2/orders'},
                                {'id': 'b', 'route': 'GET /status', 'state': 'retired'}]))
        with Listener(ROUTES) as listener:
            status, headers, _ = call(listener.port, '/orders/1')
            self.assertEqual(status, 200)
            self.assertEqual(headers['deprecation'], '@%d' % int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()))
            self.assertEqual(int(parsedate_to_datetime(headers['sunset']).timestamp()), int(sunset.timestamp()))
            self.assertIn('rel="deprecation"', headers['link'])
            self.assertIn('<https://api.example.test/v2/orders>; rel="successor-version"', headers['link'])
            status, headers, _ = call(listener.port, '/status')
            self.assertEqual(status, 410)
            self.assertIn('deprecation', headers)
        policy_module.reset()
        past = datetime.now(timezone.utc) - timedelta(seconds=5)
        self.write(policy(apis=[{'id': 'a', 'route': 'GET /orders/{id}', 'state': 'deprecated', 'sunsetAt': past.isoformat(), 'retireAtSunset': True}]))
        with Listener(ROUTES) as listener:
            self.assertEqual(call(listener.port, '/orders/1')[0], 410)

    def test_policy_changes_apply_live_and_invalid_files_fail_closed(self):
        self.write('{not json')
        with Listener(ROUTES) as listener:
            self.assertEqual(call(listener.port, '/status')[0], 503)  # never enforced: refuse rather than open
            self.write(policy(apis=[{'id': 'b', 'route': 'GET /status'}]))
            self.assertEqual(call(listener.port, '/status')[0], 200)
            self.write(policy(apis=[{'id': 'b', 'route': 'GET /status', 'access': 'key'}]))
            self.assertEqual(call(listener.port, '/status')[0], 401)
            self.write('{"format":"something else"}')
            self.assertEqual(call(listener.port, '/status')[0], 401)  # last valid policy stays in force
            self.path.unlink()
            self.assertEqual(call(listener.port, '/status')[0], 200)  # policy removed by the Control Plane

    def test_policy_for_another_deployment_is_refused(self):
        self.write(policy(apis=[{'id': 'b', 'route': 'GET /status'}], deployment='other'))
        with patch.dict(os.environ, {'MINA_DEPLOYMENT_ID': 'mine'}), Listener(ROUTES) as listener:
            self.assertEqual(call(listener.port, '/status')[0], 503)

    def test_usage_is_recorded_without_key_values(self):
        self.write(self.keyed(ratePerMinute=100))
        with patch.dict(os.environ, {'MINA_DEPLOYMENT_ID': 'dep-1', 'MINA_INSTANCE_ID': 'dep-1-1'}), Listener(ROUTES) as listener:
            for _ in range(3):
                call(listener.port, '/orders/1', headers={'X-API-Key': KEY})
            call(listener.port, '/orders/1')
            call(listener.port, '/status')
            written = policy_module.flush_usage()
        self.assertIsNotNone(written)
        text = Path(written).read_text(encoding='utf-8')
        self.assertNotIn(KEY, text)
        self.assertNotIn(digest(KEY), text)
        document = json.loads(text)
        self.assertEqual(document['deploymentId'], 'dep-1')
        rows = {(row['route'], row['consumerId']): row for row in document['rows']}
        keyed = rows[('GET /orders/{id}', 'c1')]
        self.assertEqual((keyed['calls'], keyed['ok'], keyed['timedCalls'], keyed['keyId'], keyed['apiId']), (3, 3, 3, 'k1', 'api-orders'))
        refused = rows[('GET /orders/{id}', '')]
        self.assertEqual((refused['calls'], refused['denied']), (1, 1))
        self.assertEqual(rows[('GET /status', '')]['ok'], 1)
        self.assertIsNone(policy_module.flush_usage(), 'nothing pending after a flush')

    def test_policy_document_validation(self):
        for document in ({'format': 'mina-api-policy', 'version': 2}, {'format': 'x', 'version': 1},
                         policy(apis=[{'route': 'GET /a', 'state': 'gone'}]),
                         policy(apis=[{'route': 'GET /a', 'state': 'deprecated', 'link': 'https://x/"><script>'}]),
                         policy(keys=[{'hash': 'short'}]), policy(keys=[{'hash': 'a' * 64, 'ratePerMinute': -1}])):
            with self.subTest(document=document), self.assertRaises(ValueError):
                policy_module.parse_policy(document)
        self.assertEqual(policy_module.route_key('head', '/orders/'), 'GET /orders')


def http_project(port):
    return {'id': 'apim', 'name': 'API management', 'resources': [{'id': 'http', 'type': 'http', 'name': 'Inbound',
                                                                     'config': {'host': '127.0.0.1', 'port': port}}],
            'tasks': [{'id': 'main', 'name': 'Orders', 'kind': 'starter', 'groups': [],
                       'activities': [
                           {'id': 'listen', 'type': 'http_listener', 'name': 'Receive',
                            'config': {'resourceId': 'http', 'path': '/orders/{id}', 'methods': 'GET'}},
                           {'id': 'respond', 'type': 'http_response', 'name': 'Respond',
                            'config': {'statusCode': 200, 'inputMappings': {'body': {'ok': 'true'}}}}],
                       'transitions': [{'id': 't1', 'source': 'listen', 'target': 'respond'}]}]}


def worker_environment(folder, **extra):
    environment = {key: value for key, value in os.environ.items() if not key.startswith(('PYTHON', 'MINA_'))}
    home = Path(folder) / 'home'
    home.mkdir(parents=True, exist_ok=True)
    environment.update(HOME=str(home), USERPROFILE=str(home), MINA_DATA_DIR=str(Path(folder) / 'data'),
                       OPENAI_API_KEY='', **extra)
    return environment


class RunningWorkers(unittest.TestCase):
    """The managed worker and the exported engine enforce the same policy file."""

    def exercise(self, command, folder, port, cwd, **extra):
        policy_file = Path(folder) / 'api-policy.json'
        usage = Path(folder) / 'api-usage'
        policy_file.write_text(json.dumps(policy(apis=[{'id': 'a1', 'route': 'GET /orders/{id}', 'access': 'key'}],
                                                 keys=[{'id': 'k1', 'consumerId': 'c1', 'hash': digest(KEY), 'routes': '*'}],
                                                 deployment='dep-7')), encoding='utf-8')
        environment = worker_environment(folder, MINA_API_POLICY_FILE=str(policy_file), MINA_API_USAGE_DIR=str(usage),
                                         MINA_DEPLOYMENT_ID='dep-7', MINA_INSTANCE_ID='dep-7-1', MINA_API_USAGE_FLUSH_SECONDS='1', **extra)
        process = subprocess.Popen(command, cwd=cwd, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 120
            while True:
                if process.poll() is not None or time.monotonic() > deadline:
                    self.fail('The worker did not listen: ' + (process.stderr.read() if process.poll() is not None else 'timeout')[-3000:])
                try:
                    socket.create_connection(('127.0.0.1', port), timeout=.5).close()
                    break
                except OSError:
                    time.sleep(.1)
            self.assertEqual(call(port, '/orders/1')[0], 401)
            status, _, body = call(port, '/orders/1', headers={'X-API-Key': KEY})
            self.assertEqual(status, 200, body)
            deadline = time.monotonic() + 30
            while not list(usage.glob('usage-*.json')) and time.monotonic() < deadline:
                time.sleep(.2)
            files = list(usage.glob('usage-*.json'))
            self.assertTrue(files, 'the worker reports usage')
            rows = [row for path in files for row in json.loads(path.read_text(encoding='utf-8'))['rows']]
            self.assertEqual(sum(row['calls'] for row in rows), 2)
            self.assertEqual(sum(row['denied'] for row in rows), 1)
            self.assertFalse(any(KEY in path.read_text(encoding='utf-8') for path in files))
        finally:
            process.kill()
            process.wait(30)
            if process.stderr:
                process.stderr.close()

    def test_exported_engine_enforces_the_policy(self):
        from app.raw_python import engine_python_files
        port = free_port()
        files = engine_python_files(http_project(port), {'local': []})
        self.assertIn('application/engine/api_consumer_policy.py', files)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            root = Path(folder) / 'engine'
            for name, body in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            self.exercise([sys.executable, str(root / 'run.py'), '--environment', 'local'], folder, port, root)

    def test_managed_worker_enforces_the_policy(self):
        from app.models import Project
        port = free_port()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            application = Path(folder) / 'package' / 'application'
            application.mkdir(parents=True)
            project = Project.model_validate({**http_project(port), 'active_environment': 'local', 'properties': {'local': []}})
            (application / 'project.json').write_text(json.dumps(project.model_dump(mode='json')), encoding='utf-8')
            self.exercise([sys.executable, str(BACKEND / 'run_deployment.py'), '--application', str(application), '--environment', 'local'],
                          folder, port, folder, PYTHONPATH=str(BACKEND))


if __name__ == '__main__':
    unittest.main()
