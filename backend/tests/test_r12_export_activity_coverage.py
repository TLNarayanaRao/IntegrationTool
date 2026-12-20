"""R12: activity-by-activity and construct coverage of the Python engine export.

* ``ExportableActivityGuard`` fails when an activity type that Studio can save
  or run (model, runtime dispatch, palette, AI catalog) has no export rule, so
  a future activity cannot silently break ``.pympkg`` packaging.
* ``IsolatedActivityParity`` exports every supported activity *alone*, so the
  archive holds only the modules the linker chose for it, and runs it in the
  exported engine and in Studio Run. Status, fault type, code and message must
  agree; an under-linked module shows up as an import failure.
* ``ConstructParity`` runs Catch/Catch-All selection, scope fault handlers,
  activity retry and continue policies, HTTP faults from a local server,
  Python Invoke, the run-once Scheduler and loop accumulators through Run,
  Debug and the exported engine (``test_execution_parity_matrix.matrix``).
* ``ReadablePythonSource`` checks that the readable ``python_source_files``
  output compiles (also on Python 3.11) and rebuilds exactly the same project.

Everything is offline: messaging uses memory brokers, JDBC uses SQLite and
network connectors point at closed 127.0.0.1 ports or a local HTTP server.
"""
from __future__ import annotations

import ast
import asyncio
import importlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import get_args

from app import raw_python
from app.models import ActivityKind, GroupDefinition, Project, SharedResource, TaskVariable
from app.runtime import WorkflowRuntime

from tests.test_execution_parity_matrix import (DURATION, act, chain, clean_environment, edge, export_files, isolated, matrix,
                                          normalize, properties_of, task, write_files)

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
SAMPLES = ROOT / 'frontend' / 'public' / 'samples'
PYTHON_311 = BACKEND / 'build' / '.venv311' / 'Scripts' / 'python.exe'
STRUCTURAL = {'start', 'end', 'catch'}


def runtime_activity_kinds() -> set[str]:
    """Every literal compared with ``activity.type`` in the Studio runtime."""
    tree = ast.parse((BACKEND / 'app' / 'runtime.py').read_text(encoding='utf-8'))
    kinds = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Compare) and isinstance(node.left, ast.Attribute) and node.left.attr == 'type'
                and isinstance(node.left.value, ast.Name) and node.left.value.id == 'activity'):
            for comparator in node.comparators:
                values = comparator.elts if isinstance(comparator, (ast.Tuple, ast.Set, ast.List)) else [comparator]
                kinds.update(value.value for value in values if isinstance(value, ast.Constant) and isinstance(value.value, str))
    return kinds


def runtime_basic_operations() -> set[str]:
    """Operations the runtime dispatches inside its ``activity.type == 'basic'`` branch."""
    tree = ast.parse((BACKEND / 'app' / 'runtime.py').read_text(encoding='utf-8'))
    operations = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.If) and isinstance(node.test, ast.Compare)
                and isinstance(node.test.left, ast.Attribute) and node.test.left.attr == 'type'
                and any(isinstance(value, ast.Constant) and value.value == 'basic' for value in node.test.comparators)):
            continue
        for inner in ast.walk(ast.Module(body=node.body, type_ignores=[])):
            if isinstance(inner, ast.Compare) and isinstance(inner.left, ast.Name) and inner.left.id == 'operation':
                for comparator in inner.comparators:
                    values = comparator.elts if isinstance(comparator, (ast.Tuple, ast.Set, ast.List)) else [comparator]
                    operations.update(value.value for value in values
                                      if isinstance(value, ast.Constant) and isinstance(value.value, str))
    return operations


def palette_activities() -> set[tuple[str, str]]:
    """(type, operation) pairs offered by the Studio palette."""
    path = ROOT / 'frontend' / 'src' / 'main.tsx'
    if not path.is_file():
        return set()
    source = path.read_text(encoding='utf-8')
    pairs = {(kind, operation) for kind, operation in re.findall(r'type:\s*"(\w+)",\s*operation:\s*"(\w*)"', source)}
    for block in re.finditer(r'items:\s*\[(.*?)\]\.map\(\s*\(\[operation, label, asset\]\)\s*=>\s*\(\{ type: "(\w+)"', source, re.S):
        pairs.update((block.group(2), operation) for operation in re.findall(r'\[\s*"(\w+)",', block.group(1)))
    return pairs


def catalog_activities() -> set[tuple[str, str]]:
    catalog = json.loads((BACKEND / 'app' / 'ai_activity_catalog.json').read_text(encoding='utf-8'))
    return {(item['type'], item.get('operation') or '') for item in catalog}


