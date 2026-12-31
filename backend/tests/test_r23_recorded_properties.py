"""A recorded MYPYUnit case keeps the properties that a caller sends to a Sub Task."""
import asyncio
import unittest

from app.models import Project
from app.mypyunit import run_case, validate_suite
from app.mypyunit_studio import record_case


def project():
    step = lambda name, kind, x, **config: {'id': name, 'name': name, 'type': kind, 'position': {'x': x, 'y': 0}, 'config': config}
    return Project.model_validate({'id': 'p', 'name': 'P', 'tasks': [{
        'id': 'Child', 'name': 'Child', 'kind': 'subtask',
        'activities': [step('Start', 'start', 0), step('End', 'end', 200, inputMappings={'result': 'concat("key-", ${context.properties.orderId})'})],
        'transitions': [{'id': 't', 'source': 'Start', 'target': 'End', 'type': 'success'}]}]})


class RecordedProperties(unittest.TestCase):
    def record(self, **options):
        return asyncio.run(record_case(project(), 'Child', {}, 'local', {}, timeout=15, **options))

    def test_properties_are_sent_and_kept_in_the_case(self):
        recorded = self.record(task_properties={'orderId': 'SO-7'})
        case = recorded['case']
        self.assertEqual(case['taskProperties'], {'orderId': 'SO-7'})
        self.assertIn('key-SO-7', str(case['expected']))
        prepared = validate_suite(project(), {'cases': [case]})[0]
        replayed = asyncio.run(run_case(project(), prepared, 'local', {}, 'Run', 15))
        self.assertEqual(replayed['output'], case['expected'])

    def test_a_case_without_properties_is_unchanged(self):
        for value in (None, {}):
            self.assertNotIn('taskProperties', self.record(task_properties=value)['case'])

    def test_wrong_properties_are_refused_before_the_run(self):
        for value in ([], 'x', 5):
            with self.assertRaisesRegex(ValueError, 'JSON object of names and values'):
                self.record(task_properties=value)


if __name__ == '__main__':
    unittest.main()
