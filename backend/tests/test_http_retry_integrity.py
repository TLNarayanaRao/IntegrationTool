"""Exercise HTTP connection recovery without contacting external providers."""
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import httpx

from app import http_policy as policy
from app import http_transport as transport
from app.retry_policy import ActivityCircuits
from backend.tests import test_python_mapper_parity as parity


class HttpRetryIntegrity(unittest.TestCase):
    def setUp(self):
        self.now = 100
        self.registry = ActivityCircuits(capacity=2, clock=lambda: self.now)
        self.enterContext(patch.object(policy, '_HTTP_CIRCUITS', self.registry))
        self.cfg = dict(url='https://test.invalid/orders', circuitFailureThreshold=1,
                        circuitResetSeconds=10, retryStatusCodes='503', retryCount=1, retryDelayMs=0)

    def mock_transport(self, handler):
        client = self.enterContext(httpx.Client(transport=httpx.MockTransport(handler)))
        client._mina_route_limit = 2
        client._mina_lock = threading.Lock()
        client._mina_routes = {}
        self.enterContext(patch.object(transport, 'client_for', return_value=client))
        return client

    def test_healthy_routes_and_stale_success(self):
        for i in range(20):
            entry = policy.circuit_enter(self.cfg, str(i))
            policy.circuit_result(self.cfg, entry, False)
        self.assertFalse(self.registry._records)
        slow = policy.circuit_enter(self.cfg, 'orders')
        fast = policy.circuit_enter(self.cfg, 'orders')
        policy.circuit_result(self.cfg, fast, True)
        policy.circuit_result(self.cfg, slow, False)
        with self.assertRaises(transport.HTTPFault) as error:
            policy.circuit_enter(self.cfg, 'orders')
        self.assertEqual(error.exception.fault_type, 'HTTP_CIRCUIT_OPEN')

    def test_trip_during_backoff_stops_retry(self):
        sends = []
        def handler(req):
            sends.append(req)
            return httpx.Response(503)
        def trip(_):
            entry = policy.circuit_enter(self.cfg, 'test.invalid')
            policy.circuit_result(self.cfg, entry, True)
        client = self.mock_transport(handler)
        with patch.object(transport.time, 'sleep', side_effect=trip), self.assertRaises(transport.HTTPFault) as caught:
            transport.request(self.cfg)
        self.assertEqual(caught.exception.fault_type, 'HTTP_CIRCUIT_OPEN')
        self.assertEqual(len(sends), 1)
        self.assertFalse(client._mina_routes)

    def test_probe_only_sends_once_and_restores_normal_retries(self):
        statuses = iter([503, 200, 503, 200])
        self.mock_transport(lambda _: httpx.Response(next(statuses), json={}))
        entry = policy.circuit_enter(self.cfg, 'test.invalid')
        policy.circuit_result(self.cfg, entry, True)
        self.now += 10
        with self.assertRaises(transport.HTTPFault) as error:
            transport.request(self.cfg)
        self.assertEqual(error.exception.status, 503)
        with self.assertRaises(transport.HTTPFault) as error:
            transport.request(self.cfg)
        self.assertEqual(error.exception.fault_type, 'HTTP_CIRCUIT_OPEN')
        self.now += 10
        self.assertEqual(transport.request(self.cfg)['statusCode'], 200)
        self.assertEqual(transport.request(self.cfg)['statusCode'], 200)
        self.assertFalse(self.registry._records)

    def test_token_renewal_preserves_connection_retry(self):
        seen = []
        statuses = iter([401, 503, 200])
        tokens = iter(['first', 'second'])
        def handler(request):
            if request.url.path == '/token':
                return httpx.Response(200, json={'access_token': next(tokens), 'expires_in': 300})
            seen.append(request.headers['authorization'])
            return httpx.Response(next(statuses), json={})
        self.mock_transport(handler)
        with patch.object(transport, '_TOKENS', {}):
            response = transport.request(dict(self.cfg, authentication='oauth2', renewRejectedSession=True,
                oauthClientId='unit', oauthClientSecret='synthetic', oauthTokenUrl='https://test.invalid/token'))
        self.assertEqual(response['statusCode'], 200)
        self.assertEqual(seen, ['Bearer first', 'Bearer second', 'Bearer second'])

    def test_retry_after_over_cap_preserves_status_and_body(self):
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(503, headers={'Retry-After': '30'}, json={'busy': True})
        self.mock_transport(handler)
        with patch.object(transport.time, 'sleep') as wait:
            result = transport.request(dict(self.cfg, raiseForStatus=False, maxRetryDelayMs=250))
            wait.assert_not_called()
        self.assertEqual(len(calls), 1)
        self.assertEqual((result['statusCode'], result['body']), (503, {'busy': True}))

    def test_retry_after_in_run_debug_and_engine(self):
        calls = []
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append(self.path)
                self.send_response(503)
                self.send_header('Retry-After', '30')
                self.send_header('Content-Length', '0')
                self.end_headers()

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                for kind, operation in [('http', 'request'), ('rest', 'invoke')]:
                    check = parity.PythonMapperParityTests()
                    project = check.project(input_mappings={'result.code': '${last.statusCode}'})
                    project['resources'] = [dict(id='client', type='http', name='Client', config={
                        'connectorMode': 'client', 'baseUrl': f'http://127.0.0.1:{server.server_port}'})]
                    task = project['tasks'][0]
                    task['activities'].insert(1, dict(id='Fetch', type=kind, name='Fetch', config=dict(
                        operation=operation, resourceId='client', url='/'+kind, method='GET', requestModel='tree',
                        retryCount=1, retryStatusCodes='503', maxRetryDelayMs=1, raiseForStatus=False)))
                    task['transitions'] = [dict(id='a', source='Start', target='Fetch'),
                                           dict(id='b', source='Fetch', target='End')]
                    check.assert_studio(project, {}, {'code': 503})
                    check.assert_exports(project, {}, {'code': 503}, test_zip=True)
                    self.assertEqual(calls.count('/'+kind), 4)
            finally:
                server.shutdown()
                worker.join(5)
                transport.close_clients()
