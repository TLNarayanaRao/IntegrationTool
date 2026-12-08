import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from uuid import uuid4

import httpx

from app.debugger import DebugManager
from app.models import Project
from app.raw_python import engine_python_files, raw_python_files
from app.runtime import WorkflowRuntime


def activity(activity_id, kind='basic', **config):
    return {'id': activity_id, 'name': activity_id, 'type': kind, 'config': config}


def task(name, activities, *, edges=None, groups=()):
    if edges is None:
        edges = list(zip(activities, activities[1:]))
        edges = [(source['id'], target['id']) for source, target in edges]
    return {'id': name, 'name': name, 'kind': 'subtask', 'activities': activities, 'groups': list(groups),
            'task_variables': [{'name': 'owner', 'data_type': 'string', 'value': f'{name}-initial'}],
            'transitions': [{'id': f'{name}-{index}', 'source': source, 'target': target}
                            for index, (source, target) in enumerate(edges)]}


def concurrent_project():
    def parent(name):
        def call(side):
            return activity(f'Call-{side}', 'call_task', taskId='Child', inputMappings={
                'payload.branch': json.dumps(side), 'payload.marker': '${input.marker}',
                'payload.groups': '${input.groups}', 'payload.readKey': '${input.readKey}',
            })

        return task(name, [
            activity('Start', 'start'),
            activity('Set-Parent', operation='assign', variable='owner', value='${input.marker}'),
            activity('Set-Job', operation='set_shared_variable', name='owner', scope='job', value='${input.marker}'),
            activity('Set-Application', operation='set_shared_variable', scope='application',
                     name='${input.writeKey}', value='${input.marker}'),
            activity('Wait-For-Other-Job', operation='sleep', duration=175, unit='milliseconds'),
            call('Left'), call('Right'),
            activity('Read-Left', operation='get_shared_variable', name='Left', scope='job'),
            activity('Read-Right', operation='get_shared_variable', name='Right', scope='job'),
            activity('Parent-End', 'end', inputMappings={
                'parent': '${vars.owner}', 'left': '${Call-Left}', 'right': '${Call-Right}',
                'writeKey': '${activities.Start.output.writeKey}',
                'leftJob': '${Read-Left.value}', 'rightJob': '${Read-Right.value}',
            }),
        ], edges=[('Start', 'Set-Parent'), ('Set-Parent', 'Set-Job'),
                  ('Set-Job', 'Set-Application'), ('Set-Application', 'Wait-For-Other-Job'),
                  ('Wait-For-Other-Job', 'Call-Left'), ('Wait-For-Other-Job', 'Call-Right'),
                  ('Call-Left', 'Read-Left'), ('Call-Right', 'Read-Left'),
                  ('Read-Left', 'Read-Right'), ('Read-Right', 'Parent-End')])

    child = task('Child', [
        activity('Start', 'start'),
        activity('Read-Initial', operation='get_process_variable', variable='owner'),
        activity('Set-Child', operation='assign', variable='owner', value='${input.branch}'),
        activity('Read-Job', operation='get_shared_variable', name='owner', scope='job'),
        activity('Read-Application', operation='get_shared_variable', scope='application', name='${input.readKey}'),
        activity('Write-Child-Job', operation='set_shared_variable', scope='job', name='${input.branch}', value='${input.marker}'),
        activity('Yield-In-Loop', operation='sleep', duration=20, unit='milliseconds'),
        activity('Capture-Cell', operation='assign', variable='cell', inputMappings={
            'value.item': 'current()', 'value.position': 'position()', 'value.parent': '..',
            'value.local': '${vars.owner}', 'value.output': '${Set-Child.value}',
        }),
        activity('Collect-Row', operation='assign', variable='row', value='${vars.cells}'),
        activity('Child-End', 'end', inputMappings={
            'initial': '${Read-Initial.value}', 'job': '${Read-Job.value}', 'application': '${Read-Application.value}',
            'rows': '${vars.rows}', 'outsideLoop': 'coalesce(position(), "outside")',
        }),
    ], groups=[
        {'id': 'outer', 'name': 'Outer', 'type': 'for_each', 'member_activity_ids': ['Collect-Row'],
         'config': {'source': '${input.groups}', 'currentElementName': 'rowItems', 'accumulateOutput': True, 'accumulatorVariable': 'rows'}},
        {'id': 'inner', 'name': 'Inner', 'type': 'for_each', 'parent_group_id': 'outer',
         'member_activity_ids': ['Yield-In-Loop', 'Capture-Cell'],
         'config': {'source': '${vars.rowItems}', 'accumulateOutput': True, 'accumulatorVariable': 'cells'}},
    ])
    return {'id': 'concurrent-variable-scopes', 'name': 'Concurrent-Variable-Scopes',
            'resources': [], 'tasks': [parent('Job-A'), parent('Job-B'), child]}