def single_activity_project(kind: str, operation: str) -> dict:
    activity = {'id': 'a', 'name': 'A', 'type': kind, 'config': {'operation': operation} if operation else {}}
    activities = [activity] if kind == 'start' else [{'id': 's', 'name': 'S', 'type': 'start', 'config': {}}, activity]
    return {'id': 'p', 'name': 'P', 'resources': [], 'tasks': [{
        'id': 't', 'name': 'T', 'kind': 'starter', 'groups': [], 'activities': activities,
        'transitions': [] if kind == 'start' else [{'id': 'e', 'source': 's', 'target': 'a'}]}]}


class ExportableActivityGuard(unittest.TestCase):
    """A new activity type must get an export rule in raw_python before it ships."""

    def test_every_activity_kind_studio_can_save_or_run_is_exportable(self):
        sources = {
            'model ActivityKind': {(kind, '') for kind in get_args(ActivityKind)},
            'runtime dispatch': {(kind, '') for kind in runtime_activity_kinds()},
            'Studio palette': palette_activities(),
            'AI activity catalog': catalog_activities(),
        }
        self.assertGreater(len(sources['runtime dispatch']), 30)
        self.assertGreater(len(sources['AI activity catalog']), 150)
        missing = {}
        for source, pairs in sources.items():
            for kind, operation in sorted(pairs):
                if raw_python._activity_capabilities(kind, operation) is None:
                    missing.setdefault(source, []).append(f'{kind}/{operation or "default"}')
        self.assertEqual(missing, {}, 'Add these activity types to raw_python (SUPPORTED and its capability registry)')

    def test_every_operation_offered_or_dispatched_is_an_advertised_export_operation(self):
        offered = {(kind, operation) for kind, operation in palette_activities() | catalog_activities()
                   if kind not in raw_python.STRUCTURAL}
        offered |= {('basic', operation) for operation in runtime_basic_operations()}
        self.assertGreater(len(runtime_basic_operations()), 60)
        self.assertEqual(sorted(offered - raw_python.SUPPORTED), [])

    def test_every_supported_activity_compiles_into_an_engine_archive(self):
        failures = {}
        for kind, operation in sorted(raw_python.SUPPORTED | {(kind, '') for kind in get_args(ActivityKind)}):
            try:
                files = raw_python.engine_python_files(single_activity_project(kind, operation), {'local': []})
            except Exception as error:  # noqa: BLE001 - report every activity at once
                failures[f'{kind}/{operation or "default"}'] = f'{type(error).__name__}: {error}'
                continue
            self.assertIn('application/engine/runtime.py', files)
        self.assertEqual(failures, {})

    def test_every_group_type_is_exportable(self):
        self.assertEqual(raw_python.SUPPORTED_GROUP_TYPES, set(get_args(GroupDefinition.model_fields['type'].annotation)))


class DataComposeAliasExport(unittest.TestCase):
    """Regression: "transform"/"ai_transform" DataCompose activities ran in Studio
    but the export refused them ('activity type "transform" is not supported')."""

    maxDiff = None

    def test_transform_and_ai_transform_run_alike_in_run_debug_and_the_engine(self):
        def build(_folder):
            activities = [act('start', 'start'),
                          act('t', 'transform', mappings=[{'target': 'total', 'source': '${input.a}', 'targetType': 'number',
                                                           'functions': ['number']}]),
                          act('ai', 'ai_transform', mappings=[{'target': 'name', 'source': '${input.name}',
                                                               'targetType': 'string', 'functions': ['upperCase']}]),
                          act('end', 'end', inputMappings={'t': '${activities.t.output.total}', 'ai': '${activities.ai.output.name}'})]
            return Project(id='alias', name='Alias', tasks=[task('main', activities, chain('start', 't', 'ai', 'end'))],
                           active_environment='local')

        ran, _effects = matrix(self, 'datacompose-alias', build, [('main', {'a': '2.5', 'name': 'zoë'})],
                               debug_modes=('continue', 'step_over'))
        self.assertEqual(ran[0]['output'], {'t': 2.5, 'ai': 'ZOË'})

    def test_the_package_route_builds_a_python_engine_archive_with_transform(self):
        from app.main import build_deployment_archive
        project = Project(id='alias', name='Alias', active_environment='local', tasks=[task('main', [
            act('start', 'start'), act('t', 'transform', mappings=[{'target': 'x', 'constant': 1, 'targetType': 'number'}]),
            act('end', 'end')], chain('start', 't', 'end'))])
        _data, name, _media, manifest = build_deployment_archive(project, 'on-prem', ['local'], None, 'python-engine', None)
        self.assertTrue(name.endswith('.pympkg'))
        self.assertEqual(manifest['taskInventory'][0]['activities'][1]['type'], 'transform')


