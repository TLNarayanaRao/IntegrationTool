"""MYPYUnit in the Studio: what runs without a mock, and how a failed case explains itself."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main
from app.models import Project
from app.mypyunit import Probes, different_paths

ROOT = Path(__file__).resolve().parents[2]
HL7 = 'MSH|^~\\&|LAB|WEST|MINA|HUB|20260101120000||ADT^A01|77|P|2.5\rPID|1||5||DOE^JANE\r'


def step(name, kind, **config):
    return {'id': f'{kind}-{name.lower()}', 'name': name, 'type': kind, 'config': config}


def project(*steps):
    return Project.model_validate({'id': 'unit', 'name': 'Unit', 'active_environment': 'local', 'active_task_id': 'main',
                                   'properties': {'local': []}, 'tasks': [{
                                       'id': 'main', 'name': 'Admissions', 'activities': list(steps),
                                       'transitions': [{'id': f'e{i}', 'source': a['id'], 'target': b['id']}
                                                       for i, (a, b) in enumerate(zip(steps, steps[1:]))]}]})


START, END = step('Start', 'start'), step('End', 'end')


class StudioSuiteTests(unittest.TestCase):
    def run_suite(self, item, case):
        with patch.object(main, 'get_project', return_value=item):
            response = TestClient(main.app).post('/api/projects/unit/mypyunit', json={'suite': {'cases': [{'task': 'main', **case}]}})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['results']

    def test_an_hl7_flow_needs_a_mock_for_its_receiver_only(self):
        item = project(step('Receive', 'basic', operation='mllp_receive', port=2575), step('Parse', 'basic', operation='hl7_parse'),
                       step('End', 'end', inputMappings={'result': '${basic-parse.values.PID-5.1}'}))
        mocks = [{'task': 'main', 'activity': 'basic-receive', 'output': {'message': HL7}}]
        self.assertEqual([(row['mode'], row['errors']) for row in self.run_suite(item, {'mocks': mocks, 'expected': {'result': 'DOE'}})],
                         [('Run', []), ('Debug', [])])
        for row in self.run_suite(item, {'expected': {'result': 'DOE'}}):
            self.assertIn('Mock required for Admissions/Receive', row['errors'])
            self.assertEqual(row['missingMocks'], [{'task': 'main', 'activity': 'basic-receive'}])

    def test_a_failed_case_says_where_and_why(self):
        item = project(START, step('Check', 'throw', message='Order 7 is closed', errorType='OrderClosed'), END)
        for row in self.run_suite(item, {'expected': {}}):
            self.assertEqual(row['errors'], ['Expected completed, received failed at Admissions/Check (OrderClosed)'])
            self.assertEqual(row['reason'], 'Order 7 is closed')
        item.tasks[0].transitions[0].type, item.tasks[0].transitions[0].condition = 'success_condition', 'frob('
        for row in self.run_suite(item, {'expected': {}}):
            self.assertIn('Unclosed', row['reason'])

    def test_a_different_output_is_located_and_shown(self):
        item = project(START, END)
        case = {'input': {'id': 1, 'lines': [{'qty': 2}], 'new': True}, 'expected': {'id': 1, 'lines': [{'qty': 3}], 'old': 'x'}}
        for row in self.run_suite(item, case):
            self.assertEqual(row['errors'], ['Output differs from expected: /lines/0/qty, /old (missing), /new (not expected)'])
            self.assertEqual(row['actual'], case['input'])
        passed = self.run_suite(item, {**case, 'expected': case['input']})[0]
        self.assertFalse({'actual', 'reason', 'missingMocks'} & passed.keys())

    def test_a_case_that_cannot_run_does_not_hide_the_others(self):
        with patch('app.mypyunit.run_case', side_effect=RuntimeError('no loop')):
            rows = self.run_suite(project(START, END), {'expected': {}})
        self.assertEqual([row['errors'] for row in rows], [['Case could not execute: no loop']] * 2)


class IsolationTests(unittest.TestCase):
    def test_only_in_memory_activities_run_without_a_mock(self):
        for kind, config in (('json', {'operation': 'parse'}), ('xml', {'operation': 'render'}), ('flat', {'operation': 'parse'}),
                             ('mapper', {'targetSchemaId': 'orders'}), ('basic', {'operation': 'yaml_parse'}),
                             ('basic', {'operation': 'assign'})):
            self.assertTrue(Probes.in_memory(kind, config), (kind, config))
        for kind, config in (('http', {'operation': 'request'}), ('jdbc', {}), ('file', {'operation': 'read'}), ('python', {}),
                             ('java', {}), ('basic', {'operation': 'mllp_send'}), ('basic', {'operation': 'external_command'}),
                             ('basic', {'operation': 'deduplicate'}), ('basic', {'operation': 'as2_send'}), ('basic', {'operation': 'grpc_invoke'}),
                             ('flat', {'operation': 'parse', 'inputSource': 'File'}), ('json', {'operation': 'parse', 'streamEnabled': True}),
                             ('flat', {'operation': 'parse', 'inputMappings': {'inputSource': '${last.mode}'}}),
                             ('mapper', {'xmlStylesheet': '<x/>'}), ('call_task', {'spawn': True})):
            self.assertFalse(Probes.in_memory(kind, config), (kind, config))

    def test_differences_are_limited_and_escaped(self):
        self.assertEqual(different_paths({'a/b': 1}, {'a/b': 2}), '/a~1b')
        self.assertEqual(different_paths([1], [1, 2]), 'the list (1 items instead of 2)')
        self.assertEqual(different_paths(1, 2), 'the whole value')
        self.assertTrue(different_paths({str(i): 0 for i in range(9)}, {str(i): 1 for i in range(9)}).endswith(' and more'))


class CommandLineTests(unittest.TestCase):
    def test_log_checks_work_in_the_exported_engine(self):
        item = project(START, step('Log', 'log', level='WARN', message='retry order 7'), END)
        suite = {'cases': [{'task': 'main', 'assertions': [{'on': 'log', 'level': 'WARN', 'contains': 'retry order'}]},
                           {'task': 'main', 'assertions': [{'on': 'log', 'contains': 'retry order', 'exists': False}]}]}
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            paths = [Path(folder, name) for name in ('project.json', 'suite.json', 'report.json')]
            paths[0].write_text(item.model_dump_json(), encoding='utf-8')
            paths[1].write_text(json.dumps(suite), encoding='utf-8')
            subprocess.run([sys.executable, '-W', 'ignore', str(ROOT / 'scripts/ci/test-project.py'), str(paths[0]), str(paths[1]),
                            '--mock-only', '--mode', 'engine', '--mode', 'run', '--report', str(paths[2])], cwd=ROOT, capture_output=True, timeout=90)
            rows = json.loads(paths[2].read_text(encoding='utf-8'))['results']
        self.assertEqual([(row['case'], row['mode'], row['passed']) for row in rows],
                         [(1, 'Run', True), (1, 'Engine Python', True), (2, 'Run', False), (2, 'Engine Python', False)], rows)


if __name__ == '__main__':
    unittest.main()