def job_inputs():
    return {
        'Job-A': {'marker': 'alpha', 'writeKey': 'slot-A', 'readKey': 'slot-B', 'groups': [['a1', 'a2'], ['a3']]},
        'Job-B': {'marker': 'beta', 'writeKey': 'slot-B', 'readKey': 'slot-A', 'groups': [['b1'], ['b2', 'b3']]},
    }


def expected_jobs():
    expected = {}
    for name, payload in job_inputs().items():
        marker = payload['marker']
        result = {'parent': marker, 'leftJob': marker, 'rightJob': marker, 'writeKey': payload['writeKey']}
        for side in ('Left', 'Right'):
            rows = [{'name': 'row', 'value': [
                {'name': 'cell', 'value': {'item': item, 'position': index, 'parent': group, 'local': side, 'output': side}}
                for index, item in enumerate(group, 1)
            ]} for group in payload['groups']]
            result[side.lower()] = {'initial': 'Child-initial', 'job': marker,
                                    'application': 'beta' if marker == 'alpha' else 'alpha',
                                    'rows': rows, 'outsideLoop': 'outside'}
        expected[name] = result
    return expected


def spawn_project():
    return {'id': 'spawn-variable-scopes', 'name': 'Spawn-Variable-Scopes', 'resources': [], 'tasks': [
        task('Spawner', [
            activity('Start', 'start'),
            activity('Set-Private', operation='set_shared_variable', name='owner', scope='job', value='parent'),
            activity('Launch', 'call_task', taskId='Worker', spawn=True),
            activity('Read-Before', operation='get_shared_variable', name='answer', scope='application', default='pending'),
            activity('Wait', operation='sleep', duration=100, unit='milliseconds'),
            activity('Read-After', operation='get_shared_variable', name='answer', scope='application'),
            activity('Read-Parent', operation='get_shared_variable', name='owner', scope='job'),
            activity('End', 'end', inputMappings={'launch': '${Launch}', 'before': '${Read-Before.value}',
                                                'after': '${Read-After.value}', 'job': '${Read-Parent.value}'}),
        ]),
        task('Worker', [
            activity('Start', 'start'),
            activity('Read-Worker', operation='get_shared_variable', name='owner', scope='job', default='new job'),
            activity('Set-Worker', operation='set_shared_variable', name='owner', scope='job', value='child'),
            activity('Delay-Publication', operation='sleep', duration=20, unit='milliseconds'),
            activity('Publish', operation='set_shared_variable', name='answer', scope='application', value='${Read-Worker.value}'),
            activity('End', 'end'),
        ]),
    ]}


SPAWN_EXPECTED = {'launch': {'spawned': True, 'taskId': 'Worker'}, 'before': 'pending', 'after': 'new job', 'job': 'parent'}


def variable_sample():
    path = Path(__file__).parents[2] / 'frontend/public/samples/variable-scopes.json'
    return json.loads(path.read_text(encoding='utf-8'))


def expected_sample_jobs():
    cases = {
        'North': ('South', [('N-101', [('N-RED', 2), ('N-BLUE', 5)]), ('N-102', [('N-GREEN', 1)])]),
        'South': ('North', [('S-201', [('S-GOLD', 3)]), ('S-202', [('S-WHITE', 7), ('S-BLACK', 4)])]),
    }
    expected = {}
    for region, (peer, batches) in cases.items():
        result = {'initialTaskCode': f'{region}-initial', 'finalTaskCode': f'{region}-task',
                  'leftJobCode': f'{region}-job', 'rightJobCode': f'{region}-job'}
        for lane in ('Left', 'Right'):
            result[lane.lower()] = {
                'initialTaskCode': 'child-initial', 'finalTaskCode': lane, 'jobCode': f'{region}-job',
                'peerApplicationStatus': f'{peer}-ready',
                'batches': [{'batchId': batch_id, 'batchPosition': batch_pos, 'lines': [
                    {'batchId': batch_id, 'sku': sku, 'quantity': quantity, 'linePosition': line_pos,
                     'taskCode': lane, 'callActivityCode': lane}
                    for line_pos, (sku, quantity) in enumerate(items, 1)
                ]} for batch_pos, (batch_id, items) in enumerate(batches, 1)],
            }
        expected[f'job-{region.lower()}'] = result
    return expected