# ----------------------------------------------------------------- isolated

MEMORY = {'mode': 'memory'}
CLOSED = {'host': '127.0.0.1', 'port': 9, 'timeout': 1}
ACTIVITY_RESOURCES = {
    'jdbc': ('jdbc', {'driver': 'sqlite', 'url': 'flows.sqlite'}),
    'kafka': ('kafka', MEMORY), 'jms': ('jms', MEMORY), 'ems': ('ems', MEMORY), 'pubsub': ('pubsub', MEMORY),
    'amqp': ('amqp', MEMORY),
    'http': ('http', {'baseUrl': 'http://127.0.0.1:9', **CLOSED}), 'rest': ('http', {'baseUrl': 'http://127.0.0.1:9', **CLOSED}),
    'soap': ('http', {'baseUrl': 'http://127.0.0.1:9', **CLOSED}),
    'ftp': ('ftp', CLOSED), 'sftp': ('sftp', CLOSED),
    'sap': ('sap', {'ashost': '127.0.0.1', 'sysnr': '00', 'client': '100'}),
    'snowflake': ('snowflake', {'account': 'offline', 'user': ''}),
}
BASIC_RESOURCES = {'email_send': ('smtp', CLOSED), 'email_receive': ('imap', CLOSED), 'ldap_search': ('ldap', CLOSED),
                   'ldap_modify': ('ldap', CLOSED), 'graphql_invoke': ('http', {'baseUrl': 'http://127.0.0.1:9'}),
                   'odata_query': ('http', {'baseUrl': 'http://127.0.0.1:9'})}
# Enough configuration for each connector to get past "missing field" checks
# into its adapter module (where an unlinked import would fail).
CONNECTOR_FIELDS = {'destination': 'orders', 'topic': 'orders', 'queue': 'orders', 'sql': 'select 1 as one',
                    'filePath': 'in.txt', 'path': 'in.txt', 'remotePath': '/x', 'timeout': 1, 'timeoutMs': 200,
                    'waitTime': 0.2, 'url': 'http://127.0.0.1:9/x', 'payload': 'hello', 'message': 'hello',
                    'tableName': 'T'}
# A third-party message lists a set in hash order; its type and code still match.
MESSAGE_ORDER_VARIES = {'snowflake'}

ISOLATED_RUNNER = r'''
import asyncio, importlib, json, os, sys
from pathlib import Path
folders = json.loads(sys.stdin.read())
results = []
for folder in folders:
    for name in [name for name in sys.modules if name == 'application' or name.startswith('application.')]:
        del sys.modules[name]
    sys.path.insert(0, folder)
    os.chdir(folder)
    task_id = Path(folder).name
    try:
        module = importlib.import_module('application.tasks.task_0_' + task_id)
        async def go():
            result = await asyncio.wait_for(module.run({}), 30)
            from application.main import RUNTIME
            await RUNTIME.drain_background()
            return result
        result = asyncio.run(go())
        error = (result.task_outputs.get(task_id) or {}).get('error') or {}
        results.append({'status': result.status, 'type': error.get('type'), 'code': error.get('code'),
                        'message': error.get('message'),
                        'errors': [entry.get('message') for entry in result.logs if entry.get('level') == 'ERROR']})
    except BaseException as error:
        import traceback
        results.append({'status': 'crashed', 'type': type(error).__name__, 'message': str(error),
                        'errors': [traceback.format_exc()[-2000:]]})
    sys.path.remove(folder)
print(json.dumps(results, default=str))
'''


def isolated_project(kind: str, operation: str) -> Project:
    config = {'operation': operation} if operation else {}
    resources = []
    spec = ACTIVITY_RESOURCES.get(kind) or (BASIC_RESOURCES.get(operation) if kind == 'basic' else None)
    if spec:
        resources.append(SharedResource(id='r', name='R', type=spec[0], config=dict(spec[1])))
        config['resourceId'] = 'r'
    if kind not in ('basic', 'call_task', 'throw', 'rethrow', 'mapper', 'transform', 'ai_transform', 'log'):
        config.update(CONNECTOR_FIELDS)
    task_id = f'{kind}__{operation or "default"}'
    return Project(id='isolated', name='Isolated', resources=resources, active_environment='local', tasks=[
        task(task_id, [act('start', 'start'), act('a', kind, **config), act('end', 'end')], chain('start', 'a', 'end'))])


