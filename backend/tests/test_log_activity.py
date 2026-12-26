"""Log activity: payload switch, masking, size limit, templates, levels, faults and memory bound."""
import asyncio
import unittest

from app.models import Activity, EnvironmentProperty, Project, TaskDefinition, Transition
from app.runtime import WorkflowRuntime


def run_log(config, payload=None, properties=None, project_properties=None):
    acts = [Activity(id='s', type='start', name='Start', config={}),
            Activity(id='log', type='log', name='Log-Order', config=config),
            Activity(id='e', type='end', name='End', config={})]
    task = TaskDefinition(id='t', name='t', kind='starter', activities=acts,
                          transitions=[Transition(id='1', source='s', target='log'), Transition(id='2', source='log', target='e')])
    project = Project(id='p', name='p', tasks=[task])
    if project_properties is not None:
        project.properties = {'local': project_properties}
        project.active_environment = 'local'
    runtime = WorkflowRuntime()
    result = asyncio.run(runtime.run(task, payload if payload is not None else {}, resources={}, project=project,
                                     properties=properties or {}))
    entries = [entry for entry in result.logs if entry.get('activityId') == 'log' and 'activityName' in entry]
    return result, entries


class LogActivity(unittest.TestCase):
    def test_include_payload_checkbox_is_respected_even_with_a_payload_mapping(self):
        base = {'level': 'INFO', 'message': 'hello', 'inputMappings': {'payload': '${last}'}}
        _, off = run_log({**base, 'includePayload': False}, {'a': 1})
        self.assertNotIn('payload', off[0])
        _, on = run_log({**base, 'includePayload': True}, {'a': 1})
        self.assertEqual(on[0]['payload'], {'a': 1})
        # Activities saved before the checkbox existed keep including a mapped payload.
        _, legacy = run_log({'level': 'INFO', 'message': 'hello', 'inputMappings': {'payload': '${last}'}}, {'a': 1})
        self.assertEqual(legacy[0]['payload'], {'a': 1})

    def test_secrets_and_sensitive_fields_are_masked(self):
        props = [EnvironmentProperty(key='dbPassword', value='S3cr3t!', data_type='password')]
        _, entries = run_log({'level': 'INFO', 'message': 'pw ${properties.dbPassword}', 'includePayload': True},
                             {'user': 'ann', 'password': 'hunter2', 'card': {'cardNumber': '4111111111111111'}, 'note': 'uses S3cr3t!'},
                             properties={'dbPassword': 'S3cr3t!'}, project_properties=props)
        entry = entries[0]
        self.assertEqual(entry['message'], 'pw ****')
        self.assertEqual(entry['payload']['password'], '****')
        self.assertEqual(entry['payload']['card']['cardNumber'], '****')
        self.assertEqual(entry['payload']['note'], 'uses ****')
        self.assertEqual(entry['payload']['user'], 'ann')

    def test_masking_can_be_switched_off(self):
        _, entries = run_log({'level': 'INFO', 'message': 'x', 'includePayload': True, 'maskSensitive': False}, {'password': 'hunter2'})
        self.assertEqual(entries[0]['payload']['password'], 'hunter2')

    def test_large_payloads_are_cut_and_marked(self):
        _, entries = run_log({'level': 'INFO', 'message': 'big', 'includePayload': True, 'logPayloadLimit': 100}, {'blob': 'x' * 5000})
        entry = entries[0]
        self.assertTrue(entry['payloadTruncated'])
        self.assertLess(len(entry['payload']), 200)
        self.assertIn('more characters not logged', entry['payload'])
        _, whole = run_log({'level': 'INFO', 'message': 'big', 'includePayload': True, 'logPayloadLimit': 0}, {'blob': 'x' * 5000})
        self.assertEqual(len(whole[0]['payload']['blob']), 5000)

    def test_log_settings_can_come_from_properties(self):
        config = {'level': 'INFO', 'message': 'x', 'includePayload': '${properties.log.payload}',
                  'maskSensitive': '${properties.log.mask}', 'logPayloadLimit': '${properties.log.limit}'}
        values = {'log.payload': True, 'log.mask': False, 'log.limit': 40}
        _, entries = run_log(config, {'password': 'hunter2', 'blob': 'x' * 500}, properties=values)
        self.assertTrue(entries[0]['payloadTruncated'])
        self.assertIn('hunter2', entries[0]['payload'])
        _, entries = run_log(config, {'password': 'hunter2'}, properties={**values, 'log.payload': 'false'})
        self.assertNotIn('payload', entries[0])
        # A name no property has must not switch masking off.
        _, entries = run_log(config, {'password': 'hunter2'}, properties={'log.payload': True})
        self.assertEqual(entries[0]['payload']['password'], '****')

    def test_message_template_fills_references_and_flags_missing_ones(self):
        _, entries = run_log({'level': 'INFO', 'message': 'Order ${input.id} for ${input.customer.name}; ${input.missing}'},
                             {'id': 42, 'customer': {'name': 'Ann'}})
        self.assertEqual(entries[0]['message'], 'Order 42 for Ann; <missing: input.missing>')

    def test_references_inside_mapped_text_are_data(self):
        _, entries = run_log({'level': 'INFO', 'inputMappings': {'message': '${input.note}'}}, {'note': 'pay ${properties.price} now'})
        self.assertEqual(entries[0]['message'], 'pay ${properties.price} now')

    def test_level_aliases(self):
        for given, expected in (('WARNING', 'WARN'), ('warn', 'WARN'), ('TRACE', 'DEBUG'), ('CRITICAL', 'ERROR'), ('FATAL', 'ERROR'), ('nonsense', 'INFO')):
            _, entries = run_log({'level': given, 'message': 'x'})
            self.assertEqual(entries[0]['level'], expected, given)

    def test_business_fields_are_attached_and_masked(self):
        _, entries = run_log({'level': 'INFO', 'message': 'x', 'fields': {'orderId': 'A-1', 'apiKey': 'k-123'}})
        self.assertEqual(entries[0]['fields'], {'orderId': 'A-1', 'apiKey': '****'})

    def test_job_log_memory_is_bounded(self):
        runtime = WorkflowRuntime()
        logs = []
        for index in range(runtime.MAX_JOB_LOG_ENTRIES + 250):
            runtime.log(logs, 'INFO', f'entry {index}')
        self.assertEqual(len(logs), runtime.MAX_JOB_LOG_ENTRIES)
        marker = logs[runtime.MAX_JOB_LOG_ENTRIES // 10]
        self.assertEqual(marker['kind'], 'log_truncated')
        self.assertEqual(marker['dropped'], 251)
        self.assertEqual(logs[0]['message'], 'entry 0')
        self.assertEqual(logs[-1]['message'], f'entry {runtime.MAX_JOB_LOG_ENTRIES + 249}')


if __name__ == '__main__':
    unittest.main()
