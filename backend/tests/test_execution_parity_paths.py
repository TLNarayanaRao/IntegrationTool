"""Differential tests: Run, Debug and the exported Python engine must agree.

The same project and payloads run through

* ``WorkflowRuntime.run`` (Studio Run, starters, listeners and jobs),
* ``DebugManager`` (Continue to the end with Pause on error off), and
* the exported engine in a clean interpreter (one subprocess for all cases),

and each path is compared on status, output, the activities executed, the
fault that escaped, and the side effects written (SQLite rows and files).
Every scenario runs in each path against its own folder so side effects can
be compared exactly.
"""
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app.debugger import DebugManager
from app.models import (Activity, EnvironmentProperty, GroupDefinition, Project, SharedResource, TaskDefinition,
                        TaskVariable, Transition)
from app.runtime import WorkflowRuntime

GROUP_SAMPLE = Path(__file__).resolve().parents[2] / 'frontend/public/samples/group-operations.json'


def act(identifier, kind, **config):
    return Activity(id=identifier, type=kind, name=identifier, config=config)


def chain(*ids, prefix=''):
    return [Transition(id=f'{prefix}{a}-{b}', source=a, target=b) for a, b in zip(ids, ids[1:])]


def edge(source, target, kind='success', condition=''):
    return Transition(id=f'{source}-{target}-{kind}', source=source, target=target, type=kind, condition=condition)


def assign(identifier, variable, value):
    return act(identifier, 'basic', operation='assign', variable=variable, inputMappings={'value': value})


def subtask(identifier, activities, transitions, **fields):
    return TaskDefinition(id=identifier, name=identifier, kind='subtask', activities=activities,
                          transitions=transitions, **fields)


def starter(identifier, activities, transitions, **fields):
    return TaskDefinition(id=identifier, name=identifier, kind='starter', activities=activities,
                          transitions=transitions, **fields)


