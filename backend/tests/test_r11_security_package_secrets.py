"""Normal .mpkg exports must not carry secret-named plain-text property values.

Before the fix only ``password`` typed properties were blanked, so values of
string properties such as ``crmApiToken`` or ``clientSecret`` were written into
``application/project.json``, ``environments/<env>.json`` and
``deployment/on-prem/environment.properties``. They now follow the password
path: blank in the package, listed in ``secrets.required.json`` and supplied at
deployment through ``MINA_SECRET_VALUES``.
"""
import io
import json
import os
import tarfile
import unittest
import zipfile
from unittest.mock import patch

from app.main import build_deployment_archive
from app.models import Project

TOKEN = 'tok-R11-ZX81-never-in-package'
CLIENT_SECRET = 'cs-R11-Q7-never-in-package'


def project() -> Project:
    return Project.model_validate({
        'id': 'r11-secrets', 'name': 'R11 Secrets', 'active_task_id': 'main',
        'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': [
            {'id': 'begin', 'name': 'Start', 'type': 'start', 'config': {}},
            {'id': 'done', 'name': 'End', 'type': 'end', 'config': {'inputMappings': {
                'a': '${properties.crmApiToken}', 'b': '${properties.oauth.clientSecret}',
                'c': '${properties.oauth.tokenUrl}', 'd': '${properties.ai.maxTokens}',
                'e': '${properties.alias.token}'}}},
        ], 'transitions': [{'id': 't', 'source': 'begin', 'target': 'done'}]}],
        'properties': {'dev': [
            {'key': 'crmApiToken', 'value': TOKEN, 'data_type': 'string'},
            {'key': 'oauth.clientSecret', 'value': CLIENT_SECRET, 'data_type': 'string'},
            {'key': 'oauth.tokenUrl', 'value': 'https://login.example.test/token', 'data_type': 'string'},
            {'key': 'ai.maxTokens', 'value': 512, 'data_type': 'integer'},
            {'key': 'alias.token', 'value': '${properties.crmApiToken}', 'data_type': 'string'},
        ]},
    })


def entries(body: bytes, archive: str) -> dict[str, bytes]:
    if archive == 'tar.gz':
        with tarfile.open(fileobj=io.BytesIO(body), mode='r:gz') as bundle:
            return {m.name: bundle.extractfile(m).read() for m in bundle.getmembers() if m.isfile()}
    with zipfile.ZipFile(io.BytesIO(body)) as bundle:
        return {name: bundle.read(name) for name in bundle.namelist()}


class PackageSecretPropertyTests(unittest.TestCase):
    def test_secret_named_string_values_never_enter_any_archive(self):
        for archive in ('mpkg', 'zip', 'tar.gz'):
            with self.subTest(archive=archive):
                body, _, _, manifest = build_deployment_archive(project(), 'on-prem', ['dev'], None, archive, None)
                files = entries(body, archive)
                for name, content in files.items():
                    self.assertNotIn(TOKEN.encode(), content, name)
                    self.assertNotIn(CLIENT_SECRET.encode(), content, name)
                self.assertIn('crmApiToken', manifest['secretKeys'])
                self.assertIn('oauth.clientSecret', manifest['secretKeys'])
                required = json.loads(files['deployment/secrets.required.json'])['required']
                self.assertIn('crmApiToken', required)
                values = {row['key']: row['value'] for row in json.loads(files['environments/dev.json'])}
                # Locations, numbers and property references are not credentials.
                self.assertEqual(values['oauth.tokenUrl'], 'https://login.example.test/token')
                self.assertEqual(values['ai.maxTokens'], 512)
                self.assertEqual(values['alias.token'], '${properties.crmApiToken}')
                self.assertNotIn('oauth.tokenUrl', manifest['secretKeys'])
                self.assertIn('crmApiToken=\n', files['deployment/on-prem/environment.properties'].decode())

    def test_cloud_and_python_engine_packages_have_no_secret_value(self):
        for target, archive in (('cloud', 'mpkg'), ('on-prem', 'python-engine')):
            with self.subTest(target=target, archive=archive):
                body, _, _, manifest = build_deployment_archive(project(), target, ['dev'], None, archive, None)
                for name, content in entries(body, 'zip').items():
                    self.assertNotIn(TOKEN.encode(), content, name)
                    self.assertNotIn(CLIENT_SECRET.encode(), content, name)
                self.assertIn('crmApiToken', manifest['secretKeys'])

    def test_deployment_supplies_the_value_through_the_secret_path(self):
        import run_deployment
        body, _, _, _ = build_deployment_archive(project(), 'on-prem', ['dev'], None, 'mpkg', None)
        packaged = Project.model_validate(json.loads(entries(body, 'mpkg')['application/project.json']))
        with patch.dict(os.environ, {'MINA_SECRET_VALUES': json.dumps({'crmApiToken': TOKEN})}):
            os.environ.pop('MINA_SECRET_FILE', None)
            run_deployment.apply_deployment_values(packaged, 'dev')
        values = {row.key: row.value for row in packaged.properties['dev']}
        self.assertEqual(values['crmApiToken'], TOKEN)


class StudioDeploySecretTests(unittest.IsolatedAsyncioTestCase):
    async def test_studio_deploy_sends_text_secrets_through_the_secret_store(self):
        import httpx
        from app import main
        received = {}
        original = httpx.AsyncClient

        def control_plane(request):
            if request.method == 'GET':
                return httpx.Response(200, json={'enabled': True, 'target': 'on-prem'})
            received['package'] = request.content
            received['deployment'] = json.loads(request.content.split(b'name="options"', 1)[1].split(b'\r\n\r\n', 1)[1].split(b'\r\n--', 1)[0])
            return httpx.Response(200, json={'packageId': 'r11:1.0.0', 'deployment': {'id': 'deployment-1', 'state': 'RUNNING'}})

        with patch.object(main, 'get_project', return_value=project()), \
                patch.object(main.httpx, 'AsyncClient',
                             side_effect=lambda **options: original(transport=httpx.MockTransport(control_plane), **options)):
            transport = httpx.ASGITransport(app=main.app, client=('127.0.0.1', 52000))
            async with original(transport=transport, base_url='http://127.0.0.1:8787') as client:
                response = await client.post('/api/projects/r11-secrets/package/deploy', json={
                    'controlPlaneUrl': 'https://cp.example.test', 'environment': 'dev', 'start': False,
                    'secrets': {'oauth.clientSecret': 'operator-supplied'}})
        self.assertEqual(response.status_code, 200, response.text)
        form = received['package']
        packaged = entries(form[form.index(b'PK\x03\x04'):form.rindex(b'PK\x05\x06') + 22], 'mpkg')
        self.assertTrue(packaged)
        for name, content in packaged.items():
            self.assertNotIn(TOKEN.encode(), content, name)
        secrets = received['deployment']['secrets']
        self.assertEqual(secrets['crmApiToken'], TOKEN)
        # An operator-supplied value wins over the project value.
        self.assertEqual(secrets['oauth.clientSecret'], 'operator-supplied')
        self.assertNotIn('oauth.tokenUrl', secrets)


if __name__ == '__main__':
    unittest.main()