class IsolatedActivityParity(unittest.TestCase):
    """Each activity exported alone runs like Studio Run: the linker bundled enough."""

    maxDiff = None

    def test_each_activity_exported_alone_matches_studio_run(self):
        pairs = sorted((kind, operation) for kind, operation in raw_python.SUPPORTED if kind not in STRUCTURAL)
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            studio, archives = {}, {}
            for kind, operation in pairs:
                project = isolated_project(kind, operation)
                task_id = project.tasks[0].id
                run_folder = root / 'run' / task_id
                run_folder.mkdir(parents=True)
                (run_folder / 'in.txt').write_text('hello', encoding='utf-8')
                with isolated(run_folder):
                    studio[task_id] = asyncio.run(self.studio_run(project))
                archives[task_id] = export_files(project)
            # The archive targets Python 3.11+: run it there too when the build venv exists.
            interpreters = [sys.executable] + ([str(PYTHON_311)] if PYTHON_311.is_file() else [])
            for number, interpreter in enumerate(interpreters):
                folders = []
                for task_id, files in archives.items():
                    folder = root / f'export-{number}' / task_id
                    folder.mkdir(parents=True)
                    (folder / 'in.txt').write_text('hello', encoding='utf-8')
                    write_files(folder, files)
                    folders.append(str(folder))
                completed = subprocess.run([interpreter, '-E', '-c', ISOLATED_RUNNER], input=json.dumps(folders),
                                           capture_output=True, text=True, encoding='utf-8', timeout=1800,
                                           env=clean_environment(root / f'export-{number}'))
                self.assertEqual(completed.returncode, 0, completed.stderr[-4000:])
                engine = json.loads(completed.stdout.strip().splitlines()[-1])
                self.assertEqual(len(engine), len(folders))
                for folder, exported in zip(folders, engine):
                    task_id = Path(folder).name
                    expected, actual = studio[task_id], exported
                    if task_id.split('__')[0] in MESSAGE_ORDER_VARIES:
                        expected = {key: expected[key] for key in ('status', 'type', 'code')}
                        actual = {key: actual.get(key) for key in ('status', 'type', 'code')}
                    with self.subTest(activity=task_id, interpreter=interpreter):
                        self.assertNotEqual(actual['status'], 'crashed', actual)
                        self.assertNotIn('No module named', json.dumps(actual))
                        self.assertEqual(self.reduce(actual, Path(folder)), self.reduce(expected, root / 'run' / task_id))

    @staticmethod
    def reduce(value, folder):
        return normalize(json.loads(DURATION.sub('', json.dumps(value, default=str))), folder)

    @staticmethod
    async def studio_run(project):
        runtime = WorkflowRuntime()
        definition = project.tasks[0]
        result = await asyncio.wait_for(runtime.run(definition, {}, {item.id: item for item in project.resources},
                                                    properties_of(project), project=project, environment='local'), 60)
        await runtime.drain_background()
        error = (result.task_outputs.get(definition.id) or {}).get('error') or {}
        return {'status': result.status, 'type': error.get('type'), 'code': error.get('code'), 'message': error.get('message'),
                'errors': [entry.get('message') for entry in result.logs if entry.get('level') == 'ERROR']}


# ---------------------------------------------------------------- constructs


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - http.server API
        if self.path.startswith('/ok'):
            body = json.dumps({'id': 7, 'price': '12.50', 'tags': ['a', 'ü']}).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
        else:
            body = b'{"error": "broken"}'
            self.send_response(503)
            self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


FLAKY = '''
def attempt(payload):
    with open("attempts.txt", "a", encoding="utf-8") as handle:
        handle.write("x")
    with open("attempts.txt", encoding="utf-8") as handle:
        count = len(handle.read())
    if count < 3:
        raise ValueError("attempt " + str(count))
    return {"attempts": count, "seen": payload}
'''


