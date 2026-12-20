"""Final review: the AI developer delivery package never contains a credential value.

Offline only; no provider is contacted.
"""
import io
import json
import unittest
import zipfile

from app import ai_autonomy

SECRETS = (b'LITERAL-RES-PW', b'LITERAL-TOKEN-STRING', b'LITERAL-CLIENT-SECRET', b'LITERAL-PROD-PW',
           b'LITERAL-BEARER', b'LITERAL-HEADER-ROW', b'LITERAL-MAPPED-PW')
RESULT = {'status': 'verified', 'report': {'plan': {'flows': []}, 'ledger': [], 'hardening': [],
                                           'finalTests': {'passed': 0, 'total': 0, 'suites': []},
                                           'iterations': [], 'properties': []}}


def _project():
    return {
        'name': 'Secret Probe', 'schemas': [],
        'resources': [{'id': 'db', 'name': 'db', 'type': 'jdbc',
                       'config': {'host': 'db.internal', 'username': 'svc', 'password': 'LITERAL-RES-PW',
                                  'tokenUrl': 'https://idp.example.com/token'}}],
        'tasks': [{'id': 't1', 'name': 'Main', 'activities': [
            {'id': 'Call', 'name': 'Call', 'type': 'http',
             'config': {'operation': 'request', 'url': 'https://api.example.com',
                        'headers': {'Authorization': 'Bearer LITERAL-BEARER', 'Accept': 'application/json'},
                        'headerRows': [{'name': 'X-Api-Key', 'value': 'LITERAL-HEADER-ROW'}],
                        'inputMappings': {'password': '"LITERAL-MAPPED-PW"', 'token': '${input.token}',
                                          'apiKey': '${properties.crmApiToken}'}}}],
            'transitions': []}],
        'properties': {'dev': [{'key': 'crmApiToken', 'value': 'LITERAL-TOKEN-STRING', 'data_type': 'string'},
                               {'key': 'clientSecret', 'value': 'LITERAL-CLIENT-SECRET', 'data_type': 'string'},
                               {'key': 'dbHost', 'value': 'db.internal', 'data_type': 'string'}],
                       'prod': [{'key': 'dbPassword', 'value': 'LITERAL-PROD-PW', 'data_type': 'password'}]},
    }


def _all_bytes(body):
    archive = zipfile.ZipFile(io.BytesIO(body))
    for name in archive.namelist():
        data = archive.read(name)
        yield name, data
        if zipfile.is_zipfile(io.BytesIO(data)):
            for inner_name, inner in _all_bytes(data):
                yield f'{name}!{inner_name}', inner


class DeliveryPackageSecretTests(unittest.TestCase):
    def test_literal_credentials_in_properties_connections_and_activities_are_removed(self):
        body, _ = ai_autonomy.delivery_package(_project(), RESULT)
        for name, data in _all_bytes(body):
            for secret in SECRETS:
                self.assertNotIn(secret, data, f'{secret!r} leaked into {name}')

    def test_non_secret_settings_and_references_are_kept(self):
        body, _ = ai_autonomy.delivery_package(_project(), RESULT)
        archive = zipfile.ZipFile(io.BytesIO(body))
        project = json.loads(archive.read('Secret-Probe-delivery/project/project.json'))
        resource = project['resources'][0]['config']
        self.assertEqual(resource['host'], 'db.internal')
        self.assertEqual(resource['tokenUrl'], 'https://idp.example.com/token')
        config = project['tasks'][0]['activities'][0]['config']
        self.assertEqual(config['headers']['Accept'], 'application/json')
        self.assertEqual(config['inputMappings']['token'], '${input.token}')
        self.assertEqual(config['inputMappings']['apiKey'], '${properties.crmApiToken}')
        host = next(r for r in project['properties']['dev'] if r['key'] == 'dbHost')
        self.assertEqual(host['value'], 'db.internal')

    def test_a_secret_setting_never_reuses_a_plain_text_property(self):
        # Improve mode: the open project already has the key as a string property.
        project = {'properties': {'dev': [{'key': 'ordersDbPassword', 'value': 'kept', 'data_type': 'string'}],
                                  'qa': []}}
        reference = ai_autonomy.ensure_property(project, 'ordersDbPassword', data_type='password')
        self.assertEqual(reference, '${properties.ordersDbPassword}')
        for rows in project['properties'].values():
            row = next(r for r in rows if r['key'] == 'ordersDbPassword')
            self.assertEqual(row['data_type'], 'password')
        self.assertEqual(project['properties']['dev'][0]['value'], 'kept')

    def test_caller_project_is_not_mutated(self):
        project = _project()
        ai_autonomy.delivery_package(project, RESULT)
        self.assertEqual(project, _project())


if __name__ == '__main__':
    unittest.main()