def scenario_tasks(folder: Path):
    """Offline scenarios covering activity families, routing, calls and faults."""
    out = str(folder / 'out').replace('\\', '/')
    tasks = []
    # Variables, properties, mappings and Log.
    tasks.append(starter('linear', [
        act('start', 'start'), assign('setCount', 'count', '${input.n}'),
        act('note', 'log', inputMappings={'message': 'concat("n=", ${input.n})'}),
        act('end', 'end', inputMappings={'count': '${vars.count}', 'name': '${input.name}',
                                         'region': '${properties.app.region}', 'env': '${context.environment}'})],
        chain('start', 'setCount', 'note', 'end'),
        task_variables=[TaskVariable(name='count', data_type='integer', value=0)]))
    # Conditional / otherwise routes.
    tasks.append(starter('branching', [
        act('start', 'start'), act('big', 'end', inputMappings={'size': 'big'}),
        act('small', 'end', inputMappings={'size': 'small'})],
        [edge('start', 'big', 'success_condition', '${input.total} > 100'),
         edge('start', 'small', 'success_no_match')]))
    # Three-level Call Task chain with typed fault, Log-and-Rethrow and typed Catch.
    tasks.append(subtask('leaf', [
        act('start', 'start'),
        act('reject', 'throw', message='Order rejected', errorType='ORDER_REJECTED', code='E42',
            details={'reason': 'limit', 'limit': 100}),
        act('end', 'end', inputMappings={'total': '${input.total}', 'approvedBy': 'leaf'})],
        [edge('start', 'reject', 'success_condition', '${input.total} > 100'),
         edge('start', 'end', 'success_no_match'), edge('reject', 'end')]))
    tasks.append(subtask('level2', [
        act('start', 'start'), act('call', 'call_task', taskId='leaf', inputMappings={'total': '${input.total}'}),
        act('end', 'end', inputMappings={'leaf': '${activities.call.output}'}),
        act('catch', 'catch'), act('note', 'log', inputMappings={'message': 'concat("level 2 saw ", ${context.error.type})'}),
        act('rethrow', 'rethrow')],
        chain('start', 'call', 'end') + chain('catch', 'note', 'rethrow')))
    tasks.append(starter('calls', [
        act('start', 'start'), act('call', 'call_task', taskId='level2', inputMappings={'total': '${input.total}'}),
        act('end', 'end', inputMappings={'answer': '${activities.call.output}'}),
        act('rejected', 'catch', catchAll=False, errorType='ORDER_REJECTED'),
        act('rejectedEnd', 'end', inputMappings={'type': '${context.error.type}', 'code': '${context.error.code}',
                                                  'details': '${context.error.details}', 'message': '${context.error.message}'}),
        act('other', 'catch', catchAll=True), act('otherEnd', 'end', inputMappings={'type': '${context.error.type}'})],
        chain('start', 'call', 'end') + chain('rejected', 'rejectedEnd') + chain('other', 'otherEnd')))
    # Call Task error policy, output variable and a non-object Sub Task result.
    tasks.append(subtask('failingSub', [
        act('start', 'start'), act('fail', 'throw', message='sub failed', errorType='SUB_FAULT', code='S1'),
        act('end', 'end')], chain('start', 'fail', 'end')))
    tasks.append(subtask('listSub', [
        act('start', 'start'), act('item', 'basic', operation='empty'), act('end', 'end')],
        chain('start', 'item', 'end'),
        groups=[GroupDefinition(id='items', type='parallel_for_each', name='Items', member_activity_ids=['item'],
                                config={'source': '${input.items}', 'maxConcurrency': 1})]))
    tasks.append(starter('callPolicy', [
        act('start', 'start'),
        act('call', 'call_task', taskId='failingSub', outputName='callResult', errorPolicy={'action': 'continue'}),
        act('list', 'call_task', taskId='listSub', outputName='listResult', inputMappings={'items': '${input.items}'}),
        act('end', 'end', inputMappings={'type': '${activities.call.output.type}', 'saved': '${vars.callResult.type}',
                                         'list': '${activities.list.output}', 'listVar': '${vars.listResult}'})],
        chain('start', 'call', 'list', 'end')))
    # Call Task retry: the Sub Task runs again on each retry.
    tasks.append(subtask('countingSub', [
        act('start', 'start'), act('read', 'basic', operation='get_shared_variable', name='attempts', scope='job',
                                   default=0),
        act('bump', 'basic', operation='set_shared_variable', name='attempts',
            scope='job', inputMappings={'value': 'add(${last.value}, 1)'}),
        act('fail', 'throw', message='always'), act('end', 'end')], chain('start', 'read', 'bump', 'fail', 'end')))
    tasks.append(starter('callRetry', [
        act('start', 'start'),
        act('call', 'call_task', taskId='countingSub',
            errorPolicy={'action': 'retry', 'retryCount': 2, 'retryDelay': 0}),
        act('end', 'end'), act('catch', 'catch'),
        act('attempts', 'basic', operation='get_shared_variable', name='attempts', scope='job', default=0),
        act('caught', 'end', inputMappings={'type': '${context.error.type}', 'message': '${context.error.message}',
                                            'attempts': '${last.value}'})],
        chain('start', 'call', 'end') + chain('catch', 'attempts', 'caught')))
    # Parallel fork/join: branch variable writes are merged at the join.
    tasks.append(starter('parallelVars', [
        act('start', 'start'), assign('a', 'x', '1'), assign('b', 'y', '2'),
        act('join', 'basic', operation='empty'),
        act('end', 'end', inputMappings={'x': '${vars.x}', 'y': '${vars.y}'})],
        [edge('start', 'a'), edge('start', 'b'), edge('a', 'join'), edge('b', 'join'), edge('join', 'end')],
        task_variables=[TaskVariable(name='x', data_type='integer', value=0),
                        TaskVariable(name='y', data_type='integer', value=0)]))
    # Parallel branch fault handled once by the process Catch.
    tasks.append(starter('parallelFault', [
        act('start', 'start'), act('boom', 'throw', message='branch failed', errorType='BRANCH'),
        act('other', 'log', inputMappings={'message': '"other branch"'}),
        act('join', 'basic', operation='empty'), act('end', 'end', inputMappings={'done': 'true'}),
        act('catch', 'catch'), act('caught', 'end', inputMappings={'type': '${context.error.type}'})],
        [edge('start', 'boom'), edge('start', 'other'), edge('boom', 'join'), edge('other', 'join'),
         edge('join', 'end'), edge('catch', 'caught')]))
    # Uncaught throw and an error transition.
    tasks.append(starter('uncaught', [
        act('start', 'start'), act('boom', 'throw', message='no handler', errorType='NOPE', code='N1'),
        act('end', 'end')], chain('start', 'boom', 'end')))
    tasks.append(starter('errorEdge', [
        act('start', 'start'), act('boom', 'throw', message='routed', errorType='ROUTED'),
        act('end', 'end'), act('handled', 'end', inputMappings={'message': '${context.error.message}',
                                                                 'type': '${context.error.type}'})],
        [edge('start', 'boom'), edge('boom', 'end'), edge('boom', 'handled', 'error')]))
    # Activity error policy and retries on an ordinary activity.
    tasks.append(starter('activityPolicy', [
        act('start', 'start'),
        act('boom', 'throw', message='policy', errorType='POLICY', errorPolicy={'action': 'continue', 'outputVariable': 'err'}),
        act('end', 'end', inputMappings={'last': '${last.type}', 'var': '${vars.err.type}'})],
        chain('start', 'boom', 'end')))
    # Shared job variables visible to a synchronous Sub Task.
    tasks.append(subtask('jobReader', [
        act('start', 'start'),
        act('read', 'basic', operation='get_shared_variable', name='token', scope='job'),
        act('end', 'end', inputMappings={'token': '${last.value}'})], chain('start', 'read', 'end')))
    tasks.append(starter('jobVars', [
        act('start', 'start'),
        act('write', 'basic', operation='set_shared_variable', name='token', scope='job',
            inputMappings={'value': '${input.token}'}),
        act('call', 'call_task', taskId='jobReader'),
        act('end', 'end', inputMappings={'seen': '${last.token}'})], chain('start', 'write', 'call', 'end')))
    # Side effects: files and a JDBC transaction that commits or rolls back.
    tasks.append(starter('sideEffects', [
        act('start', 'start'),
        act('write', 'file', operation='write', createDirectories=True, overwrite=True,
            inputMappings={'filePath': f'concat("{out}/", ${{input.id}}, ".txt")', 'textContent': '${input.id}'}),
        act('insert', 'jdbc', operation='insert', resourceId='db', sql='insert into orders(id, total) values (?, ?)',
            parameters=['${input.id}', '${input.total}']),
        act('check', 'throw', message='too large', errorType='TOO_LARGE'),
        act('ok', 'basic', operation='empty'),
        act('end', 'end', inputMappings={'written': '${input.id}'}),
        act('catch', 'catch'), act('caught', 'end', inputMappings={'rolledBack': '${input.id}',
                                                                   'type': '${context.error.type}'})],
        [edge('start', 'write'), edge('write', 'insert'),
         edge('insert', 'check', 'success_condition', '${input.total} > 100'),
         edge('insert', 'ok', 'success_no_match'), edge('check', 'ok'), edge('ok', 'end'), edge('catch', 'caught')],
        groups=[GroupDefinition(id='tx', type='transaction_jdbc', name='Tx',
                                member_activity_ids=['insert', 'check', 'ok'], config={'resourceId': 'db'})]))
    return tasks


