"""Production properties: refused for Run and Debug in Studio, used by the packaged application."""
import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile

from fastapi.testclient import TestClient

from app.main import app

NAME = 'production-properties-e2e'


def project():
    def value(text):
        return [dict(key='orders.host', value=text, data_type='string')]
    return dict(id=NAME, name='Production-Properties-E2E', resources=[], schemas=[], active_task_id='main',
                properties={'local': value('local-host'), 'production': value('live-host')},
                tasks=[dict(id='main', name='Main', kind='starter', activities=[
                    dict(id='start', name='Start', type='start', config={}),
                    dict(id='end', name='End', type='end', config={'inputMappings': {'host': '${properties.orders.host}'}})],
                    transitions=[dict(id='se', source='start', target='end')])])


class ProductionPropertiesTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.assertEqual(self.client.post('/api/projects', json=project()).status_code, 200)
        self.addCleanup(self.client.delete, f'/api/projects/{NAME}')

    def test_studio_saves_production_but_never_runs_with_it(self):
        changed = project()
        changed['properties']['production'][0]['value'] = 'new-live-host'
        self.assertEqual(self.client.put(f'/api/projects/{NAME}', json=changed).status_code, 200)
        saved = self.client.get(f'/api/projects/{NAME}').json()
        self.assertEqual(saved['properties']['production'][0]['value'], 'new-live-host')
        for action in ('run', 'debug'):
            for environment in ('production', 'PRD', 'prod-eu'):
                with self.subTest(action=action, environment=environment):
                    refused = self.client.post(f'/api/projects/{NAME}/{action}', json={'task_id': 'main', 'environment': environment})
                    self.assertEqual(refused.status_code, 403, refused.text)
                    self.assertIn('Production cannot be used to run', refused.json()['detail'])
        local = self.client.post(f'/api/projects/{NAME}/run', json={'task_id': 'main', 'environment': 'local'})
        self.assertEqual(local.json()['output'], {'host': 'local-host'})

    def test_application_packaged_for_production_runs_with_production_values(self):
        for archive in ('python-direct', 'python-engine'):
            with self.subTest(archive=archive), tempfile.TemporaryDirectory(prefix='production-export-') as folder:
                response = self.client.get(f'/api/projects/{NAME}/package', params={
                    'archive': archive, 'environments': 'production', 'starters': 'main'})
                self.assertEqual(response.status_code, 200, response.text if response.status_code != 200 else '')
                with zipfile.ZipFile(io.BytesIO(response.content)) as package:
                    package.extractall(folder)
                result = subprocess.run([sys.executable, '-m', 'application.main', '--task', 'main', '--input', '{}'],
                                        cwd=folder, text=True, capture_output=True, timeout=45)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(json.loads(result.stdout), {'host': 'live-host'})


if __name__ == '__main__':
    unittest.main()