def constructs_project(port: int):
    def build(_folder):
        base = f'http://127.0.0.1:{port}'
        tasks = [
            # Scope fault handler continues after a typed fault; the error is visible after the group.
            task('scoped', [act('start', 'start'), act('boom', 'throw', message='scoped', errorType='TYPE_A', code='A1'),
                            act('after', 'basic', operation='empty'),
                            act('end', 'end', inputMappings={'after': '"reached"'})],
                 chain('start', 'boom', 'after', 'end'),
                 groups=[GroupDefinition(id='scope', type='scope', name='Scope', member_activity_ids=['boom'],
                                         config={'faultHandlers': [{'types': ['TYPE_A'], 'action': 'continue'}]})]),
            # A propagating handler hands the fault to the task: the code-specific Catch wins over Catch All.
            task('typed', [act('start', 'start'), act('boom', 'throw', message='typed', errorType='TYPE_B', code='C2'),
                           act('end', 'end'),
                           act('all', 'catch', catchAll=True), act('allEnd', 'end', inputMappings={'by': '"all"'}),
                           act('code', 'catch', errorCode='C2'),
                           act('codeEnd', 'end', inputMappings={'by': '"code"', 'type': '${context.error.type}'})],
                 chain('start', 'boom', 'end') + chain('all', 'allEnd') + chain('code', 'codeEnd'),
                 groups=[GroupDefinition(id='none', type='none', name='None', member_activity_ids=['boom'],
                                         config={'faultHandlers': [{'types': ['OTHER'], 'action': 'continue'},
                                                                   {'types': [], 'action': 'propagate'}]})]),
            # No specific Catch matches: Catch All handles it.
            task('catchall', [act('start', 'start'), act('boom', 'throw', message='other', errorType='TYPE_Z'),
                              act('end', 'end'), act('specific', 'catch', errorType='TYPE_A'),
                              act('specificEnd', 'end', inputMappings={'by': '"specific"'}),
                              act('all', 'catch'), act('allEnd', 'end', inputMappings={'by': '"all"', 'msg': '${context.error.message}'})],
                 chain('start', 'boom', 'end') + chain('specific', 'specificEnd') + chain('all', 'allEnd')),
            # Activity retry policy around a flaky Python Invoke (third attempt succeeds).
            task('retried', [act('start', 'start'),
                             act('flaky', 'python', operation='invoke', function='attempt', sourceCode=FLAKY,
                                 errorPolicy={'action': 'retry', 'retryCount': 3, 'retryDelay': 0}),
                             act('end', 'end', inputMappings={'result': '${activities.flaky.output.result}'})],
                 chain('start', 'flaky', 'end')),
            # Continue policy, then an error transition from an HTTP status fault (local server).
            task('http', [act('start', 'start'),
                          act('tolerated', 'throw', message='ignored', errorType='SOFT', errorPolicy={'action': 'continue'}),
                          act('ok', 'http', operation='request', method='GET', url=f'{base}/ok', timeout=5),
                          act('fail', 'http', operation='request', method='GET', url=f'{base}/fail', timeout=5),
                          act('end', 'end'),
                          act('failed', 'end', inputMappings={'type': '${context.error.type}', 'code': '${context.error.code}',
                                                              'ok': '${activities.ok.output}',
                                                              'tolerated': '${activities.tolerated.output.type}'})],
                 [edge('start', 'tolerated'), edge('tolerated', 'ok'), edge('ok', 'fail'), edge('fail', 'end'),
                  edge('fail', 'failed', 'error')]),
            # Conditions and otherwise routes; while and repeat loops; accumulated for each.
            task('loops', [act('start', 'start'),
                           act('w', 'basic', operation='assign', variable='i', inputMappings={'value': 'add(${vars.i}, 1)'}),
                           act('r', 'basic', operation='assign', variable='j', inputMappings={'value': 'add(${vars.j}, 2)'}),
                           act('each', 'basic', operation='assign', variable='total',
                               inputMappings={'value': 'add(${vars.total}, ${vars.item})'}),
                           act('big', 'end', inputMappings={'i': '${vars.i}', 'j': '${vars.j}', 'total': '${vars.total}',
                                                            'route': '"big"'}),
                           act('small', 'end', inputMappings={'i': '${vars.i}', 'j': '${vars.j}', 'total': '${vars.total}',
                                                              'route': '"small"'})],
                 [edge('start', 'w'), edge('w', 'r'), edge('r', 'each'),
                  edge('each', 'big', 'success_condition', '${vars.total} > 5'), edge('each', 'small', 'success_no_match')],
                 task_variables=[TaskVariable(name='i', data_type='integer', value=0),
                                 TaskVariable(name='j', data_type='integer', value=0),
                                 TaskVariable(name='total', data_type='integer', value=0)],
                 groups=[GroupDefinition(id='while', type='while', name='While', member_activity_ids=['w'],
                                         config={'condition': '${vars.i} < 3', 'maxIterations': 10}),
                         GroupDefinition(id='repeat', type='repeat', name='Repeat', member_activity_ids=['r'],
                                         config={'condition': '${vars.j} >= 4', 'maxIterations': 10}),
                         GroupDefinition(id='forEach', type='for_each', name='Each', member_activity_ids=['each'],
                                         config={'source': '${input.items}', 'currentElementName': 'item'})]),
            # The Scheduler starter runs once for a local run.
            task('timer', [act('timer', 'timer', scheduleMode='cron', cronExpression='0 0 * * *'),
                           act('end', 'end', inputMappings={'mode': '${activities.timer.output.triggerMode}'})],
                 chain('timer', 'end')),
        ]
        return Project(id='constructs', name='Constructs', tasks=tasks, active_environment='local')
    return build