CASES = [
    ('linear', {'n': 3, 'name': 'alpha'}),
    ('branching', {'total': 250}), ('branching', {'total': 5}),
    ('calls', {'total': 5}), ('calls', {'total': 250}),
    ('callPolicy', {'items': [1, 2]}),
    ('callRetry', {}),
    ('parallelVars', {}),
    ('parallelFault', {}),
    ('uncaught', {}), ('errorEdge', {}),
    ('activityPolicy', {}),
    ('jobVars', {'token': 'abc'}),
    ('sideEffects', {'id': 'o1', 'total': 5}), ('sideEffects', {'id': 'o2', 'total': 500}),
]


def scenario_project(folder: Path) -> Project:
    folder.mkdir(parents=True, exist_ok=True)
    database = folder / 'parity.sqlite'
    connection = sqlite3.connect(database)
    connection.execute('create table if not exists orders (id text, total integer)')
    connection.commit()
    connection.close()
    return Project(id='execution-parity', name='Execution Parity', tasks=scenario_tasks(folder),
                   resources=[SharedResource(id='db', type='jdbc', name='DB',
                                             config={'driver': 'sqlite', 'url': str(database)})],
                   properties={'local': [EnvironmentProperty(key='app.region', value='emea')]},
                   active_environment='local')


def side_effects(folder: Path):
    connection = sqlite3.connect(folder / 'parity.sqlite')
    try:
        rows = connection.execute('select id, total from orders order by rowid').fetchall()
    finally:
        connection.close()
    files = sorted((path.name, path.read_text(encoding='utf-8')) for path in (folder / 'out').glob('*')) \
        if (folder / 'out').exists() else []
    return {'rows': [list(row) for row in rows], 'files': files}


def _plain(value):
    return json.loads(json.dumps(value, default=str))


