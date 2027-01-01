"""DataCompose names every rule that failed and every schema error in one report."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import app.mapper as mapper
from app.debugger import DebugManager
from app.main import app
from app.mapper import execute_reported
from app.models import Project
from app.raw_python import engine_python_files
from app.runtime import WorkflowRuntime
from app.transform_engine import execute_activity
from app.transformation import run_cases

RULES = [
    {'target': 'order.id', 'source': '${input.id}'},
    {'target': 'order.total', 'source': 'number(${input.total})'},
    {'target': 'order.when', 'source': 'format-date(${input.when}, "yyyy")'},
    {'target': 'order.lines', 'operator': 'for-each', 'source': '${input.lines}'},
    {'target': 'order.lines.sku', 'source': '${input.lines.sku}'},
    {'target': 'order.lines.qty', 'source': 'number(${input.lines.qty})'},
]
DATA = {'id': 7, 'total': 'x', 'when': 'never', 'lines': [{'sku': 'a', 'qty': 1}, {'sku': 'b', 'qty': 'q'}, {'sku': 5, 'qty': 'r'}]}
SCHEMA = {'type': 'object', 'properties': {'order': {'type': 'object', 'required': ['total', 'currency'], 'properties': {
    'id': {'type': 'string'}, 'total': {'type': 'number'},
    'lines': {'type': 'array', 'items': {'type': 'object', 'required': ['qty'], 'properties': {'sku': {'type': 'string'}}}}}}}}
FAILED = ['order.total: ', 'order.when: ', 'order.lines[2].qty: ', 'order.lines[3].qty: ',
          'order.currency: Schema: required field is not mapped', 'order.id: Schema: expected string', 'order.lines[3].sku: Schema: expected string']
XSD = '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:element name="order"><xs:complexType><xs:sequence>
<xs:element name="id" type="xs:int"/><xs:element name="date" type="xs:date"/><xs:element name="total" type="xs:decimal"/>
</xs:sequence></xs:complexType></xs:element></xs:schema>'''


class Report(unittest.TestCase):
    maxDiff = None

    def fault(self, rules, data, **options):
        with self.assertRaises(Exception) as caught:
            execute_reported({'input': data, 'last': data}, rules, {'typeCoercion': 'safe', **options})
        return caught.exception

    def check(self, errors, *parts):
        self.assertEqual(len(errors), len(parts), errors)
        for part in parts:
            self.assertTrue(any(error.startswith(part) for error in errors), (part, errors))

    def test_every_rule_and_schema_error(self):
        fault = self.fault(RULES, DATA, targetSchema=SCHEMA)
        self.check(fault.errors, *FAILED)
        self.assertTrue(str(fault).startswith('Mapping failed: 7 errors\n1. order.total: '), str(fault))
        self.assertEqual(fault.details['errorCount'], 7)
        self.assertIsInstance(fault, ValueError)
        self.assertEqual(fault.fault_type, 'ValueError')  # as when only the first rule was named

    def test_schema_is_only_checked_when_asked(self):
        self.check(self.fault(RULES, DATA, targetSchema=SCHEMA, validateOutput=False).errors, *FAILED[:4])

    def test_one_error_keeps_its_message_and_type(self):
        fault = self.fault(RULES[:2], DATA)
        self.assertIs(type(fault), ValueError)
        self.assertTrue(str(fault).startswith('order.total: '))
        self.assertEqual(str(self.fault(RULES[:1], DATA, targetSchema=SCHEMA['properties']['order'] | {'required': ['order', 'x']})),
                         'Target schema validation failed: x: required field is not mapped')

    def test_handled_errors_are_not_reported(self):
        rules = RULES[:3]
        for policy in ('skip-field', 'use-null'):
            self.assertIn('order', execute_reported({'input': DATA}, rules, {'onMappingError': policy}))
        fault = self.fault([*rules, {'target': 'order.id.x', 'source': '1'}, {'target': 'order.id.y', 'source': '2'}], DATA, onMappingError='skip-field')
        self.check(fault.errors, 'order.id.x: ', 'order.id.y: ')

    def test_every_schema_error(self):
        fault = self.fault(RULES[:1], DATA, targetSchema=SCHEMA)
        self.assertEqual(str(fault), 'Target schema validation failed: 3 errors\n1. order.total: required field is not mapped\n'
                                     '2. order.currency: required field is not mapped\n3. order.id: expected string')

    def test_a_working_mapping_runs_once_and_a_failed_one_twice(self):
        calls = []
        real = mapper.execute
        with patch.object(mapper, 'execute', lambda *args: calls.append(1) or real(*args)):
            execute_reported({'input': DATA}, RULES[:1])
            self.assertEqual(len(calls), 1)
            with self.assertRaises(ValueError):
                execute_reported({'input': DATA}, RULES)
            self.assertEqual(len(calls), 3)

    def test_limits_are_not_hidden(self):
        fault = self.fault(RULES, DATA, maxIterations=1)
        self.assertIsInstance(fault, mapper.MappingExecutionLimit)

    def test_the_report_is_bounded(self):
        fault = self.fault([{'target': 'rows', 'operator': 'for-each', 'source': '${input.rows}'}, {'target': 'rows.n', 'source': 'number(${input.rows.n})'}],
                           {'rows': [{'n': 'x'}] * 3000})
        self.assertEqual(len(fault.errors), 1000)
        self.assertIn('at least 1000 errors', str(fault))

    def test_missing_list_items_do_not_shift_schema_errors(self):
        fault = self.fault([{'target': 'n', 'operator': 'for-each', 'source': '${input.n}', 'targetType': 'number[]'}], {'n': ['x', 1, 'y']},
                           targetSchema={'type': 'object', 'properties': {'n': {'type': 'array', 'minItems': 3, 'items': {'type': 'string'}}}})
        self.check(fault.errors, 'n[1]: ', 'n[3]: ')

    def test_a_damaged_source_is_reported_once_with_all_its_errors(self):
        rules = [{'target': name, 'source': f'xpath1("/a/{name}")'} for name in 'bcd']
        fault = self.fault(rules, {}, xmlSource='<a><b>1 & 2</b><c>x</d></a>')
        self.assertEqual(len(fault.errors), 2, fault.errors)
        self.assertIn('"&"', fault.errors[0])
        self.assertIn('</c> is expected', fault.errors[1])

    def test_source_coercion(self):
        contract = json.dumps({'type': 'object', 'required': ['a'], 'properties': {'b': {'type': 'integer'}}})
        options = {'sourceCoercions': {'rows': {'path': 'input.rows', 'cardinality': '*', 'schema': contract}}}
        rules = [{'target': name, 'source': '${coerced.rows}'} for name in ('x', 'y')]
        fault = self.fault(rules, {'rows': [{'b': 'x'}, {'a': 1}, {'b': 2}]}, **options)
        self.check([error.split("'rows': ")[-1].removeprefix('x: ') for error in fault.errors], 'occurrence 1: a:', 'occurrence 1: b:', 'occurrence 3: a:')

    def test_xsd_targets(self):
        rules = [{'target': 'order.id', 'source': '"x"'}, {'target': 'order.date', 'source': '"y"'}, {'target': 'order.total', 'source': '"z"'}]
        for options in ({'nativeXmlOutput': True}, {'generatedXmlBinding': True, 'xmlSource': '<in/>'}):
            with self.subTest(options):
                fault = self.fault(rules, {}, targetSchemaText=XSD, **options)
                self.check(fault.errors, "order/id: 'x'", "order/date: 'y'", "order/total: 'z'")
                self.assertTrue(str(fault).startswith('Target schema validation failed: 3 errors\n1. '))
        self.assertEqual(len(self.fault(rules[:1], {}, targetSchemaText=XSD).errors), 3)

    def test_saved_test_cases(self):
        config = {'mappings': RULES, 'targetSchema': SCHEMA}
        result = run_cases(config, [{'name': 'all', 'input': DATA, 'expected': {}},
                                    {'name': 'later rule', 'input': DATA, 'expectedError': 'lines[3].qty'}])['results']
        self.assertIn('7 errors', result[0]['error'])
        self.assertTrue(result[1]['passed'])

    def test_map_and_test(self):
        client = TestClient(app)
        answer = client.post('/api/mapper/test', json={'inputJson': json.dumps(DATA), 'mappings': RULES, 'targetSchema': SCHEMA})
        self.assertEqual(answer.status_code, 400)
        self.check([f'{item["target"]}: {item["message"]}' for item in answer.json()['mappingErrors']], *FAILED)
        self.assertTrue(answer.json()['detail'].startswith('Mapping failed: 7 errors\n1. '))


class Stream(unittest.TestCase):
    def run_stream(self, folder, lines, **options):
        source, target = Path(folder, 'in.jsonl'), Path(folder, 'out.jsonl')
        source.write_text('\n'.join(lines))
        return execute_activity({'streamEnabled': True, 'streamInputFile': str(source), 'streamOutputFile': str(target),
                                 'mappings': [{'target': 'a', 'source': 'number(${input.a})'}, {'target': 'b', 'source': 'number(${input.b})'}], **options},
                                None, kind='mapper')

    def test_every_record(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError) as caught:
                self.run_stream(folder, ['{"a":1,"b":2}', '{"a":"x","b":"y"}', '{"a":1,}', '{"a":1,"b":"z"}'])
            errors = caught.exception.errors
            self.assertEqual(len(errors), 4, errors)
            for error, start in zip(errors, ('Stream record 2: a: ', 'Stream record 2: b: ', 'Line 3, column 7: ', 'Stream record 4: b: ')):
                self.assertTrue(error.startswith(start), errors)
            self.assertEqual([item.name for item in Path(folder).iterdir()], ['in.jsonl'])

    def test_one_error_and_success(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError) as caught:
                self.run_stream(folder, ['{"a":1,"b":2}', '{"a":1,"b":"y"}', '{"a":1,"b":2}'])
            self.assertRegex(str(caught.exception), r'\AStream record 2: b: [^\n]*\Z')
            result = self.run_stream(folder, ['{"a":1,"b":2}', '', '{"a":3,"b":4}'])
            self.assertEqual(result['output']['recordsWritten'], 2)
            with self.assertRaisesRegex(ValueError, 'count limit'):
                self.run_stream(folder, ['{"a":1,"b":2}'] * 3, streamMaxRecords=2)

    def test_record_contract(self):
        schema = {'type': 'object', 'properties': {'a': {'type': 'string'}, 'b': {'type': 'string'}}}
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError) as caught:
                self.run_stream(folder, ['{"a":1,"b":2}'], sourceSchema=schema)
            self.assertEqual(len(caught.exception.errors), 2)


def project():
    return Project.model_validate({'id': 'compose', 'name': 'Compose', 'active_task_id': 'main', 'resources': [], 'properties': {'local': []}, 'tasks': [{
        'id': 'main', 'name': 'Main', 'kind': 'starter',
        'activities': [{'id': 'start', 'type': 'start', 'name': 'Start'},
                       {'id': 'map', 'type': 'mapper', 'name': 'Map', 'config': {'mappings': RULES, 'targetSchema': SCHEMA}},
                       {'id': 'end', 'type': 'end', 'name': 'End'},
                       {'id': 'catch', 'type': 'catch', 'name': 'Catch', 'config': {'catchAll': True}}],
        'transitions': [{'id': 't1', 'source': 'start', 'target': 'map'}, {'id': 't2', 'source': 'map', 'target': 'end'},
                        {'id': 't3', 'source': 'catch', 'target': 'end'}]}]})


class EveryRuntime(unittest.IsolatedAsyncioTestCase):
    def errors(self, output):
        fault = output if 'details' in output else next(value for value in output.values() if isinstance(value, dict) and 'details' in value)
        return fault['details']['errors']

    async def test_run_debug_and_export(self):
        item = project()
        result = await WorkflowRuntime().run(item.tasks[0], DATA, {}, {}, project=item)
        self.assertEqual(result.status, 'completed', result.logs[-2:])
        expected = self.errors(result.output)
        self.assertEqual(len(expected), 7)
        manager = DebugManager(WorkflowRuntime())
        view = manager.start(item, 'main', DATA, {}, {}, [], 'local')
        while view['status'] not in ('completed', 'failed', 'stopped'):
            view = await manager.action(view['sessionId'], 'continue')
        self.assertEqual(self.errors(view['output']), expected)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            for path, content in engine_python_files(item.model_dump(mode='json'), {'local': []}).items():
                target = Path(folder) / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
            environment = {key: value for key, value in os.environ.items() if key != 'PYTHONPATH'}
            done = await asyncio.to_thread(subprocess.run, [sys.executable, 'run.py', '--task', 'main', '--input', json.dumps(DATA)], cwd=folder,
                                           env={**environment, 'PYTHONUTF8': '1'}, capture_output=True, text=True, encoding='utf-8', timeout=120)
        self.assertRegex(done.stdout, r'"errorCount": ?7', done.stderr[-800:])

    async def test_a_failed_job_logs_the_list(self):
        item = project()
        item.tasks[0].activities.pop()
        item.tasks[0].transitions.pop()
        result = await WorkflowRuntime().run(item.tasks[0], DATA, {}, {}, project=item)
        self.assertEqual(result.status, 'failed')
        self.assertTrue(any('Mapping failed: 7 errors\n1. order.total' in entry['message'] for entry in result.logs))


if __name__ == '__main__':
    unittest.main()
