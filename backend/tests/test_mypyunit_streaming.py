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
    def test_resilience_trace_caps_attempts_and_omits_payloads(self):
        from app.mypyunit import Probes

        target = {'task': 'Route', 'activity': 'Lookup'}
        case = {'traceInvocations': True, 'mocks': [{**target, 'output': {'private': 'fixture'}}]}
        probes = Probes(case, mock_only=True)

        async def repeat():
            for _ in range(103):
                await probes.invoke(('Route', 'Lookup'), 'http', {}, None, None)

        asyncio.run(repeat())
        report = probes.observation('completed')
        self.assertEqual(report['coverage'][0]['times'], 103)
        self.assertEqual(len(report['trace']), 100)
        self.assertEqual(report['trace'][-1], {**target, 'attempt': 100, 'outcome': 'success'})
        self.assertNotIn('fixture', json.dumps(report))

    def test_studio_route_runs_sample_and_rejects_unmocked_activity(self):
        from fastapi.testclient import TestClient
        from app import main

        project = Project.model_validate_json((SAMPLES / 'mypyunit-order-routing.json').read_text())
        suite = json.loads((SAMPLES / 'mypyunit-order-routing-suite.json').read_text())
        with patch.object(main, 'get_project', return_value=project):
            client = TestClient(main.app)
            url = f'/api/projects/{project.id}/mypyunit'
            with patch('app.mypyunit.run_case') as execute:
                checked = client.post(url, json={'suite': suite, 'validateOnly': True})
                self.assertEqual(checked.status_code, 200, checked.text)
                self.assertEqual(checked.json()['validatedCases'], 3)
                self.assertEqual(checked.json()['results'], [])
                execute.assert_not_called()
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

    def test_rejection_and_invocation_order_in_studio_and_both_archives(self):
        from fastapi.testclient import TestClient
        from app import main

        path = SAMPLES / 'mypyunit-test-workbench.json'
        project = Project.model_validate_json(path.read_text())
        examples = {row['name']: row for row in json.loads((SAMPLES / 'mypyunit-test-workbench-suite.json').read_text())['cases']}
        xml = examples['Reject wrong XML root']
        order = examples['Verify caller and nested invocation order']
        suite = {'cases': [xml, examples['Reject nonnumeric order ID'], order,
                           {**order, 'verifyOrder': order['verifyOrder'][::-1]},
                           {**xml, 'input': '<order><id>23</id></order>'}]}
        with patch.object(main, 'get_project', return_value=project):
            client = TestClient(main.app)
            response = client.post(f'/api/projects/{project.id}/mypyunit', json={'suite': suite})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()['results']), 10)
        with tempfile.TemporaryDirectory() as directory:
            scratch = Path(directory)
            fixture = scratch / 'suite.json'
            fixture.write_text(json.dumps(suite), encoding='utf-8')
            report = scratch / 'report.json'
            junit = scratch / 'junit.xml'
            command = [sys.executable, str(SAMPLES.parents[2] / 'scripts/ci/test-project.py'), str(path), str(fixture)]
            validated = subprocess.run([*command, '--validate-only'], capture_output=True, text=True, timeout=20)
            self.assertEqual(validated.returncode, 0, validated.stderr)
            run = subprocess.run([*command, '--mock-only', '--report', str(report), '--junit', str(junit)],
                                 capture_output=True, text=True, timeout=90)
            self.assertEqual(run.returncode, 1, run.stderr)
            results = json.loads(report.read_text())['results']
            self.assertEqual(len(results), 20, run.stdout)
            self.assertEqual(ElementTree.parse(junit).getroot().attrib['failures'], '8')
        for row in results + response.json()['results']:
            case = row['case']
            self.assertEqual(row['passed'], case <= 3, row)
            if case in (1, 2, 5):
                self.assertEqual(row['coverage'], [])
                self.assertEqual(row['status'], 'input_accepted' if case == 5 else 'input_rejected')
            elif case == 3:
                self.assertEqual(row['order'], [{**item, 'attempt': 1} for item in order['verifyOrder']])
            elif case == 4:
                self.assertIn('Invocation order differed', row['errors'][0])

    def test_suite_rejects_invalid_invocation_order_rules(self):
        project = Project.model_validate_json((SAMPLES / 'mypyunit-order-routing.json').read_text())
        lookup = {'task': 'Route-Order', 'activity': 'Lookup'}
        case = {'task': 'Route-Order'}
        for invalid in ([lookup], [lookup, lookup], [lookup, {**lookup, 'attempt': 0}],
                        [lookup, {**lookup, 'activity': 'Missing'}]):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'verifyOrder'):
                validate_suite(project, {'cases': [{**case, 'verifyOrder': invalid}]})
        self.assertEqual(validate_suite(project, {'cases': [{**case, 'verify': [{**lookup, 'times': 1}]}]})[0]['verify'][0]['times'], 1)

    def test_saved_project_suites_in_source_and_ci(self):
        from fastapi.testclient import TestClient
        from app import main

        fixture = json.loads((SAMPLES / 'mypyunit-order-routing.json').read_text())
        suite = json.loads((SAMPLES / 'mypyunit-order-routing-suite.json').read_text())
        payload = {**fixture, 'test_suites': {'Order routing': suite}}
        project = Project.model_validate(payload)
        self.assertEqual(Project.model_validate_json(project.model_dump_json()).test_suites, payload['test_suites'])
        self.assertNotIn('test_suites', Project.model_validate(fixture).model_dump())
        with self.assertRaisesRegex(ValueError, 'suite names must be unique'):
            Project.model_validate({**payload, 'test_suites': {'Smoke': suite, 'smoke': suite}})

        with patch.object(main, 'get_project', return_value=project):
            client = TestClient(main.app)
            base = f'/api/projects/{project.id}'
            self.assertEqual(client.get(base + '/json').json()['test_suites'], payload['test_suites'])
            exported = client.get(base + '/export')
            self.assertEqual(exported.status_code, 200)
        deployed = main.deployment_package_files(project, 'on-prem', 'local')
        self.assertNotIn('test_suites', json.loads(deployed['application/project.json']))

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / 'design.mpackage'
            package.write_bytes(exported.content)
            folder = root / 'folder'
            folder.mkdir()
            files = {
                **{f'tasks/{index}.json': task for index, task in enumerate(payload['tasks'])},
                'packaging/packaging.json': payload.get('packaging', {}),
            }
            for relative, value in files.items():
                path = folder / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(value), encoding='utf-8')
            metadata = {key: value for key, value in payload.items() if key not in ('tasks', 'process', 'packaging')}
            metadata['layout'] = {'version': 1, 'tasks': [name for name in files if name.startswith('tasks/')],
                                  'packaging': 'packaging/packaging.json'}
            (folder / 'project.json').write_text(json.dumps(metadata), encoding='utf-8')
            command = [sys.executable, str(SAMPLES.parents[2] / 'scripts/ci/test-project.py')]
            validated = subprocess.run([*command, str(folder), '--project-suite', 'Order routing', '--validate-only'],
                                       capture_output=True, text=True, timeout=20)
            self.assertEqual(validated.returncode, 0, validated.stderr)
            self.assertIn('Validated 3', validated.stdout)
            report = root / 'results.json'
            result = subprocess.run([*command, str(package), '--project-suite', 'Order routing', '--case', '3',
                                     '--mock-only', '--report', str(report)], capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stderr)
            checks = json.loads(report.read_text())['results']
            self.assertEqual({row['mode'] for row in checks if row['passed']},
                             {'Run', 'Debug', 'Direct Python', 'Engine Python'})
            missing = subprocess.run([*command, str(folder), '--project-suite', 'missing', '--validate-only'],
                                     capture_output=True, text=True, timeout=20)
            self.assertEqual(missing.returncode, 1)
            self.assertIn('Available suites: Order routing', missing.stderr)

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