def _executed(task_outputs, task_id):
    return sorted((task_outputs.get(task_id) or {}).get('activities', {}))


def _summary(status, output, task_outputs, task_id, error):
    return _plain({'status': status, 'output': output, 'executed': _executed(task_outputs, task_id),
                   'error': error if status != 'completed' else None})


def properties_of(project):
    return {item.key: item.value for item in project.properties.get(project.active_environment, [])}


async def run_path(project, task_id, payload, runtime=None):
    runtime = runtime or WorkflowRuntime()
    task = next(item for item in project.tasks if item.id == task_id)
    result = await runtime.run(task, json.loads(json.dumps(payload)), {item.id: item for item in project.resources},
                               properties_of(project), project=project, environment='local')
    error = (result.task_outputs.get(task_id) or {}).get('error', {}).get('message')
    return _summary(result.status, result.output, result.task_outputs, task_id, error)


async def debug_path(project, task_id, payload, manager=None):
    manager = manager or DebugManager(WorkflowRuntime())
    session = manager.start(project, task_id, json.loads(json.dumps(payload)),
                            {item.id: item for item in project.resources}, properties_of(project), [],
                            'local', pause_on_error=False, capture_trace=False)
    view = session
    for _ in range(10000):
        if view['status'] in ('completed', 'failed', 'stopped'):
            break
        view = await manager.action(session['sessionId'], 'continue')
    error = next((entry['message'] for entry in reversed(view['logs'])
                  if entry.get('level') == 'ERROR' and not entry.get('kind')), None)
    return _summary(view['status'], view['output'], view['taskOutputs'], task_id, error)


EXPORT_SCRIPT = r'''
import asyncio, importlib, importlib.abc, json, os, sys
from application.requirements import CHECKS
# Emulate a clean interpreter holding only the declared requirements: an
# undeclared third-party import made by application code is not found.
# (Packages may still import their own dependencies.)
ALLOWED = {module.split('.')[0] for check in CHECKS for module in check['modules']}
ROOT = os.path.abspath('application')
UNDECLARED = []
class RequirementGuard(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        top = name.split('.')[0]
        if top in sys.stdlib_module_names or top in ALLOWED or top == 'application' or top in sys.modules:
            return None
        frame = sys._getframe(1)
        while frame is not None and ('importlib' in frame.f_code.co_filename or frame.f_code.co_filename.startswith('<')):
            frame = frame.f_back
        if frame is not None and os.path.abspath(frame.f_code.co_filename).startswith(ROOT):
            UNDECLARED.append(f'{top} ({os.path.relpath(frame.f_code.co_filename, ROOT)})')
            raise ModuleNotFoundError(f'No module named {name!r} (not a declared requirement)', name=name)
        return None
sys.meta_path.insert(0, RequirementGuard())
from application.engine.json_exact import dumps_exact
cases, modules = json.loads(sys.stdin.read())
async def main():
    results = []
    for task_id, payload in cases:
        run = importlib.import_module(modules[task_id]).run
        result = await run(payload)
        error = (result.task_outputs.get(task_id) or {}).get('error', {}).get('message')
        results.append({'status': result.status, 'output': result.output, 'error': error,
                        'executed': sorted((result.task_outputs.get(task_id) or {}).get('activities', {}))})
    return results
results = asyncio.run(main())
print(dumps_exact({'results': results, 'undeclared': sorted(set(UNDECLARED))}, default=str))
'''


def export_files(project):
    from app.raw_python import engine_python_files
    profiles = {name: [item.model_dump(mode='json') for item in values] for name, values in project.properties.items()}
    return engine_python_files(project.model_dump(mode='json'), profiles or {'local': []})


