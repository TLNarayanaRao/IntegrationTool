"""Resources folder: connection tests that match the runtime, and library catalog care."""
import tempfile
import threading
import socketserver
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import integration_libraries as libraries, main
from app.connection_checks import kafka_client_settings
from app.models import Project
from app.variable_state import SharedVariables


class _FtpServer(socketserver.StreamRequestHandler):
    """Just enough of an FTP server to accept or refuse a sign-in."""
    def handle(self):
        def reply(text): self.wfile.write((text + '\r\n').encode())
        reply('220 ready')
        folder = '/'
        for raw in self.rfile:
            command, _, value = raw.decode().strip().partition(' ')
            command = command.upper()
            if command == 'USER': reply('331 password')
            elif command == 'PASS': reply('230 in' if value == 'right' else '530 Login incorrect')
            elif command == 'CWD':
                if value == '/missing': reply('550 No such directory')
                else:
                    if value != '.': folder = value
                    reply('250 ok')
            elif command == 'PWD': reply(f'257 "{folder}"')
            elif command == 'QUIT':
                reply('221 bye')
                return
            else: reply('502 no')


class ConnectionChecks(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app, raise_server_exceptions=False)

    def check(self, kind, config):
        response = self.client.post('/api/connections/test', json={'id': 'c', 'name': 'c', 'type': kind, 'config': config})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_ftp_test_signs_in_and_opens_the_working_directory(self):
        with socketserver.ThreadingTCPServer(('127.0.0.1', 0), _FtpServer) as server:
            server.daemon_threads = True
            threading.Thread(target=server.serve_forever, daemon=True).start()
            config = {'host': '127.0.0.1', 'port': str(server.server_address[1]), 'username': 'u', 'timeoutSeconds': 5}
            good = self.check('ftp', {**config, 'password': 'right', 'workingDirectory': '/orders'})
            wrong = self.check('ftp', {**config, 'password': 'wrong'})
            missing = self.check('ftp', {**config, 'password': 'right', 'workingDirectory': '/missing'})
            server.shutdown()
        self.assertTrue(good['ok'], good)
        self.assertIn('/orders', good['message'])
        self.assertFalse(wrong['ok'])
        self.assertIn('Login incorrect', wrong['message'])
        self.assertFalse(missing['ok'])

    def test_sap_tid_checks_the_storage_file_the_listener_uses(self):
        self.assertTrue(self.check('sap_tid', {'mode': 'disabled', 'storageFile': '/nowhere/x'})['ok'])
        with tempfile.TemporaryDirectory() as folder:
            location = Path(folder) / 'tids.properties'
            self.assertTrue(self.check('sap_tid', {'mode': 'active', 'storageFile': str(location)})['ok'])
            self.assertFalse(location.exists(), 'a test must not create the store')
            missing = self.check('sap_tid', {'mode': 'active', 'storageFile': str(Path(folder) / 'none' / 'x')})
        self.assertFalse(missing['ok'])
        self.assertIn('does not exist', missing['message'])

    def test_kafka_test_uses_the_certificates_and_advanced_properties(self):
        settings = kafka_client_settings({'bootstrapServers': 'b:9093', 'securityProtocol': 'SSL', 'sslCaLocation': 'ca.pem',
                                          'sslKeyLocation': 'k.pem', 'clientProperties': '{"broker.address.family":"v4"}'}, 'id')
        self.assertEqual(settings, {'bootstrap.servers': 'b:9093', 'client.id': 'id', 'broker.address.family': 'v4',
                                    'security.protocol': 'SSL', 'ssl.ca.location': 'ca.pem', 'ssl.key.location': 'k.pem'})
        self.assertNotIn('ssl.ca.location', kafka_client_settings({'bootstrapServers': 'b', 'sslCaLocation': ''}, 'id'))


class LibraryCatalog(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.enterContext(patch('app.integration_libraries.catalog_location', return_value=self.root))
        self.client = TestClient(main.app, raise_server_exceptions=False)

    def test_a_published_release_can_be_deleted_but_a_built_in_one_cannot(self):
        sample = libraries.sample_libraries()[0]
        for version in ('7.0.0', '7.1.0'):
            libraries.save_release(sample.model_copy(update={'id': 'mine', 'version': version}))
        rows = {(item['id'], item['version']): item['removable'] for item in self.client.get('/api/libraries').json()}
        self.assertTrue(rows['mine', '7.0.0'])
        self.assertFalse(rows[sample.id, sample.version])
        self.assertEqual(self.client.delete('/api/libraries/mine/7.0.0').status_code, 200)
        self.assertEqual(self.client.delete('/api/libraries/mine/7.0.0').status_code, 404)
        self.assertIsNotNone(libraries.catalog_release('mine', '7.1.0'))
        self.assertEqual(self.client.delete('/api/libraries/mine/7.1.0').status_code, 200)
        self.assertFalse((self.root / 'mine').exists())
        self.assertEqual(self.client.delete(f'/api/libraries/{sample.id}/{sample.version}').status_code, 400)
        self.assertFalse(libraries.delete_release('..', '7.1.0'))

    def test_published_tasks_do_not_depend_on_the_authors_shared_variable_ids(self):
        activity = {'id': 'get', 'name': 'Get', 'type': 'basic', 'config': {
            'operation': 'get_shared_variable', 'sharedVariableId': 'shared-variable-1'}}
        project = Project.model_validate({'id': 'p', 'name': 'P', 'tasks': [
            {'id': 't', 'name': 'T', 'kind': 'subtask', 'activities': [activity]}],
            'shared_variables': [{'id': 'shared-variable-1', 'name': 'limit', 'scope': 'job', 'value': 7}]})
        release = libraries.publish(project, 'lib', 'Lib', '1.0.0', '', {'tasks': ['t']})
        config = release.tasks[0].activities[0].config
        self.assertNotIn('sharedVariableId', config)
        self.assertEqual((config['name'], config['scope'], config['default']), ('limit', 'job', 7))
        # A consumer without that declaration reads the published initial value.
        value = SharedVariables().access('get_shared_variable', config, None, application=('q', 'local', 'lib'), job={})
        self.assertEqual(value, {'name': 'limit', 'value': 7})
        self.assertEqual(project.tasks[0].activities[0].config['sharedVariableId'], 'shared-variable-1')
        with self.assertRaisesRegex(ValueError, 'no longer in the project'):
            libraries.publish(project.model_copy(update={'shared_variables': []}), 'lib', 'Lib', '1.0.0', '', {'tasks': ['t']})


if __name__ == '__main__':
    unittest.main()
