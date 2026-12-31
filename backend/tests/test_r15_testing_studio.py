"""R15 Studio testing: record-a-run cases, volatile-field ignores, schema-generated cases, mock isolation."""
import asyncio
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

from app.models import Project
from app.mypyunit import check_case, run_case, validate_suite, without_paths
from app.mypyunit_studio import generate_cases, record_case, volatile_paths

SAMPLES = Path(__file__).resolve().parents[2] / 'frontend/public/samples'


def routing_project():
    return Project.model_validate_json((SAMPLES / 'mypyunit-order-routing.json').read_text(encoding='utf-8'))


def schema_project():
    schema = {'type': 'object', 'required': ['orderId', 'quantity'], 'additionalProperties': False,
              'properties': {'orderId': {'type': 'string', 'minLength': 3, 'maxLength': 12},
                             'quantity': {'type': 'integer', 'minimum': 1, 'maximum': 99},
                             'note': {'type': ['string', 'null'], 'maxLength': 20}}}
    return Project.model_validate({
        'id': 'r15-generate', 'name': 'R15 generate', 'active_environment': 'local',
        'properties': {'local': []},
        'tasks': [{'id': 'Check-Order', 'name': 'Check Order', 'kind': 'subtask', 'input_schema': schema,
                   'activities': [
                       {'id': 'Start', 'name': 'Start', 'type': 'start', 'config': {}},
                       {'id': 'Done', 'name': 'Done', 'type': 'end', 'config': {'inputMappings': {'result': '${last}'}}}],
                   'transitions': [{'id': 't1', 'source': 'Start', 'target': 'Done', 'type': 'success'}]}],
    })