def export_path(project, cases, files=None):
    """Run every case through the exported engine in one clean interpreter."""
    from app.raw_python import _identifier
    files = files or export_files(project)
    modules = {task.id: f'application.tasks.task_{index}_{_identifier(task.id)}'
               for index, task in enumerate(project.tasks)}
    with tempfile.TemporaryDirectory() as directory:
        for name, body in files.items():
            target = Path(directory, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
        environment = {key: value for key, value in os.environ.items() if not key.startswith('PYTHON')}
        completed = subprocess.run([sys.executable, '-E', '-c', EXPORT_SCRIPT], cwd=directory,
                                   input=json.dumps([cases, modules]), capture_output=True, text=True,
                                   timeout=300, env=environment)
    if completed.returncode:
        raise AssertionError(completed.stderr[-4000:])
    report = json.loads(completed.stdout.strip().splitlines()[-1])
    # Optional imports (OpenTelemetry, lxml's RELAX NG compact support) are
    # refused above; the results must still match Run.
    raw = report['results']
    return [_plain({'status': item['status'], 'output': item['output'], 'executed': item['executed'],
                    'error': item['error'] if item['status'] != 'completed' else None}) for item in raw]


def three_way(test, build, cases, observe=None):
    """Run cases through all three paths, each in its own folder, and compare."""
    with tempfile.TemporaryDirectory() as root:
        folders = {name: Path(root, name) for name in ('run', 'debug', 'export')}
        projects = {name: build(folder) for name, folder in folders.items()}
        runtime = WorkflowRuntime()
        manager = DebugManager(WorkflowRuntime())

        async def studio():
            ran, debugged = [], []
            for task_id, payload in cases:
                ran.append(await run_path(projects['run'], task_id, payload, runtime))
            for task_id, payload in cases:
                debugged.append(await debug_path(projects['debug'], task_id, payload, manager))
            for current in (runtime, manager.runtime):
                if current._detached_runs:
                    await asyncio.gather(*tuple(current._detached_runs))
            return ran, debugged

        ran, debugged = asyncio.run(studio())
        exported = export_path(projects['export'], cases)
        for (task_id, payload), run, debug, export in zip(cases, ran, debugged, exported):
            with test.subTest(task=task_id, payload=payload):
                test.assertEqual(debug, run, f'Debug differs from Run for {task_id}')
                test.assertEqual(export, run, f'Exported engine differs from Run for {task_id}')
        if observe:
            effects = {name: observe(folder) for name, folder in folders.items()}
            test.assertEqual(effects['debug'], effects['run'])
            test.assertEqual(effects['export'], effects['run'])
            test.effects = effects['run']
        return ran


class ExecutionPathParityTests(unittest.TestCase):
    maxDiff = None

    def test_activity_families_routes_calls_and_faults_agree_in_every_path(self):
        ran = three_way(self, scenario_project, CASES, side_effects)
        # The committed row survives; the rolled-back transaction leaves none. Files are not transactional.
        self.assertEqual(self.effects, {'rows': [['o1', 5]], 'files': [('o1.txt', 'o1'), ('o2.txt', 'o2')]})
        expected = dict(zip([f'{task}:{json.dumps(payload, sort_keys=True)}' for task, payload in CASES], ran))
        # Spot-check the agreed behavior so the paths cannot agree on a wrong answer.
        self.assertEqual(expected['linear:{"n": 3, "name": "alpha"}']['output'],
                         {'count': 3, 'name': 'alpha', 'region': 'emea', 'env': 'local'})
        self.assertEqual(expected['calls:{"total": 250}']['output'],
                         {'type': 'ORDER_REJECTED', 'code': 'E42', 'message': 'Order rejected',
                          'details': {'reason': 'limit', 'limit': 100}})
        self.assertEqual(expected['parallelVars:{}']['output'], {'x': 1, 'y': 2})
        self.assertEqual(expected['parallelFault:{}']['output'], {'type': 'BRANCH'})
        self.assertEqual(expected['uncaught:{}']['status'], 'failed')
        self.assertEqual(expected['uncaught:{}']['error'], 'no handler')
        # A retried Call Task re-runs the whole Sub Task (three attempts) in every path.
        self.assertEqual(expected['callRetry:{}']['output']['attempts'], 3)
        self.assertEqual(expected['callPolicy:{"items": [1, 2]}']['output'],
                         {'type': 'SUB_FAULT', 'saved': None, 'list': {'result': [1, 2]}, 'listVar': {'result': [1, 2]}})
        self.assertEqual(expected['jobVars:{"token": "abc"}']['output'], {'seen': 'abc'})
        self.assertEqual(expected['sideEffects:{"id": "o2", "total": 500}']['output'],
                         {'rolledBack': 'o2', 'type': 'TOO_LARGE'})

    def test_every_group_type_agrees_in_every_path(self):
        sample = json.loads(GROUP_SAMPLE.read_text(encoding='utf-8'))

        def build(folder):
            folder.mkdir(parents=True, exist_ok=True)
            return Project.model_validate(sample)

        project = Project.model_validate(sample)
        self.assertEqual(len({group.type for task in project.tasks for group in task.groups}), 15)
        three_way(self, build, [(task.id, {}) for task in project.tasks])


if __name__ == '__main__':
    unittest.main()