class ConcurrentVariableScopesTests(unittest.IsolatedAsyncioTestCase):
    async def test_installed_sample_runs_and_debugs_as_an_input_free_batch(self):
        from app.main import app

        project = variable_sample()
        project['id'] = f"{project['id']}-{uuid4().hex}"
        base = f"/api/projects/{project['id']}"
        expected = expected_sample_jobs()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://studio.test') as client:
            created = await client.post('/api/projects', json=project)
            self.assertEqual(created.status_code, 200, created.text)
            try:
                for mode in ('run', 'debug'):
                    with self.subTest(mode=mode):
                        response = await client.post(f'{base}/execution-batch', json={
                            'mode': mode, 'tasks': [{'task_id': task_id} for task_id in expected],
                        })
                        self.assertEqual(response.status_code, 202, response.text)
                        batch_url = f"{base}/execution-batch/{response.json()['id']}"
                        async with asyncio.timeout(10):
                            while (batch := (await client.get(batch_url)).json())['active']:
                                await asyncio.sleep(0.02)
                        self.assertEqual([row['status'] for row in batch['tasks']], ['completed', 'completed'], batch)
                        for task_id, result in expected.items():
                            view = (await client.get(batch_url, params={'task_id': task_id})).json()['view']
                            self.assertEqual(view['taskOutputs'][task_id]['output'], result)
                        await client.post(f'{base}/stop')
            finally:
                await client.delete(base)

    async def test_concurrent_run_and_debug_with_parallel_calls_and_nested_iterations(self):
        project = Project.model_validate(concurrent_project())
        for mode in ('run', 'debug'):
            with self.subTest(mode=mode):
                runtime = WorkflowRuntime()
                manager = DebugManager(runtime)
                inputs = job_inputs()
                if mode == 'run':
                    jobs = [runtime.run(task, inputs[task.id], project=project) for task in project.tasks[:2]]
                else:
                    ids = [manager.start(project, name, data, {}, {}, [])['sessionId'] for name, data in inputs.items()]
                    jobs = [manager.action(session, 'continue') for session in ids]
                returned = await asyncio.gather(*jobs)
                states = [result.model_dump() if mode == 'run' else result for result in returned]
                self.assertEqual([view['status'] for view in states], ['completed', 'completed'], [view['logs'][-8:] for view in states])
                self.assertEqual(dict(zip(inputs, (view['output'] for view in states))), expected_jobs())

    async def test_spawned_subtask_has_a_fresh_job_in_run_and_debug(self):
        project = Project.model_validate(spawn_project())
        for mode in ('run', 'debug'):
            with self.subTest(mode=mode):
                runtime = WorkflowRuntime()
                if mode == 'run':
                    result = (await runtime.run(project.tasks[0], {}, project=project)).model_dump()
                else:
                    manager = DebugManager(runtime)
                    session = manager.start(project, 'Spawner', {}, {}, {}, [])['sessionId']
                    result = await manager.action(session, 'continue')
                self.assertEqual(result['status'], 'completed', result['logs'][-8:])
                self.assertEqual(result['output'], SPAWN_EXPECTED)

    def assert_archive_jobs(self, project, inputs, expected):
        program = '''
import asyncio, json, sys
sys.path.insert(0, sys.argv[1])
from application.main import run_task

async def main():
    inputs = json.loads(sys.argv[2])
    values = await asyncio.gather(*(run_task(task, payload) for task, payload in inputs.items()))
    print(json.dumps(dict(zip(inputs, values))))

asyncio.run(main())
'''
        for compiler in (raw_python_files, engine_python_files):
            with self.subTest(archive=compiler.__name__), tempfile.TemporaryDirectory() as directory:
                archive = Path(directory) / 'application.pympkg'
                with zipfile.ZipFile(archive, 'w') as bundle:
                    for name, body in compiler(project, {'local': []}).items():
                        bundle.writestr(name, body)
                result = subprocess.run([sys.executable, '-c', program, str(archive), json.dumps(inputs)],
                                        cwd=directory, text=True, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), expected)

    def test_concurrent_jobs_in_both_standalone_python_archives(self):
        self.assert_archive_jobs(concurrent_project(), job_inputs(), expected_jobs())

    def test_installed_sample_in_both_standalone_python_archives(self):
        expected = expected_sample_jobs()
        self.assert_archive_jobs(variable_sample(), dict.fromkeys(expected, {}), expected)

    def test_spawned_subtask_in_both_standalone_python_archives(self):
        self.assert_archive_jobs(spawn_project(), {'Spawner': {}}, {'Spawner': SPAWN_EXPECTED})

    def test_finite_archive_launch_finishes_spawned_work_before_exit(self):
        project = spawn_project()
        parent, child = project['tasks']
        parent['activities'] = [node for node in parent['activities'] if node['id'] in ('Start', 'Launch', 'End')]
        parent['activities'][-1]['config']['inputMappings'] = {'launch': '${Launch}'}
        parent['transitions'] = [{'id': 'launch', 'source': 'Start', 'target': 'Launch'},
                                 {'id': 'end', 'source': 'Launch', 'target': 'End'}]
        child['activities'][-2] = activity('Publish', 'file', operation='write',
                                           path='spawned-result.txt', textContent='finished')
        for compiler, suffix in ((raw_python_files, 'pympkg'), (engine_python_files, 'pyifpkg')):
            with self.subTest(archive=suffix), tempfile.TemporaryDirectory() as directory:
                archive = Path(directory) / f'application.{suffix}'
                with zipfile.ZipFile(archive, 'w') as bundle:
                    for name, body in compiler(project, {'local': []}).items():
                        bundle.writestr(name, body)
                result = subprocess.run([sys.executable, str(archive), '--task', 'Spawner'],
                                        cwd=directory, text=True, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), {'launch': SPAWN_EXPECTED['launch']})
                self.assertEqual((Path(directory) / 'spawned-result.txt').read_text(encoding='utf-8'), 'finished')
