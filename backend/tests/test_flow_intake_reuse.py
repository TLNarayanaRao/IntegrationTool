import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
import zipfile

from app import amqp, integration_libraries, main
from app.debugger import DebugManager
from app.flow_intake import CONTINUOUS_EVENT_OPERATIONS, HTTP_EVENT_OPERATIONS, event_available, timer_repeat
from app.models import Project, effective_event_activities
from app.raw_python import _starter_event, engine_python_files, raw_python_files
from app.runtime import WorkflowRuntime


ROOT = Path(__file__).resolve().parents[2]
ARCHIVES = {'direct': raw_python_files, 'engine': engine_python_files}


def task(identity, steps, kind='subtask'):
    return {'id': identity, 'name': identity, 'kind': kind,
            'activities': [{'id': name, 'name': name, 'type': activity, 'config': config}
                           for name, activity, config in steps],
            'transitions': [{'id': f'{source[0]}-{target[0]}', 'source': source[0], 'target': target[0]}
                            for source, target in zip(steps, steps[1:])]}


def execute_archive(compiler, project, *arguments, script=None):
    with tempfile.TemporaryDirectory() as folder:
        package = Path(folder, 'fixture.pympkg')
        with zipfile.ZipFile(package, 'w') as archive:
            for path, data in compiler(project.model_dump(), {'local': [item.model_dump() for item in project.properties['local']]}).items():
                archive.writestr(path, data)
        command = [sys.executable, str(package), *arguments]
        if script is not None:
            command = [sys.executable, '-c', 'import sys; sys.path.insert(0, sys.argv[1]);\n' + script, str(package)]
        env = {key: value for key, value in os.environ.items()
               if key not in ('PYTHONPATH', 'MINA_DEPLOYMENT_ID', 'MINA_ENABLED_STARTERS', 'MINA_SECRET_FILE', 'MINA_SECRET_VALUES')}
        return subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True, timeout=20)


