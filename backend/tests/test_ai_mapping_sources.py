"""Generated mappings name the activity they read from, only where that is certain."""
import asyncio
import unittest

from app.ai_mapping_sources import name_sources
from app.models import Project
from app.runtime import WorkflowRuntime


def activity(name, kind, mappings=None, **config):
    return {'id': name, 'name': name, 'type': kind, 'config': {**config, **({'inputMappings': mappings} if mappings else {})}}


def edge(source, target, kind='success'):
    return {'id': source + target, 'source': source, 'target': target, 'type': kind}


class MappingSourceTests(unittest.TestCase):
    def named(self, activities, transitions, groups=()):
        task = {'id': 't', 'name': 'T', 'activities': activities, 'transitions': transitions, 'groups': list(groups)}
        name_sources({'tasks': [task]})
        return {item['id']: item['config'].get('inputMappings') for item in task['activities']}

    def test_last_and_passed_input_become_activity_names(self):
        result = self.named(
            [activity('Begin', 'start', {'Order': '${input.Order}'}),
             activity('Log', 'log', {'message': 'trim(${last.Order.id})', 'payload': {'id': '${input.Order.id}'}}),
             activity('End', 'end', {'result': '${last}', 'transactionId': '${input.transactionId}'})],
            [edge('Begin', 'Log'), edge('Log', 'End')])
        self.assertEqual(result['Begin'], {'Order': '${input.Order}'})
        self.assertEqual(result['Log'], {'message': 'trim(${Begin.Order.id})', 'payload': {'id': '${Begin.Order.id}'}})
        self.assertEqual(result['End'], {'result': '${Log}', 'transactionId': '${input.transactionId}'})

    def test_uncertain_sources_keep_their_original_form(self):
        value = {'result': '${last.x}'}
        for transitions, groups in (
                ([edge('Begin', 'End'), edge('Other', 'End')], ()),
                ([edge('Begin', 'End', 'error')], ()),
                ([edge('Begin', 'End')], [{'id': 'g', 'member_activity_ids': ['End']}])):
            with self.subTest(transitions=transitions, groups=groups):
                result = self.named([activity('Begin', 'start'), activity('Other', 'log'), activity('End', 'end', dict(value))], transitions, groups)
                self.assertEqual(result['End'], value)
        caught = self.named([activity('Catch', 'catch'), activity('Send', 'log', dict(value))], [edge('Catch', 'Send')])
        self.assertEqual(caught['Send'], value)

    def test_copying_a_structure_fills_its_fields_and_one_can_be_overridden(self):
        project = Project.model_validate({'id': 'p', 'name': 'P', 'tasks': [{'id': 't', 'name': 'T', 'kind': 'starter', 'groups': [], 'activities': [
            activity('Begin', 'start', {'Order': '${input.Order}'}),
            activity('End', 'end', {'Order': '${Begin.Order}', 'Order.status': '"NEW"'})], 'transitions': [edge('Begin', 'End')]}]})
        payload = {'Order': {'id': '7', 'status': 'OLD', 'lines': [{'sku': 'A'}]}}
        result = asyncio.run(WorkflowRuntime().run(project.tasks[0], payload, project=project))
        self.assertEqual(result.output, {'Order': {'id': '7', 'status': 'NEW', 'lines': [{'sku': 'A'}]}})
        self.assertEqual(payload['Order']['status'], 'OLD')


if __name__ == '__main__':
    unittest.main()
