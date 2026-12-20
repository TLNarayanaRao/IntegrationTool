"""Final review: Studio HTTP API, persistence and desktop sidecar lifecycle."""
import io
import mimetypes
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient

from app import main, store

BACKEND = Path(__file__).resolve().parents[1]


class WorkspaceCase(unittest.TestCase):
    folder_prefix = 'mina-final-api-'

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix=self.folder_prefix))
        self.addCleanup(lambda: __import__('shutil').rmtree(self.root, ignore_errors=True))
        self.enterContext(patch.multiple(store, DATA_DIR=self.root, PROJECTS_DIR=self.root / 'projects',
                                         LEGACY_DB=self.root / 'missing.db'))
        self.client = TestClient(main.app, raise_server_exceptions=False)

    def create(self, project_id='final-api', name='Final API'):
        response = self.client.post('/api/projects', json={'id': project_id, 'name': name})
        self.assertEqual(response.status_code, 200, response.text)
        return response


class ProjectDownloadHeaders(WorkspaceCase):
    # A Windows profile such as C:\Users\李雷 puts non-Latin-1 text in the data path.
    folder_prefix = 'mina-final-\u674e\u96f7-'

    def test_project_json_download_works_from_a_unicode_workspace(self):
        self.create()
        response = self.client.get('/api/projects/final-api/json')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['id'], 'final-api')
        storage = response.headers['x-project-storage']
        storage.encode('ascii')
        self.assertEqual(Path(unquote(storage)), store.project_dir('final-api'))


class ListenerMessages(unittest.TestCase):
    def test_batch_listener_conflict_message_is_readable(self):
        client = TestClient(main.app, raise_server_exceptions=False)
        with patch.object(main, '_batch_active', return_value=True):
            response = client.post('/api/listeners/final-api/orders', json={})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['detail'], "Open the active task's preview URL from Execution task.")


class ConnectionTestFailures(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app, raise_server_exceptions=False)

    def check(self, kind, config):
        response = self.client.post('/api/connections/test', json={'id': 'c', 'name': 'c', 'type': kind, 'config': config})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_refused_endpoint_is_a_failed_test_not_a_server_error(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        result = self.check('sftp', {'host': '127.0.0.1', 'port': port, 'timeout': 2})
        self.assertFalse(result['ok'])
        self.assertIn(f'127.0.0.1:{port}', result['message'])

    def test_malformed_port_is_reported(self):
        result = self.check('ftp', {'host': '127.0.0.1', 'port': 'not-a-port'})
        self.assertFalse(result['ok'])

    def test_unusable_sap_tid_database_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            missing = Path(folder) / 'missing-folder' / 'tid.db'
            result = self.check('sap_tid', {'mode': 'database', 'driver': 'sqlite', 'url': str(missing)})
        self.assertFalse(result['ok'])
        self.assertIn('SAP TID', result['message'])


class StudioAssetMediaTypes(unittest.TestCase):
    def test_registry_override_cannot_serve_studio_scripts_as_text(self):
        # Simulate HKCR\.js "Content Type" = text/plain, which Python reads on Windows.
        mimetypes.add_type('text/plain', '.js')
        mimetypes.add_type('text/plain', '.css')
        main.register_studio_media_types()
        self.assertEqual(mimetypes.guess_type('index-abc.js')[0], 'text/javascript')
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'app.js').write_text('export default 1;\n', encoding='utf-8')
            Path(folder, 'app.css').write_text('body{}\n', encoding='utf-8')
            static = FastAPI()
            static.mount('/', StaticFiles(directory=folder), name='studio')
            client = TestClient(static)
            self.assertEqual(client.get('/app.js').headers['content-type'].split(';')[0], 'text/javascript')
            self.assertEqual(client.get('/app.css').headers['content-type'].split(';')[0], 'text/css')