class FlowIntakeReuseTests(unittest.TestCase):
    def test_starter_contract_and_sample_are_current(self):
        registry = json.loads((ROOT / 'frontend/src/starterOperations.json').read_text())
        self.assertEqual(registry, json.loads(json.dumps({'continuous': CONTINUOUS_EVENT_OPERATIONS, 'http': HTTP_EVENT_OPERATIONS})))
        self.assertFalse(event_available({'received': False, 'body': 'present'}))
        self.assertFalse(event_available({'count': 0, 'messages': [1]}))
        self.assertTrue(event_available({'messageId': 'payload-free-event'}))
        pairs = [('pubsub', 'pull', False), ('jms', 'wait_request', False), ('amqp', 'receive', True),
                 ('basic', 'sqs_receive', True), ('rest', 'receiver', True)]
        for kind, operation, expected in pairs:
            definition = task('entry', [('source', kind, {'operation': operation})], 'starter')
            saved = Project.model_validate({'id': 'classification', 'name': 'Classification', 'tasks': [definition]}).tasks[0]
            self.assertEqual(bool(effective_event_activities(saved.activities, saved.transitions)), expected)
            self.assertEqual(bool(_starter_event(definition)), expected)
        sample = Project.model_validate_json((ROOT / 'frontend/public/samples/amqp-reliable-consumer.json').read_bytes())
        cfg = sample.resources[0].config
        self.assertEqual((cfg['brokerType'], cfg['amqpVersion']), ('RabbitMQ', 'AMQP-0-9-1'))
        for profile, expected in [('local', False), ('production', True)]:
            properties = {prop.key: prop.value for prop in sample.properties[profile]}
            self.assertIs(WorkflowRuntime().resolve(cfg, {'properties': properties})['sslEnabled'], expected)
        self.assertEqual(sample.tasks[0].activities[0].config['acknowledgeMode'], 'Client')

    def test_environment_bound_false_timer_runs_once_in_studio_and_both_archives(self):
        timer = task('timer', [('schedule', 'timer', {'operation': 'schedule', 'scheduleMode': 'interval',
                      'runOnceOnLocalStart': True, 'repeatEnabled': '${properties.timer.repeat}', 'unit': 'seconds'}),
                     ('log', 'log', {'message': 'timer-reuse-marker'}), ('end', 'end', {})], 'starter')
        project = Project.model_validate({'id': 'timer-parity', 'name': 'Timer parity', 'tasks': [timer],
                                          'properties': {'local': [{'key': 'timer.repeat', 'value': ' false '}]}})

        async def studio():
            runtime = WorkflowRuntime()
            debug = DebugManager(runtime)
            item = project.tasks[0]
            with (patch.object(main, 'runtime', runtime), patch.object(main, 'debugger', debug),
                  patch.object(main, '_publish_runtime_state') as publish,
                  patch.object(main, '_record_execution', new_callable=AsyncMock) as record,
                  patch.object(main, 'append_project_logs'), patch.object(main, '_persist_debug_logs', new_callable=AsyncMock)):
                await asyncio.wait_for(main._continuous_event_loop(project, item, item.activities[0], 'local'), 3)
                self.assertEqual(record.await_count, 1)
                session = debug.start(project, item.id, {}, {}, {'timer.repeat': ' false '}, [])['sessionId']
                await asyncio.wait_for(main._continuous_event_loop(project, item, item.activities[0], 'local', session), 3)
                self.assertEqual(sum('timer-reuse-marker' in entry.get('message', '') for entry in debug.sessions[session]['logs']), 1)
                self.assertEqual(publish.call_count, 2)
                self.assertTrue(all(call.kwargs['status'] == 'completed' for call in publish.call_args_list))
                self.assertTrue(all(call.kwargs['endpoints'] == [] for call in publish.call_args_list))
                self.assertEqual(debug.sessions[session]['status'], 'completed')
                await debug.stop(session)
        asyncio.run(studio())
        for label, compiler in ARCHIVES.items():
            with self.subTest(label=label):
                result = execute_archive(compiler, project, '--environment', 'local')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr.count('timer-reuse-marker'), 1, result.stderr)
        self.assertEqual(timer_repeat({'repeatEnabled': ' YES ', 'interval': '2', 'unit': 'seconds'}), (True, 2.0))
        self.assertEqual(timer_repeat({'repeatEnabled': False, 'scheduleMode': 'cron'}), (True, 0.0))

    def test_rabbit_delivery_remains_owned_across_a_subtask_boundary(self):
        receive = ('get', 'amqp', {'operation': 'receive', 'acknowledgeMode': 'Client', 'resourceId': 'rabbit'})
        child = task('child', [('start', 'start', {}), receive, ('end', 'end', {})])
        parent = task('parent', [('start', 'start', {}), ('call', 'call_task', {'taskId': 'child'}),
                                ('confirm', 'confirm', {'inputMappings': {'ackId': '${last.ackId}'}}), ('end', 'end', {})])
        discard = task('discard', [('start', 'start', {}), ('call', 'call_task', {'taskId': 'child'}), ('end', 'end', {})])
        parallel = task('parallel', [('start', 'start', {}), receive, ('other', 'amqp', receive[2]), ('end', 'end', {})])
        parallel['transitions'] = [{'id': left + '-' + right, 'source': left, 'target': right} for left, right in
                                   [('start', 'get'), ('start', 'other'), ('get', 'end'), ('other', 'end')]]
        project = Project.model_validate({'id': 'rabbit-deliveries', 'name': 'Rabbit deliveries', 'tasks': [parent, child, discard, parallel],
            'resources': [{'id': 'rabbit', 'name': 'Rabbit', 'type': 'amqp', 'config': {'brokerType': 'RabbitMQ'}}]})
        actions = []

        def get(*_):
            def settle(): actions.append('confirm')
            settle.workflow_managed = True
            settle.release = lambda: actions.append('release')
            return {'messageId': 'delivery', 'body': 'order'}, settle

        async def studio():
            runtime = WorkflowRuntime()
            resources = {item.id: item for item in project.resources}
            with patch.object(amqp.amqp_adapter, 'get', side_effect=get):
                for identity, expected in [('parent', 'confirm'), ('discard', 'release')]:
                    result = await runtime.run(next(item for item in project.tasks if item.id == identity), {}, resources, project=project)
                    self.assertEqual(result.status, 'completed', result.logs)
                    self.assertEqual(actions[-1], expected)
                    self.assertFalse(runtime.acknowledgements)
                debug = DebugManager(runtime)
                session = debug.start(project, 'child', {}, resources, {}, ['end'])['sessionId']
                self.assertEqual((await debug.action(session, 'continue'))['status'], 'paused')
                self.assertEqual(len(runtime.acknowledgements), 1)
                await debug.stop(session)
                self.assertFalse(runtime.acknowledgements)
                self.assertEqual(actions, ['confirm', 'release', 'release'])
                result = await runtime.run(project.tasks[-1], {}, resources, project=project)
                self.assertEqual(result.status, 'completed', result.logs)
                self.assertEqual(actions[3:], ['release', 'release'])
                self.assertFalse(runtime.acknowledgements)
        asyncio.run(studio())
        for mode, compiler in ARCHIVES.items():
            with self.subTest(mode=mode):
                imported = 'native' if mode == 'direct' else 'engine'
                result = execute_archive(compiler, project, script=f'''
import asyncio
from application.main import run_task
from application.{imported} import amqp
actions = []
def get(*args):
    def callback(): actions.append('confirm')
    callback.workflow_managed = True
    callback.release = lambda: actions.append('release')
    return {{'messageId': 'delivery', 'body': 'order'}}, callback
amqp.amqp_adapter.get = get
async def run():
    await run_task('parent')
    await run_task('discard')
    await run_task('parallel')
asyncio.run(run())
assert actions == ['confirm', 'release', 'release', 'release'], actions
''')
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_library_ships_private_function_dependencies_and_reviews_tls_changes(self):
        module = task('compute', [('start', 'start', {}), ('end', 'end', {
            'inputMappings': {'value': 'custom:outer(${input.word})', 'literal': 'concat("custom:unused()", "")'}})])
        conn = {'id': 'rabbit', 'name': 'Rabbit', 'type': 'amqp', 'config': {'brokerType': 'RabbitMQ', 'sslEnabled': False}}
        author = Project.model_validate({'id': 'author', 'name': 'Author', 'tasks': [module], 'resources': [conn],
            'custom_functions': [{'id': 'outer', 'name': 'outer', 'parameters': ['word'], 'expression': 'custom:inner($word)'},
                                 {'id': 'inner', 'name': 'inner', 'parameters': ['word'], 'expression': 'upper-case($word)'},
                                 {'id': 'unused', 'name': 'unused', 'expression': '"unused"'}]})
        release = integration_libraries.publish(author, 'operations', 'Operations', '1.0.0', '', {'tasks': ['compute'], 'resources': ['rabbit']})
        release = integration_libraries.read_archive(integration_libraries.archive_bytes(release))
        self.assertEqual([item.name for item in release.custom_functions], ['inner', 'outer'])
        updated = release.model_copy(deep=True)
        updated.resources[0].config['sslEnabled'] = True
        self.assertIn('Rabbit has a changed resources contract.', integration_libraries.broken_exports(release, updated))
        pin = {'alias': 'operations', 'sha256': integration_libraries.digest(release), 'library': release.model_dump()}
        consumer = task('main', [('start', 'start', {}), ('call', 'call_task', {'taskId': 'mina-library-operations--compute'}), ('end', 'end', {})])
        project = Project.model_validate({'id': 'consumer', 'name': 'Consumer', 'libraries': [pin], 'tasks': [consumer],
            'custom_functions': [{'id': 'outer', 'name': 'outer', 'parameters': ['word'], 'expression': '"application override"'}]})
        self.assertEqual(len(project.custom_functions), 3)
        self.assertEqual(len(integration_libraries.studio_project(project)['custom_functions']), 1)
        runtime = WorkflowRuntime()
        result = asyncio.run(runtime.run(project.tasks[0], {'word': 'order'}, project=project))
        expected = {'value': 'ORDER', 'literal': 'custom:unused()'}
        self.assertEqual(result.output, expected, result.logs)
        for label, compiler in ARCHIVES.items():
            with self.subTest(label=label):
                packaged = execute_archive(compiler, project, '--task', 'main', '--input', '{"word":"order"}')
                self.assertEqual(packaged.returncode, 0, packaged.stderr)
                self.assertEqual(json.loads(packaged.stdout), expected)
