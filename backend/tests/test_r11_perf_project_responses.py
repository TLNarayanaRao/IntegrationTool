"""Round 11 performance guard: project responses skip FastAPI's recursive encoder.

On a 50-task, 2,300-activity project (≈1 MB of JSON) jsonable_encoder took
most of the request: GET /api/projects/{id} 246 ms -> 70 ms,
PUT 226 ms -> 110 ms, GET /api/projects 322 ms -> 101 ms. These tests count
encoder calls instead of timing, and check that bytes and headers are unchanged."""
import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import Response, routing
from fastapi.encoders import jsonable_encoder

from app import main, store
from app.models import Activity, Project


def default_bytes(payload) -> bytes:
    """What FastAPI sends when a handler returns ``payload``."""
    return json.dumps(jsonable_encoder(payload), ensure_ascii=False, allow_nan=False,
                      indent=None, separators=(',', ':')).encode('utf-8')


class ProjectResponseTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name, value in (('PROJECTS_DIR', Path(folder.name) / 'projects'), ('LEGACY_DB', Path(folder.name) / 'missing.db')):
            patcher = patch.object(store, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        project = Project(id='perf', name='Perf ü')
        project.tasks[0].activities.extend(
            Activity(id=f'log{index}', name=f'Log-{index}', type='log', config={'message': f'Größe {index}', 'n': index / 3})
            for index in range(40))
        store.save_project(project)

    def request(self, method, url, **kwargs):
        async def send():
            transport = httpx.ASGITransport(app=main.app)
            async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1') as client:
                return await client.request(method, url, **kwargs)
        with patch.object(routing, 'serialize_response', wraps=routing.serialize_response) as encoder:
            response = asyncio.run(send())
        return response, encoder.call_count

    def test_project_read_save_and_list_skip_the_generic_encoder_with_identical_bytes(self):
        expected = main.libraries.studio_project(store.get_project('perf', reveal_passwords=False))
        response, encoded = self.request('GET', '/api/projects/perf')
        self.assertEqual((response.status_code, encoded), (200, 0))
        self.assertEqual(response.content, default_bytes(expected))
        revision = response.headers['x-mina-project-revision']
        self.assertEqual(response.headers['etag'], f'"{revision}"')

        saved, encoded = self.request('PUT', '/api/projects/perf', json=response.json(), headers={'If-Match': f'"{revision}"'})
        self.assertEqual((saved.status_code, encoded), (200, 0), saved.text)
        self.assertEqual(saved.content, default_bytes(main.libraries.studio_project(store.get_project('perf', reveal_passwords=False))))
        self.assertIn('x-mina-project-revision', saved.headers)

        listed, encoded = self.request('GET', '/api/projects')
        self.assertEqual((listed.status_code, encoded), (200, 0))
        self.assertEqual([item['id'] for item in listed.json()], ['perf'])

    def test_payloads_json_cannot_encode_keep_the_framework_path(self):
        stamp = {'at': datetime(2026, 1, 1, tzinfo=timezone.utc)}
        self.assertEqual(main._plain_json_response(stamp).body, default_bytes(stamp))  # same text as the framework
        unknown = {'value': {1, 2}}
        self.assertIs(main._plain_json_response(unknown), unknown)
        nan = {'value': float('nan')}
        self.assertIs(main._plain_json_response(nan), nan)
        legacy = {'_sa_instance_state': 1}
        self.assertIs(main._plain_json_response(legacy), legacy)

    def test_headers_and_status_from_the_injected_response_are_kept(self):
        injected = Response()
        del injected.headers['content-length']
        injected.status_code = None
        injected.headers['X-MINA-Unavailable-Projects'] = '2'
        result = main._plain_json_response([{'id': 'a'}], injected)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers['x-mina-unavailable-projects'], '2')
        self.assertEqual(result.body, default_bytes([{'id': 'a'}]))
        injected.status_code = 201
        self.assertEqual(main._plain_json_response({}, injected).status_code, 201)


if __name__ == '__main__':
    unittest.main()
