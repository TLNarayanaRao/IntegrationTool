import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
import zipfile

from cryptography.fernet import Fernet
import httpx

from app import store
from app.main import app
from app.password_properties import PASSWORD_KEY_ENV, PASSWORD_KEY_FILE, PASSWORD_PREFIX, PasswordCipher, PasswordProtectionError
from app.runtime import WorkflowRuntime


class PasswordPropertyTests(unittest.IsolatedAsyncioTestCase):
    password = 'sand-box / unicode 🔐 with spaces '

    async def asyncSetUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.directory = Path(folder)
        self.enterContext(patch.multiple(store, DATA_DIR=self.directory, PROJECTS_DIR=self.directory / 'projects', LEGACY_DB=self.directory / 'mina.db'))
        self.enterContext(patch.dict(os.environ))
        os.environ.pop(PASSWORD_KEY_ENV, None)
        transport = httpx.ASGITransport(app=app, client=('127.0.0.1', 52000))
        self.client = await self.enterAsyncContext(httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1:8787'))

    def values(self, properties):
        return {record['key']: record['value'] for record in properties}

    async def save(self, value):
        return await self.client.put('/api/projects/password-test', json={
            'id': 'password-test', 'name': 'Password Test', 'active_task_id': 'worker',
            'tasks': [{'id': 'worker', 'name': 'Worker', 'kind': 'subtask', 'activities': [
                {'id': 'begin', 'name': 'Start', 'type': 'start', 'config': {}},
                {'id': 'done', 'name': 'End', 'type': 'end', 'config': {
                    'inputMappings': {'result': '${properties.connector.password}'},
                }},
            ], 'transitions': [{'id': 'next', 'source': 'begin', 'target': 'done'}]}],
            'properties': {'local': [
                {'key': 'connector.password', 'value': value, 'data_type': 'password'},
                {'key': 'case.note', 'value': 'unrelated value', 'data_type': 'string'},
            ]},
        })

    async def test_save_reopen_export_and_decrypt_use_the_same_encrypted_value(self):
        response = await self.save(self.password)
        self.assertEqual(response.status_code, 200, response.text)
        saved_value = self.values(response.json()['properties']['local'])['connector.password']
        self.assertTrue(saved_value.startswith(PASSWORD_PREFIX))
        descriptor = self.directory / 'projects' / 'password-test' / 'project.json'
        on_disk = descriptor.read_text(encoding='utf-8')
        self.assertNotIn(self.password, on_disk)
        self.assertEqual(self.values(json.loads(on_disk)['properties']['local'])['connector.password'], saved_value)
        self.assertEqual(self.values((await self.client.get('/api/projects/password-test')).json()['properties']['local'])['connector.password'], saved_value)
        saved_json = (await self.client.get('/api/projects/password-test/json')).json()
        self.assertEqual(self.values(saved_json['properties']['local'])['connector.password'], saved_value)
        archive = await self.client.get('/api/projects/password-test/export')
        with zipfile.ZipFile(io.BytesIO(archive.content)) as package:
            self.assertEqual(self.values(json.loads(package.read('environments/local.json')))['connector.password'], saved_value)
        # Re-importing over the saved project requires explicit confirmation.
        imported = await self.client.post('/api/projects/import', data={'overwrite': 'true'},
                                          files={'file': ('password-test.mpackage', archive.content, 'application/zip')})
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(self.values(imported.json()['properties']['local'])['connector.password'], saved_value)
        result = await self.client.post('/api/studio/passwords', json={'mode': 'decrypt', 'value': saved_value})
        self.assertEqual(result.json(), {'value': self.password})
        self.assertEqual(result.headers['cache-control'], 'no-store')
        props = {entry.key: entry.value for entry in store.get_project('password-test').properties['local']}
        self.assertEqual(WorkflowRuntime().resolve('${properties.connector.password}', {'properties': props}), self.password)
        self.assertEqual(props['case.note'], 'unrelated value')
        repeat = await self.save(self.password)
        self.assertEqual(self.values(repeat.json()['properties']['local'])['connector.password'], saved_value)
        self.assertEqual((await self.save(saved_value)).status_code, 200)

    async def test_run_and_debug_resolve_encrypted_password_properties(self):
        self.assertEqual((await self.save(self.password)).status_code, 200)
        with patch('app.main._write_runtime_logs'), patch('app.main._record_execution'), patch('app.main.runtime_states', {}):
            run = await self.client.post('/api/projects/password-test/run', json={'task_id': 'worker', 'test_subtask': True})
            self.assertEqual(run.status_code, 200, run.text)
            self.assertEqual(run.json()['output'], {'result': self.password})
            debug = await self.client.post('/api/projects/password-test/debug', json={'task_id': 'worker', 'pause_at_entry': True})
            self.assertEqual(debug.status_code, 200, debug.text)
            session_id = debug.json()['sessionId']
            try:
                result = await self.client.post(f'/api/debug/{session_id}/action', json={'action': 'continue'})
                self.assertEqual(result.status_code, 200, result.text)
                # Debug publishes the same {"result": value} shape as Run.
                self.assertEqual(result.json()['output'], {'result': self.password})
            finally:
                await self.client.post(f'/api/debug/{session_id}/action', json={'action': 'stop'})

    async def test_tool_tokens_are_compatible_and_require_the_original_key(self):
        result = await self.client.post('/api/studio/passwords', json={'mode': 'encrypt', 'value': self.password})
        self.assertEqual(result.status_code, 200, result.text)
        token = result.json()['value']
        self.assertTrue((self.directory / PASSWORD_KEY_FILE).is_file())
        response = await self.save(token)
        self.assertEqual(self.values(response.json()['properties']['local'])['connector.password'], token)
        tampered = token[:-6] + ('A' if token[-6] != 'A' else 'B') + token[-5:]
        self.assertEqual((await self.client.post('/api/studio/passwords', json={'mode': 'decrypt', 'value': tampered})).status_code, 409)
        os.environ[PASSWORD_KEY_ENV] = Fernet.generate_key().decode('ascii')
        with self.assertRaises(PasswordProtectionError):
            PasswordCipher(self.directory).decrypt(token)
        opened = await self.client.get('/api/projects/password-test')
        self.assertEqual(self.values(opened.json()['properties']['local'])['connector.password'], token)
        with self.assertRaises(PasswordProtectionError):
            store.get_project('password-test')
        repaired = await self.save(self.password)
        self.assertEqual(repaired.status_code, 200)
        self.assertEqual(PasswordCipher(self.directory).decrypt(self.values(repaired.json()['properties']['local'])['connector.password']), self.password)

    async def test_tool_rejects_cross_origin_and_remote_requests(self):
        payload = {'mode': 'encrypt', 'value': self.password}
        self.assertEqual((await self.client.post('/api/studio/passwords', json=payload, headers={'Sec-Fetch-Site': 'cross-site'})).status_code, 403)
        transport = httpx.ASGITransport(app=app, client=('192.0.2.10', 50000))
        async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1:8787') as remote:
            self.assertEqual((await remote.post('/api/studio/passwords', json=payload)).status_code, 403)
        self.assertFalse((self.directory / PASSWORD_KEY_FILE).exists())

    def test_concurrent_first_use_preserves_one_key(self):
        start = Barrier(8, timeout=15)

        def encrypt(index):
            start.wait()
            return PasswordCipher(self.directory).encrypt(str(index))

        with patch.object(Fernet, 'generate_key', wraps=Fernet.generate_key) as generate:
            with ThreadPoolExecutor(max_workers=8) as pool:
                tokens = list(pool.map(encrypt, range(24)))
            generate.assert_called_once_with()
        cipher = PasswordCipher(self.directory)
        self.assertEqual([cipher.decrypt(token) for token in tokens], [str(index) for index in range(24)])
        self.assertEqual(list(self.directory.iterdir()), [self.directory / PASSWORD_KEY_FILE])

    async def test_legacy_plain_value_is_rewritten_on_save(self):
        await self.save(self.password)
        descriptor = self.directory / 'projects' / 'password-test' / 'project.json'
        raw = json.loads(descriptor.read_bytes())
        next(item for item in raw['properties']['local'] if item['key'] == 'connector.password')['value'] = self.password
        descriptor.write_text(json.dumps(raw), encoding='utf-8')
        loaded = (await self.client.get('/api/projects/password-test')).json()
        self.assertTrue(self.values(loaded['properties']['local'])['connector.password'].startswith(PASSWORD_PREFIX))
        self.assertEqual((await self.client.put('/api/projects/password-test', json=loaded)).status_code, 200)
        self.assertNotIn(self.password, descriptor.read_text(encoding='utf-8'))
