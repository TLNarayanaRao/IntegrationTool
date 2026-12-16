import asyncio
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import time
import unittest
from unittest.mock import AsyncMock, patch
from zipfile import ZipFile

from app.debugger import DebugManager
from app.http_transport import HTTPFault
from app.models import Activity, Project
from app.raw_python import engine_python_files
from app.retry_policy import RetryConfigurationError, RetryPlan, resolve_advanced_settings
from app.runtime import WorkflowRuntime


def node(identifier, kind, **config):
    return {'id': identifier, 'name': identifier, 'type': kind, 'config': config}


def edge(source, target, kind='success', condition=''):
    return {'id': f'{source}-{target}', 'source': source, 'target': target, 'type': kind, 'condition': condition}


def project_for(nodes, edges):
    return {'id': 'transition-qa', 'name': 'Transition-QA', 'resources': [], 'tasks': [
        {'id': 'main', 'name': 'Main', 'kind': 'subtask', 'activities': nodes, 'transitions': edges}]}


class TransitionRetryParity(unittest.TestCase):
    def setUp(self):
        self.exports = {}

    def archive_command(self, export, project, properties):
        key = (export, json.dumps(project, sort_keys=True), tuple(item['key'] for item in properties))
        if key in self.exports:
            return self.exports[key]
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        files = export(project, {'local': list(properties)})
        if export is engine_python_files:
            path = Path(folder.name) / 'workflow.pympkg'
            with ZipFile(path, 'w') as archive:
                for name, data in files.items():
                    archive.writestr(name, data)
            command = [str(path)]
        else:
            for name, data in files.items():
                path = Path(folder.name) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            command = ['-m', 'application.main']
        result = (command, folder.name)
        self.exports[key] = result
        return result

    def assert_runtime_modes(self, project, payload, expected, observe=lambda: None, properties=(),
                             exports=(engine_python_files,)):
        values = {item['key']: item['value'] for item in properties}
        async def exercise():
            model = Project.model_validate(project)
            runtime = WorkflowRuntime()
            result = await runtime.run(model.tasks[0], payload, project=model, properties=values)
            self.assertEqual((result.status, result.output), ('completed', expected), result.logs)
            observe()
            debugger = DebugManager(runtime)
            session = debugger.start(model, 'main', payload, {}, values, [], pause_on_error=False)['sessionId']
            view = await debugger.action(session, 'continue')
            self.assertEqual((view['status'], view['output']), ('completed', expected), view['logs'])
            observe()

        asyncio.run(exercise())
        for export in exports:
            with self.subTest(export=export.__name__):
                command, folder = self.archive_command(export, project, properties)
                completed = subprocess.run([sys.executable, *command, '--task', 'main', '--input', json.dumps(payload)],
                                           cwd=folder, capture_output=True, text=True, timeout=75)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertEqual(json.loads(completed.stdout), expected)
                observe()

    def test_any_item_composes_across_nested_collections(self):
        qty = '${input.request.orders.lines.qty}'
        predicate = f'any-item({qty} = 2) and (any-item({qty} = 4) or ${{input.allow}})'
        project = project_for([
            node('Start', 'start'), node('Yes', 'end', inputMappings={'matched': 'true'}),
            node('No', 'end', inputMappings={'matched': 'false'})], [
            edge('Start', 'Yes', 'success_condition', predicate), edge('Start', 'No', 'success_no_match')])
        for groups, allow, expected in [
            ([['2'], [], [4]], False, True), ([[2]], False, False),
            ([[2]], True, True), ([], True, False), ([[4]], True, False),
        ]:
            with self.subTest(groups=groups, allow=allow):
                orders = [{'lines': [{'qty': n} for n in row]} for row in groups]
                self.assert_runtime_modes(project, {'request': {'orders': orders}, 'allow': allow},
                                          {'matched': expected})

    def test_otherwise_and_plain_success_both_run_when_conditions_fail(self):
        with TemporaryDirectory() as folder:
            paths = {name: Path(folder) / f'{name}.txt' for name in ('Match', 'Otherwise', 'Audit')}
            nodes = [node('Start', 'start'), *[node(name, 'file', operation='write', path=str(path), content=name, overwrite=True)
                                              for name, path in paths.items()], node('End', 'end', inputMappings={'ok': 'true()'})]
            project = project_for(nodes, [edge('Start', 'Match', 'success_condition', '${input.match} = true'),
                                         edge('Start', 'Otherwise', 'success_no_match'), edge('Start', 'Audit'),
                                         *[edge(name, 'End') for name in paths]])

            def verify_files():
                self.assertEqual({name for name, path in paths.items() if path.exists()}, {expected_branch, 'Audit'})
                for path in paths.values():
                    path.unlink(missing_ok=True)

            for match, expected_branch in ((False, 'Otherwise'), (True, 'Match')):
                with self.subTest(match=match):
                    self.assert_runtime_modes(project, {'match': match}, {'ok': True}, verify_files)

    def test_http_retry_count_and_error_output_are_consistent(self):
        attempts = []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def do_GET(self):
                attempts.append(self.path)
                self.send_response(503 if self.path in ('/fail', '/busy') or len(attempts) < 3 else 200)
                if self.path == '/busy':
                    self.send_header('Retry-After', '30')
                    self.send_header('Content-Type', 'application/json')
                body = b'maintenance' if self.path == '/busy' else b''
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Connection', 'close')
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def log_message(self, *_args):
                pass

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                root = f'http://127.0.0.1:{server.server_port}'
                project = project_for([node('Start', 'start'), node('Request', 'http', operation='request',
                    method='GET', responseMode='response', url='${input.url}', advanced={'retryEnabled': '${input.enabled}',
                    'retryCount': '${input.count}', 'retryIntervalSeconds': 0}),
                    node('Success', 'end', inputMappings={'status': '${last.statusCode}'}),
                    node('Error', 'end', inputMappings={'activity': '${last.activityId}', 'fault': '${context.error.type}', 'message': '${vars.error.message}'})],
                    [edge('Start','Request'), edge('Request','Success'), edge('Request','Error','error')])
                failure = {'activity': 'Request', 'fault': 'HTTP_SERVER_ERROR', 'message': 'HTTP response status 503'}
                for path, enabled, count, expected_attempts, output in (
                    ('/flaky', True, 2, 3, {'status': 200}), ('/fail', False, 2, 1, failure), ('/fail', True, 0, 1, failure),
                    ('/fail', True, 2, 3, failure),
                ):
                    with self.subTest(path=path, enabled=enabled, count=count):
                        attempts.clear()
                        def verify_attempts():
                            self.assertEqual(attempts, [path] * expected_attempts)
                            attempts.clear()
                        self.assert_runtime_modes(project, {'url': root + path, 'enabled': enabled, 'count': count}, output, verify_attempts)

                request = project['tasks'][0]['activities'][1]['config']
                request['advanced'] = {'retryEnabled': True, 'retryCount': 2, 'retryIntervalSeconds': 0,
                                       'retryFaultTypes': '429, 503', 'retryMaxElapsedSeconds': 5}
                for path, expected_attempts, output in (
                    ('/flaky', 3, {'status': 200}), ('/busy', 1, failure),
                ):
                    self.assert_runtime_modes(project, {'url': root + path}, output, verify_attempts)

                # An inactive count must not try to resolve an absent property.
                request['advanced'] = {'retryEnabled': False, 'retryCount': '${properties.no.such.count}'}
                expected_attempts = 1
                path = '/fail'
                self.assert_runtime_modes(project, {'url': root + path}, failure, verify_attempts)
                project['tasks'][0]['groups'] = [{'id': 'group-retry', 'name': 'Group-Retry', 'type': 'repeat_on_error',
                    'member_activity_ids': ['Request'], 'config': {'retryCount': 4, 'retryIntervalSeconds': 0, 'stopCondition': 'false'}}]
                self.assert_runtime_modes(project, {'url': root + path}, failure, verify_attempts, exports=(engine_python_files,))
                project['tasks'][0].pop('groups')

                # Archives must carry inherited environment settings even when
                # there are no explicit expressions on the activity.
                request.pop('advanced')
                properties = [{'key': 'advanced.retryEnabled', 'data_type': 'boolean', 'value': True},
                              {'key': 'advanced.retryCount', 'data_type': 'integer', 'value': 2},
                              {'key': 'advanced.retryIntervalSeconds', 'data_type': 'integer', 'value': 0}]
                expected_attempts = 3
                path = '/flaky'
                self.assert_runtime_modes(project, {'url': root + path}, {'status': 200}, verify_attempts, properties)

                expected_attempts = 1
                path = '/busy'
                request['advanced'] = {'retryEnabled': True, 'retryCount': 2, 'retryIntervalSeconds': 0,
                                       'retryFaultTypes': '503', 'retryMaxElapsedSeconds': 5}
                for operation, scheme in (('sse_read', 'http'), ('websocket_exchange', 'ws')):
                    with self.subTest(operation=operation):
                        request['operation'] = operation
                        self.assert_runtime_modes(project, {'url': root.replace('http', scheme, 1) + path},
                                                  failure, verify_attempts)
            finally:
                server.shutdown()
                thread.join(timeout=5)

    def test_ems_actual_operation_names_enable_retry(self):
        async def exercise():
            runtime = WorkflowRuntime()
            for operation in ('queue_sender', 'topic_publisher'):
                activity = Activity(id='sender', name='Sender', type='ems', config={'operation': operation,
                                    'advanced': {'retryEnabled': True, 'retryCount': 2, 'retryIntervalSeconds': 0}})
                with patch.object(runtime, 'execute', AsyncMock(side_effect=[RuntimeError('temporary'), {'sent': True}])) as execute:
                    self.assertEqual(await runtime.execute_with_policy(activity, {'properties': {}, 'vars': {}, 'last': {}}), {'sent': True})
                    self.assertEqual(execute.await_count, 2)
        asyncio.run(exercise())
        with self.assertRaisesRegex(RetryConfigurationError, 'must resolve to true or false'):
            RetryPlan(True, {'retryEnabled': 'treu'}, {})

    def test_retry_after_and_opt_in_cloud_delivery(self):
        settings = {'retryEnabled': True, 'retryCount': 2, 'retryIntervalSeconds': 0,
                    'retryFaultTypes': ['429'], 'retryMaxIntervalSeconds': 10}
        retry = RetryPlan(True, settings, {})
        busy = HTTPFault('Too many requests', status=429, retry_after='3')
        self.assertEqual(retry.delay(0, busy, 0), 3)
        self.assertIsNone(retry.delay(0, HTTPFault('Service unavailable', status=503), 0))
        self.assertIsNone(retry.delay(0, HTTPFault('Too many requests', status=429, retry_after='11'), 0))
        waiting = HTTPFault('Too many requests', status=429, retry_after=formatdate(time() + 5, usegmt=True))
        self.assertGreater(retry.delay(0, waiting, 0), 0)
        self.assertEqual(RetryPlan(True, {**settings, 'retryRespectRetryAfter': False}, {}).delay(0, busy, 0), 0)
        properties = {'advanced.retryEnabled': True, 'advanced.retryCount': 2}
        self.assertEqual(resolve_advanced_settings({}, properties, True, {}, lambda value: value,
                                                   inherit_enabled=False)['retryEnabled'], False)
        enabled = resolve_advanced_settings({'retryEnabled': True}, properties, True, {}, lambda value: value,
                                            inherit_enabled=False)
        self.assertEqual(RetryPlan(True, enabled, {}).count, 2)
        throttled = RuntimeError('Service throttled the request')
        throttled.response = {'Error': {'Code': 'ThrottlingException'}, 'ResponseMetadata': {'HTTPStatusCode': 429}}
        self.assertEqual(retry.delay(0, throttled, 0), 0)
        cloud_retry = RetryPlan(True, {**settings, 'retryFaultTypes': 'ThrottlingException'}, {})
        self.assertEqual(cloud_retry.delay(0, throttled, 0), 0)