CONSTRUCT_CASES = [('scoped', {}), ('typed', {}), ('catchall', {}), ('retried', {'n': 1}), ('http', {}),
                   ('loops', {'items': [1, 2, 3]}), ('loops', {'items': [1]}), ('timer', {})]


class ConstructParity(unittest.TestCase):
    maxDiff = None

    def test_catch_retry_routes_loops_and_scheduler_agree_in_every_path(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            ran, effects = matrix(self, 'constructs', constructs_project(server.server_address[1]), CONSTRUCT_CASES,
                                  debug_modes=('continue', 'step_over', 'breakpoints'))
        finally:
            server.shutdown()
            server.server_close()
        results = {f'{task_id}:{json.dumps(payload, sort_keys=True)}': item
                   for (task_id, payload), item in zip(CONSTRUCT_CASES, ran)}
        # Pin the answers so the paths cannot agree on a wrong one.
        self.assertEqual(results['scoped:{}']['output'], {'after': 'reached'})
        self.assertEqual(results['typed:{}']['output'], {'by': 'code', 'type': 'TYPE_B'})
        self.assertEqual(results['catchall:{}']['output'], {'by': 'all', 'msg': 'other'})
        # An End with a single "result" mapping returns that value itself.
        self.assertEqual(results['retried:{"n": 1}']['output'], {'attempts': 3, 'seen': {'n': 1}})
        self.assertEqual(effects['attempts.txt'], 'xxx')
        self.assertEqual(results['http:{}']['output'], {'type': 'HTTP_SERVER_ERROR', 'code': '503', 'tolerated': 'SOFT',
                                                        'ok': {'id': 7, 'price': '12.50', 'tags': ['a', 'ü']}})
        self.assertEqual(results['loops:{"items": [1, 2, 3]}']['output'], {'i': 3, 'j': 4, 'total': 6, 'route': 'big'})
        self.assertEqual(results['loops:{"items": [1]}']['output'], {'i': 3, 'j': 4, 'total': 1, 'route': 'small'})
        self.assertEqual(results['timer:{}']['output'], {'mode': 'local-run-once'})


# ------------------------------------------------------------ java bridge

class JavaBridgePreflight(unittest.TestCase):
    """Regression: ``run.py --check`` reported ready for EMS/JMS/SAP while the
    archive (Python only) had no MinaJavaBridge classes, so the first message
    failed at run time with "The Java bridge classes are missing"."""

    def check(self, bridge_home: Path | None):
        project = {'id': 'bridge', 'name': 'Bridge', 'resources': [
            {'id': 'ems', 'type': 'ems', 'name': 'EMS', 'config': {'serverUrl': 'tcp://127.0.0.1:9'}}], 'tasks': [{
                'id': 't', 'name': 'T', 'kind': 'starter', 'groups': [], 'transitions': [{'id': 'e', 'source': 's', 'target': 'a'}],
                'activities': [{'id': 's', 'name': 'S', 'type': 'start', 'config': {}},
                               {'id': 'a', 'name': 'A', 'type': 'ems', 'config': {'operation': 'send', 'resourceId': 'ems'}}]}]}
        files = raw_python.engine_python_files(project, {'local': []})
        script = ('import json\nfrom application.diagnostics import check_runtime\n'
                  'print(json.dumps([c for c in check_runtime("local")["checks"] if c["name"] == "MINA Java bridge classes"]))\n')
        with tempfile.TemporaryDirectory() as root:
            write_files(root, files)
            environment = clean_environment(Path(root))
            for key in ('MINA_JAVA_BRIDGE_HOME', 'FABRIC_JAVA_BRIDGE_HOME'):
                environment.pop(key, None)
            if bridge_home is not None:
                environment['MINA_JAVA_BRIDGE_HOME'] = str(bridge_home)
            done = subprocess.run([sys.executable, '-E', '-c', script], cwd=root, capture_output=True, text=True,
                                  encoding='utf-8', env=environment, timeout=120)
            self.assertEqual(done.returncode, 0, done.stderr[-3000:])
            return json.loads(done.stdout.strip().splitlines()[-1])

    def test_missing_bridge_classes_fail_the_preflight(self):
        with tempfile.TemporaryDirectory() as empty:
            checks = self.check(Path(empty))
        self.assertEqual(len(checks), 1)
        self.assertFalse(checks[0]['ok'])
        self.assertIn('MINA_JAVA_BRIDGE_HOME', checks[0]['install'])

    def test_provisioned_bridge_classes_pass_the_preflight(self):
        with tempfile.TemporaryDirectory() as home:
            target = Path(home, 'classes', 'com', 'mina', 'bridge')
            target.mkdir(parents=True)
            (target / 'MinaJavaBridge.class').write_bytes(b'\xca\xfe\xba\xbe')
            checks = self.check(Path(home))
        self.assertEqual([check['ok'] for check in checks], [True])

    def test_memory_messaging_needs_no_bridge(self):
        checks, _ = raw_python.raw_python_requirements({'tasks': [{'activities': [
            {'type': 'ems', 'config': {'operation': 'send', 'resourceId': 'm'}}]}],
            'resources': [{'id': 'm', 'type': 'ems', 'config': {'mode': 'memory'}}]})
        self.assertNotIn('Java vendor bridge', [check['name'] for check in checks])


# --------------------------------------------------------- readable source

ADVERSARIAL_KEYS = {
    'class': 1, 'lambda': [1, {'from': None}], '__debug__': True, 'ünï': 'x', 'ﬁle': 'ligature', 'file': 'plain',
    'a-b': 'dash', '1x': 'digit', 'snake_case': 'kept', 'HTTPStatus': 2, 'q"uote\'s': 'v\\n\n\t"\'', 'emoji😀': '😀',
    'big': 123456789012345678901234567890, 'tiny': 5e-324, 'nested': {'deep': [[{'x': [None, False, 0.1]}]]},
    '': 'empty key', 'None': 'None', 'print': 'builtin', '_private': 1, 'id': 'config id', 'name': 'config name',
    'position': 'config position', 'config': {'inner': 1}, 'Content-Type': 'application/json',
}


def adversarial_project() -> Project:
    activities = [
        {'id': 'start', 'name': 'Start', 'type': 'start', 'config': {}},
        {'id': 'a1', 'name': 'return', 'type': 'basic',
         'config': {'operation': 'assign', 'variable': 'v1', 'inputMappings': {'value': '${input}', 'order_id': '${input.id}'},
                    **ADVERSARIAL_KEYS}},
        {'id': 'a2', 'name': 'task', 'type': 'log', 'config': {'message': 'x', 'level': 'INFO'}},
        {'id': 'a3', 'name': '1st Step', 'type': 'basic', 'config': {'operation': 'empty'}},
        {'id': 'a4', 'name': 'ﬁle', 'type': 'basic', 'config': {'operation': 'empty'}},
        {'id': 'a5', 'name': 'file', 'type': 'basic', 'config': {'operation': 'empty'}},
        {'id': 'a6', 'name': 'No operation', 'type': 'basic', 'config': {}},
        {'id': 'a7', 'name': 'Blank operation', 'type': 'basic', 'config': {'operation': ''}},
        {'id': 'a8', 'name': 'Set Shared', 'type': 'basic', 'config': {'operation': 'set_shared_variable', 'name': 'sv',
                                                                       'inputMappings': {'value': '1'}}},
        {'id': 'end', 'name': 'End', 'type': 'end', 'config': {}},
    ]
    transitions = [
        {'id': 't1', 'source': 'start', 'target': 'a1', 'color': '#ff0000', 'label': 'go'},
        {'id': 't2', 'source': 'a1', 'target': 'a2', 'type': 'success_condition', 'condition': '${input.x} > 1'},
        {'id': 't3', 'source': 'a1', 'target': 'a3', 'type': 'success_no_match'},
        {'id': 't4', 'source': 'a2', 'target': 'a4', 'bw_xpath': {'class': 'x', 'expr': "a = 'b'"}},
        {'id': 't5', 'source': 'a3', 'target': 'a5', 'type': 'error'},
        {'id': 't6', 'source': 'a4', 'target': 'a6'}, {'id': 't7', 'source': 'a5', 'target': 'a6'},
        {'id': 't8', 'source': 'a6', 'target': 'a7'}, {'id': 't9', 'source': 'a7', 'target': 'a8'},
        {'id': 't10', 'source': 'a8', 'target': 'end'},
    ]
    return Project.model_validate({
        'id': 'adversarial', 'name': 'Adversarial "project"', 'description': 'line1\nline2 \\ end',
        'tasks': [{'id': 'task-1 ü', 'name': 'Task', 'kind': 'starter', 'description': "it's", 'package_path': 'A/B',
                   'input_schema': {'type': 'object', 'properties': {'order_id': {'type': 'string'}}},
                   'task_variables': [{'name': 'v1', 'value': {'class': 1}, 'data_type': 'object'}],
                   'activities': activities, 'transitions': transitions,
                   'groups': [{'id': 'g1', 'type': 'for_each', 'name': 'G', 'member_activity_ids': ['a4'],
                               'config': {'source': '${input.items}', 'class': 1}}]}],
        'resources': [{'id': 'r1', 'type': 'http', 'name': 'R', 'package_path': 'Connections',
                       'config': {'baseUrl': 'http://example.invalid', 'headers': {'Content-Type': 'a'}, **ADVERSARIAL_KEYS}}],
        'schemas': [{'id': 's1', 'name': 's.json', 'content': '{"a": 1}', 'source_path': 'x/s.json', 'sample': True}],
        'custom_functions': [{'id': 'f', 'name': 'f', 'parameters': ['a'], 'expression': 'concat($a, "\\"")'}],
        'shared_variables': [{'name': 'sv', 'value': {'lambda': 1}, 'data_type': 'object'}],
        'lookup_tables': {'codes': {'*': {'k-1': 'v', 'class': {'x': 1}}}},
        'properties': {'local': [{'key': 'a.b', 'value': 'v'}, {'key': 'j', 'value': {'class': [1]}, 'data_type': 'json'}]},
    })


class ReadablePythonSource(unittest.TestCase):
    """Regression: the readable ``python_source_files`` output failed for every
    sample (``Task() got an unexpected keyword argument 'package_path'``), raised
    SyntaxError for keys such as ``Content-Type`` or ``class``, renamed mapping
    targets (``order_id`` became ``orderId``), let a config ``name`` replace the
    activity name and dropped transition ids and ``bw_xpath``."""

    maxDiff = None

    def rebuild(self, project: Project) -> dict:
        from app.main import python_source_files
        files = python_source_files(project.model_dump(mode='json'))
        for name, body in files.items():
            if name.endswith('.py'):
                compile(body, name, 'exec')
        with tempfile.TemporaryDirectory() as root:
            write_files(root, files)
            if PYTHON_311.is_file():
                check = ('import ast, pathlib, sys\n'
                         'for path in pathlib.Path(sys.argv[1]).rglob("*.py"): ast.parse(path.read_bytes(), str(path))\n')
                done = subprocess.run([str(PYTHON_311), '-I', '-c', check, root], capture_output=True, text=True, timeout=120)
                self.assertEqual(done.returncode, 0, done.stderr[-2000:])
            sys.path.insert(0, root)
            try:
                for name in [name for name in sys.modules if name == 'application' or name.startswith('application.')]:
                    del sys.modules[name]
                return importlib.import_module('application.python.project').build_project().model_dump(mode='json')
            finally:
                sys.path.remove(root)
                for name in [name for name in sys.modules if name == 'application' or name.startswith('application.')]:
                    del sys.modules[name]

    def test_every_sample_project_rebuilds_exactly(self):
        checked = 0
        for path in sorted(SAMPLES.glob('*.json')):
            data = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(data, dict) or 'tasks' not in data or 'id' not in data:
                continue
            project = Project.model_validate(data)
            with self.subTest(sample=path.stem):
                self.assertEqual(self.rebuild(project), project.model_dump(mode='json'))
                checked += 1
        self.assertGreaterEqual(checked, 25)

    def test_unusual_keys_names_and_values_round_trip(self):
        project = adversarial_project()
        rebuilt = self.rebuild(project)
        self.assertEqual(rebuilt, project.model_dump(mode='json'))
        activities = {item['id']: item for item in rebuilt['tasks'][0]['activities']}
        self.assertEqual(activities['a8']['name'], 'Set Shared')
        self.assertEqual(activities['a8']['config']['name'], 'sv')
        self.assertIn('order_id', activities['a1']['config']['inputMappings'])
        self.assertNotIn('operation', activities['a6']['config'])
        self.assertEqual(activities['a7']['config']['operation'], '')


if __name__ == '__main__':
    unittest.main()
