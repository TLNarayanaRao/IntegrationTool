"""Studio signs in to a Control Plane with a directory account."""
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app import main
from app.main import app

URL = 'https://control-plane.example.org'


class ControlPlaneSignInTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.answer = lambda request: httpx.Response(200, json=[])
        real = httpx.AsyncClient

        def handle(request):
            self.requests.append(request)
            return self.answer(request)

        fake = patch.object(main.httpx, 'AsyncClient', lambda **options: real(transport=httpx.MockTransport(handle)))
        fake.start()
        self.addCleanup(fake.stop)
        self.client = TestClient(app)

    def sign_in(self, **change):
        return self.client.post('/api/control-plane/sign-in', json={
            'controlPlaneUrl': URL, 'realm': 'corp', 'username': 'alice', 'password': 'example-only', **change})

    def test_directories_are_listed_without_a_credential(self):
        self.answer = lambda request: httpx.Response(200, json=[{'id': 'corp', 'name': 'Corporate'}, {'id': 'lab'}, 'x'])
        result = self.client.post('/api/control-plane/realms', json={'controlPlaneUrl': URL})
        self.assertEqual(result.json(), {'realms': [{'id': 'corp', 'name': 'Corporate'}, {'id': 'lab', 'name': 'lab'}]})
        self.assertEqual(str(self.requests[0].url), f'{URL}/api/auth/realms')
        self.assertNotIn('x-control-plane-key', self.requests[0].headers)

    def test_an_account_is_exchanged_for_a_session(self):
        self.answer = lambda request: httpx.Response(200, json={'token': 'mina-sess_x', 'expiresAt': '2027-01-01T00:00:00+00:00', 'identity': {'displayName': 'Alice A'}})
        result = self.sign_in()
        self.assertEqual(result.json(), {'token': 'mina-sess_x', 'expiresAt': '2027-01-01T00:00:00+00:00', 'name': 'Alice A'})
        self.assertEqual(result.headers['cache-control'], 'no-store')
        self.assertEqual(self.requests[0].url.path, '/api/auth/login')

    def test_refusals_keep_the_control_plane_message(self):
        self.answer = lambda request: httpx.Response(401, json={'detail': 'Invalid username or password'})
        result = self.sign_in()
        self.assertEqual((result.status_code, result.json()['detail']), (401, 'Invalid username or password'))
        self.assertNotIn('example-only', result.text)

    def test_older_unreachable_and_foreign_servers_are_explained(self):
        self.answer = lambda request: httpx.Response(404, json={})
        self.assertIn('Update it or use an access key', self.sign_in().json()['detail'])
        self.answer = lambda request: httpx.Response(200, text='<html></html>')
        self.assertIn('did not answer like', self.sign_in().json()['detail'])

        def down(request):
            raise httpx.ConnectError('refused')
        self.answer = down
        self.assertEqual(self.sign_in().status_code, 502)

    def test_the_sandbox_is_checked_without_a_credential(self):
        self.answer = lambda request: httpx.Response(200, json={'enabled': True, 'name': 'Sandbox', 'maxInstances': 2, 'other': 'x'})
        result = self.client.post('/api/control-plane/sandbox', json={'controlPlaneUrl': URL})
        self.assertEqual(result.json(), {'enabled': True, 'name': 'Sandbox', 'maxInstances': 2})
        self.assertNotIn('x-control-plane-key', self.requests[0].headers)
        for status in (401, 404):
            self.answer = lambda request: httpx.Response(status, json={'detail': 'no'})
            self.assertIn('Update it', self.client.post('/api/control-plane/sandbox', json={'controlPlaneUrl': URL}).json()['detail'])
        self.answer = lambda request: httpx.Response(200, json=[])
        self.assertEqual(self.client.post('/api/control-plane/sandbox', json={'controlPlaneUrl': URL}).status_code, 502)

    def test_the_chosen_team_is_the_active_team(self):
        request = main.ControlPlaneConnectionRequest(controlPlaneUrl=URL, credential='mina-sess_x', teamId='orders-team')
        self.assertEqual(main._control_plane_client_options(request)[1]['x-mina-team'], 'orders-team')
        request.teamId = 'bad\r\nx: y'
        self.assertNotIn('x-mina-team', main._control_plane_client_options(request)[1])


if __name__ == '__main__':
    unittest.main()
