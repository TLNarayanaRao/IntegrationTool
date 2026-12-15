import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from app.models import Project
from app.mypyunit import check_case, run_case, validate_suite
from app.raw_python import engine_python_files, raw_python_files
from app.transform_stream import execute_file


SAMPLES = Path(__file__).resolve().parents[2] / 'frontend/public/samples'


class MypyUnitAndStreamingTests(unittest.TestCase):
    def test_studio_route_runs_sample_and_rejects_unmocked_activity(self):
        from fastapi.testclient import TestClient
        from app import main

        project = Project.model_validate_json((SAMPLES / 'mypyunit-order-routing.json').read_text())
        suite = json.loads((SAMPLES / 'mypyunit-order-routing-suite.json').read_text())
        with patch.object(main, 'get_project', return_value=project):
            client = TestClient(main.app)
            url = f'/api/projects/{project.id}/mypyunit'
            response = client.post(url, json={'suite': suite})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()['passed'], response.text)
            self.assertEqual(len(response.json()['results']), 6)
            selected = client.post(url, json={'suite': suite, 'caseNumbers': [3], 'modes': ['Debug']}).json()
            self.assertTrue(selected['passed'])
            self.assertEqual([(row['case'], row['mode']) for row in selected['results']], [(3, 'Debug')])
            suite['cases'][2]['mocks'] = []
            result = client.post(url, json={'suite': suite, 'caseNumbers': [3]}).json()
            self.assertFalse(result['passed'])
            self.assertIn('Mock required for Retry-Lookup/Lookup', result['results'][0]['errors'])
            suite['cases'][0]['verify'][0]['activity'] = 'Unknown'
            self.assertEqual(client.post(url, json={'suite': suite}).status_code, 400)

    def test_mock_sequence_exhaustion_cannot_pass_using_error_route(self):
        project = Project.model_validate_json((SAMPLES / 'mypyunit-order-routing.json').read_text())
        suite = json.loads((SAMPLES / 'mypyunit-order-routing-suite.json').read_text())
        case = suite['cases'][2]
        case['mocks'][0]['sequence'].pop()
        case['assertions'] = []
        case['verify'] = []
        case['expected'] = {'accepted': False}
        observation = asyncio.run(run_case(project, case, 'local', {}, 'Run', 5))
        self.assertEqual(observation['status'], 'completed')
        self.assertEqual(observation['output'], {'accepted': False})
        result = check_case(case, observation)
        self.assertFalse(result['passed'])
        self.assertIn('Retry-Lookup/Lookup: mock sequence exhausted', result['errors'])
        case['mocks'][0]['repeatLast'] = True
        repeated = asyncio.run(run_case(project, case, 'local', {}, 'Run', 5))
        self.assertTrue(check_case(case, repeated)['passed'])

    def test_mock_only_blocks_jdbc_transaction_before_connecting(self):
        project = Project.model_validate({
            'id': 'transaction', 'name': 'Transaction',
            'resources': [{'id': 'db', 'name': 'Database', 'type': 'jdbc'}],
            'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'subtask',
                       'activities': [{'id': 's', 'name': 'Start', 'type': 'start'},
                                      {'id': 'query', 'name': 'Query', 'type': 'jdbc', 'config': {'resourceId': 'db'}},
                                      {'id': 'e', 'name': 'End', 'type': 'end'}],
                       'transitions': [{'id': 'a', 'source': 's', 'target': 'query'},
                                       {'id': 'b', 'source': 'query', 'target': 'e'}],
                       'groups': [{'id': 'tx', 'name': 'Transaction', 'type': 'transaction_jdbc',
                                   'member_activity_ids': ['query'], 'config': {'resourceId': 'db'}}]}],
        })
        case = {'task': 'main', 'expectedStatus': 'failed',
                'mocks': [{'task': 'main', 'activity': 'query', 'output': {}}]}
        with patch('app.runtime.jdbc_adapter.connect') as connect:
            for mode in ('Run', 'Debug'):
                observation = asyncio.run(run_case(project, case, 'local', {}, mode, 5))
                result = check_case(case, observation)
                self.assertFalse(result['passed'])
                self.assertIn('A JDBC transaction group requires live mode', result['errors'])
            connect.assert_not_called()

    def test_xml_input_uses_subtask_start_contract(self):
        schema = ('<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">'
                  '<xs:element name="order"><xs:complexType><xs:sequence>'
                  '<xs:element name="id" type="xs:int"/>'
                  '</xs:sequence></xs:complexType></xs:element></xs:schema>')
        project = Project.model_validate({
            'id': 'xml', 'name': 'XML',
            'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'subtask',
                       'activities': [{'id': 's', 'name': 'Start', 'type': 'start', 'config': {'interfaceSchemaText': schema}},
                                      {'id': 'e', 'name': 'End', 'type': 'end', 'config': {'inputMappings': {'result': '${last}'}}}],
                       'transitions': [{'id': 'a', 'source': 's', 'target': 'e'}]}],
        })
        case = {'task': 'main', 'inputFormat': 'xml', 'input': '<order><id>23</id></order>',
                'assertions': [{'path': '/order/id', 'equals': 23}]}
        prepared = validate_suite(project, {'cases': [case]})[0]
        self.assertEqual(prepared['input'], {'order': {'id': 23}})
        for mode in ('Run', 'Debug'):
            observation = asyncio.run(run_case(project, prepared, 'local', {}, mode, 5))
            self.assertTrue(check_case(prepared, observation)['passed'])
        with self.assertRaisesRegex(ValueError, 'failed Start schema validation'):
            validate_suite(project, {'cases': [{**case, 'input': '<invoice><id>23</id></invoice>'}]})

    def test_streaming_sample_in_run_debug_and_python_archives(self):
        project = Project.model_validate_json((SAMPLES / 'streaming-order-transformation.json').read_text())
        case = validate_suite(project, {'cases': [{'task': 'Transform-Orders', 'expected': {}}]})[0]
        with tempfile.TemporaryDirectory() as directory:
            # Use an absolute temporary location for Windows and Unix expansion code alike.
            project.tasks[0].activities[1].config['inputMappings']['value'] = 'concat(' + json.dumps(directory.replace('\\','/') + '/orders-') + ', uuid())'
            for mode in ('Run', 'Debug'):
                result = asyncio.run(run_case(project, case, 'local', {}, mode, 10, mock_only=False))
                self.assertEqual(result['status'], 'completed', result)
                self.assertEqual(json.loads(Path(result['output']['outputFile']).read_text()),
                                 [{'order': 'SO-101', 'amount': 12}, {'order': 'SO-102', 'amount': 43}])
            for format, compile_archive in (('direct', raw_python_files), ('engine', engine_python_files)):
                root = Path(directory) / format
                for entry, body in compile_archive(project.model_dump(), {'local': []}).items():
                    path = root / entry
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(body)
                process = subprocess.run([sys.executable, '-m', 'application.main', '--task', case['task'], '--input', '{}'],
                                         timeout=20, cwd=root, capture_output=True, text=True)
                self.assertEqual(process.returncode, 0, process.stderr)
                output = json.loads(process.stdout)
                self.assertEqual(json.loads(Path(output['outputFile']).read_text()),
                                 [{'order': 'SO-101', 'amount': 12}, {'order': 'SO-102', 'amount': 43}])

    def test_xml_stream_replay_and_failed_output_is_atomic(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.xml'
            target = Path(directory) / 'result.xml'
            source.write_text('<r xmlns:a="urn:a" xmlns:b="urn:b"><a:x><id>1</id></a:x><b:x><id>2</id></b:x></r>')
            config = {'streamInputFile': str(source), 'streamOutputFile': str(target), 'streamInputFormat': 'xml',
                      'streamRecordElement': '{urn:a}x', 'streamOutputFormat': 'xml', 'streamFreezeInput': True,
                      'streamOutputRoot': 'results', 'streamOutputRecord': 'row'}
            for _ in range(2):
                result = execute_file(config, lambda row: {'id': int(row['id'])})
                self.assertEqual(result['recordsWritten'], 1)
                self.assertEqual(ElementTree.parse(target).findtext('./row/id'), '1')
            previous = target.read_bytes()
            source.write_text('<!DOCTYPE r><r/>')
            with self.assertRaisesRegex(ValueError, 'DOCTYPE'):
                execute_file(config, lambda row: row)
            self.assertEqual(target.read_bytes(), previous)