class _Handler(BaseHTTPRequestHandler):
    calls = 0

    def do_GET(self):  # noqa: N802
        type(self).calls += 1
        body = json.dumps({'accepted': True, 'generatedAt': '2026-12-20T10:11:12Z',
                           'traceId': f'run-{type(self).calls}'}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class VolatileFieldTests(unittest.TestCase):
    def test_detects_timestamps_ids_and_generalises_arrays(self):
        value = {'id': 'SO-1', 'createdAt': 1, 'nested': {'when': '2026-01-02T03:04:05.123+01:00'},
                 'rows': [{'uuid': 'x', 'ref': '123e4567-e89b-12d3-a456-426614174000'}, {'uuid': 'y'}],
                 'orderId': 'SO-1', 'total': 5}
        self.assertEqual(volatile_paths(value), ['/createdAt', '/nested/when', '/rows/*/uuid', '/rows/*/ref'])
        self.assertEqual(volatile_paths({'a/b': {'timestamp': 1}}), ['/a~1b/timestamp'])
        self.assertEqual(volatile_paths([1, 'plain']), [])

    def test_without_paths_handles_wildcards_and_leaves_input_unchanged(self):
        value = {'a': 1, 'rows': [{'t': 1, 'k': 2}, {'t': 3, 'k': 4}], 'list': [1, 2]}
        original = deepcopy(value)
        self.assertEqual(without_paths(value, ['/rows/*/t', '/list/0', '/missing/x']),
                         {'a': 1, 'rows': [{'k': 2}, {'k': 4}], 'list': [None, 2]})
        self.assertEqual(value, original)
        self.assertIs(without_paths(value, []), value)

    def test_ignore_paths_validation_and_comparison(self):
        project = routing_project()
        base = {'task': 'Route-Order', 'input': {}, 'expected': {'accepted': True, 'at': 'x'}}
        self.assertEqual(validate_suite(project, {'cases': [{**base, 'ignorePaths': ['/at']}]})[0]['ignorePaths'], ['/at'])
        for bad in ('at', ['at'], ['/a~2'], ['/x'] * 101):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_suite(project, {'cases': [{**base, 'ignorePaths': bad}]})
        with self.assertRaises(ValueError):  # ignorePaths only applies to an exact expected output
            validate_suite(project, {'cases': [{'task': 'Route-Order', 'assertions': [{'path': '', 'exists': True}],
                                                'ignorePaths': ['/at']}]})
        observation = {'status': 'completed', 'output': {'accepted': True, 'at': 'y'}, 'coverage': [],
                       'blocked': [], 'probeFailures': [], 'assertionResults': {}}
        self.assertTrue(check_case({**base, 'ignorePaths': ['/at']}, observation)['passed'])
        failed = check_case(base, observation)
        self.assertEqual(failed['errors'], ['Output differs from expected: /at'])
        changed = {**observation, 'output': {'accepted': False, 'at': 'y'}}
        self.assertEqual(check_case({**base, 'ignorePaths': ['/at']}, changed)['errors'],
                         ['Output differs from expected (ignoring volatile fields): /accepted'])


class RecordCaseTests(unittest.TestCase):
    def test_recorded_fault_path_replays_offline_in_run_and_debug(self):
        project = routing_project()
        recorded = asyncio.run(record_case(project, 'Retry-Lookup', {'orderId': 'SO-7'}, 'local', {}, timeout=15))
        case = recorded['case']
        self.assertEqual(recorded['status'], 'completed')
        self.assertEqual(case['expected'], {'accepted': False})
        self.assertEqual(recorded['mocked'], [{'task': 'Retry-Lookup', 'activity': 'Lookup', 'calls': 2}])
        self.assertEqual([row['fault']['type'] for row in case['mocks'][0]['sequence']], ['HTTP_CONNECTIVITY'] * 2)
        self.assertIn({'task': 'Retry-Lookup', 'activity': 'Accepted', 'times': 0}, case['verify'])
        prepared = validate_suite(project, {'cases': [case]})[0]
        for mode in ('Run', 'Debug'):
            with self.subTest(mode=mode):
                result = check_case(prepared, asyncio.run(run_case(project, prepared, 'local', {}, mode, 10)))
                self.assertTrue(result['passed'], result['errors'])
                self.assertEqual(result['blocked'], [])

    def test_recorded_success_ignores_volatile_fields_and_replays_without_the_server(self):
        _Handler.calls = 0
        server = ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        project = routing_project()
        data = project.model_dump()
        task = next(item for item in data['tasks'] if item['id'] == 'Retry-Lookup')
        lookup = next(item for item in task['activities'] if item['id'] == 'Lookup')
        lookup['config']['url'] = f'http://127.0.0.1:{server.server_port}/order'
        project = Project.model_validate(data)
        try:
            recorded = asyncio.run(record_case(project, 'Retry-Lookup', {'orderId': 'SO-8'}, 'local', {},
                                               timeout=15, name='Happy path'))
        finally:
            server.shutdown()
            server.server_close()
        case = recorded['case']
        self.assertEqual(_Handler.calls, 1)
        self.assertEqual(case['name'], 'Happy path')
        self.assertEqual(len(case['mocks']), 1)
        self.assertIn('output', case['mocks'][0])
        self.assertTrue(any(path.endswith('generatedAt') for path in case['ignorePaths']), case['ignorePaths'])
        self.assertTrue(any(path.endswith('traceId') for path in case['ignorePaths']), case['ignorePaths'])
        # The server is gone: the replay can only pass through the recorded mock.
        prepared = validate_suite(project, {'cases': [case]})[0]
        for mode in ('Run', 'Debug'):
            with self.subTest(mode=mode):
                result = check_case(prepared, asyncio.run(run_case(project, prepared, 'local', {}, mode, 10)))
                self.assertTrue(result['passed'], result['errors'])
        self.assertEqual(_Handler.calls, 1)

    def test_record_rejects_listener_tasks_and_bad_input(self):
        project = routing_project()
        with self.assertRaises(ValueError):
            asyncio.run(record_case(project, 'Retry-Lookup', ['not', 'an', 'object'], 'local', {}))
        with self.assertRaises(ValueError):
            asyncio.run(record_case(project, 'Missing', {}, 'local', {}))


class GenerateCaseTests(unittest.TestCase):
    def test_generated_cases_cover_boundaries_nulls_and_rejections_and_pass(self):
        project = schema_project()
        report = generate_cases(project, 'Check-Order')
        names = [row['name'] for row in report['cases']]
        self.assertTrue(any(name.startswith('Generated - ') for name in names), names)
        self.assertTrue(any(name.startswith('Rejects - Missing required') for name in names), names)
        self.assertIn('Generated - Null value for note', names)
        self.assertIn('Rejects - Null value for orderId', names)
        self.assertIn('Rejects - Longer than maxLength for orderId', names)
        self.assertIn('Rejects - Longer than maxLength for note', names)
        upper = next(row for row in report['cases'] if row['name'] == 'Generated - Upper boundary')
        self.assertEqual(len(upper['input']['orderId']), 12)
        self.assertEqual(upper['input']['quantity'], 99)
        prepared = validate_suite(project, {'cases': report['cases']})
        for mode in ('Run', 'Debug'):
            for case in prepared:
                with self.subTest(mode=mode, case=case['name']):
                    result = check_case(case, asyncio.run(run_case(project, case, 'local', {}, mode, 10)))
                    self.assertTrue(result['passed'], result['errors'])

    def test_generation_requires_a_start_schema(self):
        with self.assertRaises(ValueError):
            generate_cases(routing_project(), 'Route-Order')


class RouteTests(unittest.TestCase):
    def test_routes_validate_requests(self):
        from fastapi.testclient import TestClient
        from app import main

        project = schema_project()
        with patch.object(main, 'get_project', return_value=project):
            client = TestClient(main.app)
            base = f'/api/projects/{project.id}/mypyunit'
            self.assertEqual(client.post(base + '/record', json={'taskId': 'Check-Order', 'input': {}}).status_code, 400)
            self.assertEqual(client.post(base + '/record', json={'taskId': 'Check-Order', 'confirmLive': True,
                                                                 'environment': 'nowhere'}).status_code, 400)
            self.assertEqual(client.post(base + '/record', json={'taskId': 'Check-Order', 'confirmLive': True,
                                                                 'timeoutSeconds': 0}).status_code, 400)
            recorded = client.post(base + '/record', json={'taskId': 'Check-Order', 'confirmLive': True,
                                                           'input': {'orderId': 'ABC', 'quantity': 2}})
            self.assertEqual(recorded.status_code, 200, recorded.text)
            self.assertEqual(recorded.json()['case']['expected'], {'orderId': 'ABC', 'quantity': 2})
            self.assertEqual(recorded.json()['case']['mocks'], [])
            generated = client.post(base + '/generate', json={'taskId': 'Check-Order'})
            self.assertEqual(generated.status_code, 200, generated.text)
            suite = {'cases': generated.json()['cases'] + [recorded.json()['case']]}
            ran = client.post(base, json={'suite': suite, 'modes': ['Run']}).json()
            self.assertTrue(ran['passed'], ran)
            self.assertEqual(client.post(base + '/generate', json={'taskId': 'Nope'}).status_code, 400)


class EngineModeTests(unittest.TestCase):
    """Recorded mocks and ignorePaths behave the same in the CI Engine Python (exported archive) mode."""

    def test_recorded_and_generated_cases_pass_in_run_debug_and_engine(self):
        import os
        import subprocess
        import sys
        import tempfile

        _Handler.calls = 0
        server = ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        data = routing_project().model_dump()
        task = next(item for item in data['tasks'] if item['id'] == 'Retry-Lookup')
        next(item for item in task['activities'] if item['id'] == 'Lookup')['config']['url'] = \
            f'http://127.0.0.1:{server.server_port}/order'
        project = Project.model_validate(data)
        try:
            recorded = asyncio.run(record_case(project, 'Retry-Lookup', {'orderId': 'SO-9'}, 'local', {}, timeout=15))
        finally:
            server.shutdown()
            server.server_close()
        failing = deepcopy(recorded['case'])
        failing['name'] = 'Changed business field fails'
        failing['expected']['body' if 'body' in failing['expected'] else 'accepted'] = 'different'
        suite = {'cases': [recorded['case'], failing]}
        script = Path(__file__).resolve().parents[2] / 'scripts/ci/test-project.py'
        with tempfile.TemporaryDirectory(prefix='mina-r15-') as directory:
            project_file = Path(directory) / 'project.json'
            suite_file = Path(directory) / 'suite.json'
            project_file.write_text(project.model_dump_json(), encoding='utf-8')
            suite_file.write_text(json.dumps(suite), encoding='utf-8')
            report = Path(directory) / 'report.json'
            completed = subprocess.run(
                [sys.executable, str(script), str(project_file), str(suite_file), '--mock-only', '--report', str(report)],
                capture_output=True, text=True, encoding='utf-8', timeout=240, check=False,
                env={**os.environ, 'PYTHONUTF8': '1'})
            rows = json.loads(report.read_text(encoding='utf-8'))['results']
        self.assertEqual(completed.returncode, 1, completed.stdout + completed.stderr)  # the altered case must fail
        self.assertEqual({row['mode'] for row in rows}, {'Run', 'Debug', 'Engine Python'})
        for row in rows:
            with self.subTest(case=row['case'], mode=row['mode']):
                self.assertEqual(row['passed'], row['case'] == 1, row['errors'])
        self.assertEqual(_Handler.calls, 1)


class MockIsolationTests(unittest.TestCase):
    """Mocks saved with a project must never change Run, Debug, packaging or the exported engine."""

    def project_with_suite(self):
        data = routing_project().model_dump()
        data['test_suites'] = {'Leak check': {'cases': [{
            'task': 'Route-Order', 'input': {}, 'expected': {'accepted': 'MOCK_LEAK_MARKER'},
            'ignorePaths': ['/accepted'],
            'mocks': [{'task': 'Route-Order', 'activity': 'Lookup', 'output': {'accepted': 'MOCK_LEAK_MARKER'}}]}]}}
        return Project.model_validate(data)

    def test_mocked_suite_passes_but_normal_run_and_debug_use_real_activities(self):
        from app.debugger import DebugManager
        from app.runtime import WorkflowRuntime

        project = self.project_with_suite()
        suite = project.test_suites['Leak check']
        prepared = validate_suite(project, suite)[0]
        observation = asyncio.run(run_case(project, prepared, 'local', {}, 'Run', 10))
        self.assertEqual(observation['output'], {'accepted': 'MOCK_LEAK_MARKER'})
        self.assertNotIn('execute', vars(WorkflowRuntime()))
        task = next(item for item in project.tasks if item.id == 'Route-Order')
        result = asyncio.run(WorkflowRuntime().run(task, {}, {}, {}, project=project, environment='local'))
        self.assertEqual(result.output, {'accepted': True})

        async def debug():
            manager = DebugManager(WorkflowRuntime(), step_into_calls=False)
            session = manager.start(project, task.id, {}, {}, {}, [], 'local', pause_on_error=False, capture_trace=False)
            try:
                view = await manager.action(session['sessionId'], 'continue')
                return view.get('output')
            finally:
                await manager.stop(session['sessionId'])

        self.assertEqual(asyncio.run(debug()), {'accepted': True})

    def test_packages_and_exported_engine_exclude_suites_and_mocks(self):
        from app.main import deployment_package_files
        from app.raw_python import engine_python_files

        project = self.project_with_suite()
        for files in (deployment_package_files(project, 'on-prem', 'local', set()),
                      engine_python_files(project.model_dump(), {'local': []})):
            for name, data in files.items():
                with self.subTest(name=name):
                    self.assertNotIn(b'MOCK_LEAK_MARKER', data)
                    self.assertNotIn(b'Leak check', data)


if __name__ == '__main__':
    unittest.main()
