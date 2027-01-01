"""Large whole numbers of environment properties survive Studio, whose browser rounds them above 2^53."""
import json
import unittest

from app.integration_libraries import studio_project, studio_project_input
from app.models import EnvironmentProperty, Project

BIG = 9007199254740993


def project(*properties):
    sample = Project(id='p', name='P')
    sample.properties = {'local': [EnvironmentProperty(key=key, value=value, data_type=kind) for key, value, kind in properties]}
    return sample


class BrowserNumberTests(unittest.TestCase):
    def test_large_numbers_are_sent_as_text_and_stored_as_numbers(self):
        source = project(('id', str(BIG), 'long'), ('low', -BIG, 'integer'), ('small', 2 ** 53 - 1, 'long'),
                         ('doc', {'ids': [BIG], 'n': 1}, 'json'), ('plain', {'n': 1}, 'json'), ('text', str(BIG), 'string'))
        view = studio_project(source)
        sent = {item['key']: item['value'] for item in view['properties']['local']}
        self.assertEqual(sent, {'id': str(BIG), 'low': str(-BIG), 'small': 2 ** 53 - 1, 'doc': json.dumps({'ids': [BIG], 'n': 1}),
                                'plain': {'n': 1}, 'text': str(BIG)})
        stored = studio_project_input(json.loads(json.dumps(view)))
        kept = {item.key: item.value for item in stored.properties['local'] if item.key in sent}
        self.assertEqual(kept, {item.key: item.value for item in source.properties['local']})
        self.assertEqual(source.properties['local'][0].value, BIG, 'the stored project is not changed')
        exported = studio_project(source, workspace=True)['properties']['local']
        self.assertEqual([item['value'] for item in exported if item['key'] in ('id', 'doc')], [BIG, {'ids': [BIG], 'n': 1}])


if __name__ == '__main__':
    unittest.main()