class CorruptProjectRecovery(WorkspaceCase):
    def test_import_and_save_replace_a_damaged_descriptor(self):
        self.create()
        package = self.client.get('/api/projects/final-api/export')
        self.assertEqual(package.status_code, 200)
        descriptor = store.project_dir('final-api') / 'project.json'
        descriptor.write_text('{damaged', encoding='utf-8')
        self.assertEqual(self.client.get('/api/projects/final-api').status_code, 409)
        imported = self.client.post('/api/projects/import', files={'file': ('final-api.mpackage', package.content)},
                                    data={'overwrite': 'true'})
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(self.client.get('/api/projects/final-api').status_code, 200)
        backups = list((self.root / 'backups' / 'projects').iterdir())
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / 'project.json').read_text(encoding='utf-8'), '{damaged')
        descriptor.write_text('[]', encoding='utf-8')
        saved = self.client.put('/api/projects/final-api', json={'id': 'final-api', 'name': 'Recovered'})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(self.client.get('/api/projects/final-api').json()['name'], 'Recovered')


class LongIdentifiers(WorkspaceCase):
    def test_identifier_too_long_for_the_file_system_is_a_clear_400(self):
        response = self.client.post('/api/projects', json={'id': 'a' * 300, 'name': 'Long'})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn('too long', response.json()['detail'])
        self.create()
        task = {'id': 't' * 300, 'name': 'Long task'}
        response = self.client.put('/api/projects/final-api', json={'id': 'final-api', 'name': 'Final API', 'tasks': [task]})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(self.client.get('/api/projects/final-api').status_code, 200)


class ProjectBackupRetention(WorkspaceCase):
    def test_import_backups_are_bounded_per_project(self):
        self.create()
        self.create('final-api-2', 'Other')
        package = self.client.get('/api/projects/final-api/export').content
        backup_root = self.root / 'backups' / 'projects'
        with patch.dict(os.environ, {'MINA_PROJECT_BACKUP_LIMIT': '2'}):
            store.backup_project('final-api-2')
            for _ in range(4):
                response = self.client.post('/api/projects/import', files={'file': ('p.mpackage', package)},
                                            data={'overwrite': 'true'})
                self.assertEqual(response.status_code, 200, response.text)
                time.sleep(0.002)
        names = sorted(entry.name for entry in backup_root.iterdir())
        self.assertEqual(len([name for name in names if name.startswith('final-api-2-')]), 1)
        mine = [name for name in names if not name.startswith('final-api-2-')]
        self.assertEqual(len(mine), 2)
        self.assertIn(response.headers['x-mina-project-backup'], mine)


class SidecarLifeline(unittest.TestCase):
    def test_closing_stdin_requests_shutdown_then_forces_exit(self):
        import run_sidecar

        class Server:
            should_exit = False

        server, exits, sleeps = Server(), [], []
        thread = run_sidecar.watch_parent_lifeline(server, io.BytesIO(b'ignored'), grace_seconds=4,
                                                   force_exit=exits.append, sleep=sleeps.append)
        thread.join(5)
        self.assertTrue(server.should_exit)
        self.assertEqual(sleeps, [4])
        self.assertEqual(exits, [0])

    def test_packaged_style_runtime_exits_when_the_shell_closes_stdin(self):
        with tempfile.TemporaryDirectory() as folder:
            environment = {**os.environ, 'MINA_PORT': '0', 'MINA_DESKTOP_TOKEN': 'b' * 64, 'MINA_DATA_DIR': folder,
                           'MINA_PARENT_LIFELINE': 'stdin', 'OPENAI_API_KEY': '', 'PYTHONUTF8': '1',
                           'PYTHONPATH': os.pathsep.join([str(BACKEND), str(BACKEND.parent)])}
            process = subprocess.Popen([sys.executable, 'run_sidecar.py'], cwd=BACKEND, env=environment,
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            try:
                deadline = time.monotonic() + 120
                line = ''
                while time.monotonic() < deadline and not line.startswith('MINA_DESKTOP_PORT='):
                    line = process.stdout.readline()
                    if not line and process.poll() is not None:
                        break
                self.assertTrue(line.startswith('MINA_DESKTOP_PORT='), line)
                process.stdin.close()
                self.assertIsNotNone(process.wait(timeout=20))
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(10)
                process.stdout.close()


if __name__ == '__main__':
    unittest.main()
