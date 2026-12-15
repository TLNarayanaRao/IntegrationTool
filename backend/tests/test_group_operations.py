import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app.debugger import DebugManager
from app.models import Project, TaskVariable
from app.runtime import WorkflowRuntime
from app.raw_python import engine_python_files, raw_python_files


GROUP_SAMPLE = Path(__file__).resolve().parents[2] / 'frontend/public/samples/group-operations.json'


def project_for(kind, config=None, parallel_routes=False):
    body = ['first', 'second'] if parallel_routes else ['first']
    paths = [('start', entry) for entry in body] + [(entry, 'end') for entry in body]
    return Project(id='group-test', name='Group Test', tasks=[dict(
        id='main', name='Main', kind='subtask',
        activities=[dict(id='start', name='Start', type='start'),
                    *[dict(id=name, name=name, type='basic', config={'operation': 'empty'}) for name in body],
                    dict(id='end', name='End', type='end')],
        transitions=[dict(id=str(index), source=source, target=target) for index, (source, target) in enumerate(paths)],
        groups=[dict(id='group', name='Operations', type=kind, member_activity_ids=body, config=config or {})],
    )])


class GroupOperationsTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_and_populated_loops_fan_out_once_in_run_and_debug(self):
        project = group_exit_fanout_project()
        runtime = WorkflowRuntime()
        manager = DebugManager(runtime)
        for items in ([], [1, 2, 3]):
            with self.subTest(items=items):
                payload = {'items': items}
                rows = [{'name': 'item', 'value': value} for value in items]
                expected = {'a': rows, 'b': rows}
                result = await runtime.run(project.tasks[0], payload, project=project)
                self.assertEqual(result.status, 'completed', result.logs)
                self.assertEqual(result.output, expected)

                session = manager.start(project, 'main', payload, {}, {}, [], pause_on_error=False)
                view = await manager.action(session['sessionId'], 'continue')
                self.assertEqual(view['status'], 'completed', view['logs'])
                self.assertEqual(view['output'], expected)
                for logs, activity_key in ((result.logs, 'runtimeActivityId'), (view['logs'], 'activityId')):
                    visited = [row[activity_key] for row in logs if row['message'].startswith('Activity completed:')]
                    self.assertEqual([visited.count(key) for key in ('first', 'a', 'b', 'end')], [len(items), 1, 1, 1])

    async def test_debug_rolls_back_group_on_transition_evaluation_error(self):
        class InvalidConditionRuntime(WorkflowRuntime):
            def condition(self, expression, ctx):
                raise ValueError('invalid transition expression')

        runtime = InvalidConditionRuntime()
        project = project_for('critical_section', {'lockName': 'test-lock'})
        exit_edge = project.tasks[0].transitions[-1]
        exit_edge.type = 'success_condition'
        exit_edge.condition = 'invalid'
        manager = DebugManager(runtime)
        session = manager.start(project, 'main', {}, {}, {}, [], pause_on_error=False)
        view = await manager.action(session['sessionId'], 'continue')
        self.assertEqual(view['status'], 'failed')
        self.assertFalse(runtime.group_locks['test-lock'].locked())

    async def test_installed_sample_covers_all_groups_in_run_and_debug(self):
        project = Project.model_validate_json(GROUP_SAMPLE.read_text(encoding='utf-8'))
        resources = {resource.id: resource for resource in project.resources}
        runtime = WorkflowRuntime()
        manager = DebugManager(runtime)
        first = {'name': 'result', 'value': 'A-100'}
        second = {'name': 'result', 'value': 'B-200'}
        third = {'name': 'result', 'value': 'C-300'}
        orders = [
            {'id': 'A-100', 'line': ['Widget', 'Gasket']},
            {'id': 'B-200', 'line': ['Valve', 'Seal']},
            {'id': 'C-300', 'line': ['Filter']},
        ]
        expected = {
            'Scope': first, 'None': first, 'Critical-Section': {'name': 'result', 'value': orders},
            'JDBC-Transaction': [{'id': 'A-100'}], 'If': first, 'While-True': 3,
            'Repeat-Until-True': 3, 'Repeat-on-Error': 2, 'For-Each': [first, second, third],
            'Iterate': [{'name': 'result', 'value': batch} for batch in (orders[:2], orders[2:])],
            'Parallel-For-Each': [first, second, third], 'Pick-First': first, 'First-Successful': second,
            'Scatter-Gather': [first, second], 'Background-Scope': orders,
        }
        self.assertCountEqual([task.id for task in project.tasks], expected)
        self.assertEqual(len({group.type for task in project.tasks for group in task.groups}), 15)
        for task in project.tasks:
            with self.subTest(task=task.id):
                result = await runtime.run(task, {}, resources=resources, project=project)
                self.assertEqual(result.status, 'completed', result.logs)
                self.assertEqual(result.output if 'value' in result.output else result.output['result'], expected[task.id])
                if task.id == 'For-Each':
                    self.assertEqual(result.activity_outputs['Read-Line']['output']['value'], 'Filter')
                state = manager.start(project, task.id, {}, resources, {}, [], pause_on_error=False)
                view = await manager.action(state['sessionId'], 'continue')
                self.assertEqual(view['status'], 'completed', view.get('logs'))
                self.assertEqual(view['output'], expected[task.id])
        if runtime._detached_runs:
            await asyncio.gather(*tuple(runtime._detached_runs))

    async def test_parallel_routes_do_not_publish_task_variable_writes(self):
        class Observed(WorkflowRuntime):
            def __init__(self):
                super().__init__()
                self.initial_values = []

            async def execute(self, activity, ctx):
                if activity.id in ('first', 'second'):
                    self.initial_values.append(ctx['vars']['count'])
                return await super().execute(activity, ctx)

        for kind, expected in [('scatter_gather', [10, 20]), ('first_successful', 10)]:
            project = project_for(kind, parallel_routes=True)
            task = project.tasks[0]
            task.task_variables = [TaskVariable(name='count', data_type='integer', value=5)]
            for activity, value in zip(task.activities[1:3], (10, 20)):
                activity.config = {'operation': 'assign', 'variable': 'count', 'value': value}
            task.activities[-1].config['inputMappings'] = {'count': '${vars.count}', 'routes': '${last}'}
            runtime = Observed()
            for _ in range(2):
                result = await runtime.run(task, {}, project=project)
                self.assertEqual(result.status, 'completed', result.logs)
                self.assertEqual(result.output['count'], 5)
                routes = result.output['routes']
                self.assertEqual([route['value'] for route in routes] if isinstance(routes, list) else routes['value'], expected)
            self.assertEqual(runtime.initial_values, [5, 5, 5, 5] if isinstance(expected, list) else [5, 5])

    async def test_parallel_items_are_batched_and_ordered_in_run_and_debug(self):
        class Observed(WorkflowRuntime):
            active = 0
            maximum = 0

            async def execute(self, activity, ctx):
                if activity.id != 'first':
                    return await super().execute(activity, ctx)
                self.active += 1
                self.maximum = max(self.active, self.maximum)
                try:
                    await asyncio.sleep(.02 if ctx['vars']['currentIndex'] == 1 else .002)
                    return {'batch': ctx['vars']['currentElement']}
                finally:
                    self.active -= 1

        project = project_for('parallel_for_each', {'source': '${input.items}', 'batchSize': 2, 'maxConcurrency': 2})
        payload = {'items': [1, 2, 3, 4, 5]}
        expected = [{'batch': [1, 2]}, {'batch': [3, 4]}, {'batch': [5]}]
        runtime = Observed()
        result = await runtime.run(project.tasks[0], payload, project=project)
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual(result.output, {'result': expected})
        self.assertEqual(runtime.maximum, 2)
        manager = DebugManager(runtime)
        session = manager.start(project, 'main', payload, {}, {}, [])['sessionId']
        for _ in range(8):
            view = await manager.action(session, 'step', {})
            if view['status'] == 'completed':
                break
        self.assertEqual(view['status'], 'completed', view.get('logs'))
        self.assertEqual(view['output'], expected)

    async def test_route_failures_wait_for_the_other_route_and_fallback_is_sequential(self):
        class Observed(WorkflowRuntime):
            def __init__(self):
                super().__init__()
                self.visits = []

            async def execute(self, activity, ctx):
                if activity.id == 'first':
                    ctx['vars']['failed_route'] = True
                    self.visits.append('first')
                    raise RuntimeError('unavailable')
                if activity.id == 'second':
                    await asyncio.sleep(.005)
                    self.visits.append('second')
                    return {'isolated': 'failed_route' not in ctx['vars']}
                return await super().execute(activity, ctx)

        for kind in ('scatter_gather', 'first_successful'):
            project = project_for(kind, parallel_routes=True)
            runtime = Observed()
            result = await runtime.run(project.tasks[0], {})
            self.assertEqual(runtime.visits, ['first', 'second'])
            if kind == 'scatter_gather':
                self.assertEqual(result.status, 'failed')
                self.assertNotIn('end', result.activity_outputs)
            else:
                self.assertEqual(result.status, 'completed', result.logs)
                self.assertEqual(result.output, {'isolated': True})

    async def test_scope_matches_faults_and_restores_local_variables(self):
        class Observed(WorkflowRuntime):
            async def execute(self, activity, ctx):
                if activity.id == 'first':
                    self.assert_local = ctx['vars']['local']
                    raise ValueError('pick up here')
                if activity.id == 'end':
                    return {'resume': ctx['last'], 'leaked': 'local' in ctx['vars']}
                return await super().execute(activity, ctx)

        project = project_for('scope', {
            'localVariables': [{'name': 'local', 'value': '${input.seed}'}],
            'faultHandlers': [{'action': 'propagate', 'types': ['OtherFault']},
                              {'action': 'continue', 'types': ['ValueError'], 'value': '${vars.local}'}],
        })
        runtime = Observed()
        result = await runtime.run(project.tasks[0], {'seed': 5})
        self.assertEqual(runtime.assert_local, 5)
        self.assertEqual(result.output, {'resume': 5, 'leaked': False})

    async def test_background_continues_without_waiting_and_keeps_payload(self):
        release = asyncio.Event()

        class Observed(WorkflowRuntime):
            async def execute(self, activity, ctx):
                if activity.id == 'first':
                    await release.wait()
                    return {'background': True}
                return await super().execute(activity, ctx)

        runtime = Observed()
        project = project_for('async')
        result = await asyncio.wait_for(runtime.run(project.tasks[0], {'original': True}), timeout=1)
        self.assertEqual(result.output, {'original': True})
        self.assertNotIn('first', result.activity_outputs)
        pending = tuple(runtime._detached_runs)
        self.assertEqual(len(pending), 1)
        release.set()
        await asyncio.wait_for(asyncio.gather(*pending), timeout=1)
        self.assertFalse(runtime._detached_runs)

    async def test_isolated_retry_restores_variables_and_payload_before_retry(self):
        class Observed(WorkflowRuntime):
            attempts = 0

            async def execute(self, activity, ctx):
                if activity.id == 'first':
                    self.attempts += 1
                    if self.attempts == 1:
                        ctx['vars']['temporary'] = True
                        raise ValueError('retry me')
                    return {'payload': ctx['last'], 'temporary': ctx['vars'].get('temporary'), 'attempt': ctx['vars']['index']}
                return await super().execute(activity, ctx)

        project = project_for('repeat_on_error', {'resetOnRetry': True, 'retryCount': 1})
        result = await Observed().run(project.tasks[0], {'original': True})
        self.assertEqual(result.output, {'payload': {'original': True}, 'temporary': None, 'attempt': 2})


def group_exit_fanout_project():
    project = project_for('iterate', {'source': '${input.items}', 'accumulateOutput': True,
                                     'accumulatorVariable': 'values'}).model_dump()
    task = project['tasks'][0]
    task['activities'][1]['config'] = {'operation': 'assign', 'variable': 'item', 'value': '${vars.currentElement}'}
    for name in ('a', 'b'):
        task['activities'].insert(-1, dict(id=name, name=name, type='basic',
                                           config={'operation': 'assign', 'variable': name, 'value': '${vars.values}'}))
    task['activities'][-1]['config'] = {'inputMappings': {'a': '${activities.a.output.value}',
                                                       'b': '${activities.b.output.value}'}}
    task['transitions'] = [dict(id=str(index), source=source, target=target) for index, (source, target) in enumerate([
        ('start', 'first'), ('first', 'a'), ('first', 'b'), ('a', 'end'), ('b', 'end'),
    ])]
    return Project.model_validate(project)


class GroupExportTests(unittest.TestCase):
    def execute_archive(self, files, payload, entry=('run.py',), task='main'):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, data in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            process = subprocess.run([sys.executable, *entry, '--task', task, '--input', json.dumps(payload)],
                                     cwd=root, capture_output=True, text=True, timeout=30)
            self.assertEqual(process.returncode, 0, process.stderr)
            return json.loads(process.stdout)

    def test_empty_and_populated_loops_fan_out_directly_in_both_archives(self):
        project = group_exit_fanout_project().model_dump()
        for compiler, entry in [(engine_python_files, ('-m', 'application.main')), (raw_python_files, ('run.py',))]:
            files = compiler(project, {'local': []})
            for items in ([], [1, 2, 3]):
                with self.subTest(archive=compiler.__name__, items=items):
                    rows = [{'name': 'item', 'value': value} for value in items]
                    self.assertEqual(self.execute_archive(files, {'items': items}, entry), {'a': rows, 'b': rows})

    def test_group_with_one_exit_supports_parallel_continuation_in_both_archives(self):
        project = group_exit_fanout_project().model_dump()
        task = project['tasks'][0]
        task['activities'].insert(-1, dict(id='dispatch', name='Dispatch', type='basic', config={'operation': 'empty'}))
        for edge in task['transitions']:
            if edge['source'] == 'first':
                edge['source'] = 'dispatch'
        task['transitions'].append(dict(id='leave-group', source='first', target='dispatch'))
        for compiler, entry in [(engine_python_files, ('-m', 'application.main')), (raw_python_files, ('run.py',))]:
            with self.subTest(archive=compiler.__name__):
                files = compiler(project, {'local': []})
                for values in ([], [1, 2, 3]):
                    rows = [{'name': 'item', 'value': value} for value in values]
                    self.assertEqual(self.execute_archive(files, {'items': values}, entry), {'a': rows, 'b': rows})

    def test_sample_while_position_and_indexed_paths_in_python_exports(self):
        sample = json.loads(GROUP_SAMPLE.read_text(encoding='utf-8'))
        engine = engine_python_files(sample, {'local': []})
        self.assertEqual(self.execute_archive(engine, {}, ('-m', 'application.main'), task='While-True'), {'result': 3})
        sample['tasks'] = [task for task in sample['tasks'] if task['id'] in ('While-True', 'Scope')]
        direct = raw_python_files(sample, {'local': []})
        self.assertEqual(self.execute_archive(direct, {}, task='While-True'), 3)
        self.assertEqual(self.execute_archive(direct, {}, task='Scope'), {'name': 'result', 'value': 'A-100'})

    def test_exclusive_condition_inside_loop_rejoins_and_accumulates(self):
        project = project_for('for_each', {'source': '${input.lines}', 'accumulateOutput': True,
                                            'accumulatorVariable': 'selectedLines'}).model_dump()
        task = project['tasks'][0]
        task['activities'][1:-1] = [
            dict(id='choose', name='Choose', type='basic', config={'operation': 'empty'}),
            dict(id='accept', name='Accept', type='basic', config={'operation': 'assign', 'variable': 'selected', 'value': '${vars.currentElement}'}),
            dict(id='fallback', name='Fallback', type='basic', config={'operation': 'assign', 'variable': 'selected', 'value': 0}),
            dict(id='join', name='Join', type='basic', config={'operation': 'assign', 'variable': 'line', 'value': '${vars.selected}'}),
        ]
        task['groups'][0]['member_activity_ids'] = ['choose', 'accept', 'fallback', 'join']
        task['activities'][-1]['config']['inputMappings'] = {'rows': '${vars.selectedLines}'}
        task['transitions'] = [
            dict(id='enter', source='start', target='choose', type='success'),
            dict(id='yes', source='choose', target='accept', type='success_condition', condition='${vars.currentElement} > 0'),
            dict(id='no', source='choose', target='fallback', type='success_no_match'),
            dict(id='accept-join', source='accept', target='join', type='success'),
            dict(id='fallback-join', source='fallback', target='join', type='success'),
            dict(id='exit', source='join', target='end', type='success'),
        ]
        for compiler, entry in [(engine_python_files, ('-m', 'application.main')), (raw_python_files, ('run.py',))]:
            with self.subTest(archive=compiler.__name__):
                files = compiler(project, {'local': []})
                for lines in ([], [3, -1, 2]):
                    self.assertEqual(self.execute_archive(files, {'lines': lines}, entry),
                                     {'rows': [{'name': 'line', 'value': max(value, 0)} for value in lines]})
        task['transitions'] = [transition for transition in task['transitions'] if transition['id'] != 'no']
        with self.assertRaisesRegex(ValueError, 'one internal condition and one internal otherwise branch'):
            raw_python_files(project, {'local': []})

    def test_called_loop_preserves_non_object_result_envelope(self):
        project = project_for('for_each', {'source': '${input.lines}', 'accumulateOutput': True,
                                         'accumulatorVariable': 'selectedLines'}).model_dump()
        child = project['tasks'][0]
        child.update(id='child', name='Child')
        child['activities'][1]['config'] = {'operation': 'assign', 'variable': 'line', 'value': '${vars.currentElement}'}
        child['activities'][-1]['config']['inputMappings'] = {'result': '${vars.selectedLines}'}
        project['tasks'].append(dict(id='main', name='Main', kind='subtask', activities=[
            dict(id='start', name='Start', type='start', config={}),
            dict(id='call', name='Call', type='call_task', config={'taskId': 'child'}),
            dict(id='end', name='End', type='end', config={'inputMappings': {'lines': '${last.result}'}}),
        ], transitions=[dict(id='a', source='start', target='call'), dict(id='b', source='call', target='end')]))
        for compiler, entry in [(engine_python_files, ('-m', 'application.main')), (raw_python_files, ('run.py',))]:
            with self.subTest(archive=compiler.__name__):
                files = compiler(project, {'local': []})
                self.assertEqual(self.execute_archive(files, {'lines': [7]}, entry),
                                 {'lines': [{'name': 'line', 'value': 7}]})

    def test_parallel_branches_join_before_a_group_entry(self):
        project = project_for('for_each', {'source': '${last.value}', 'accumulateOutput': True,
                                         'accumulatorVariable': 'selectedLines'}).model_dump()
        task = project['tasks'][0]
        task['activities'][1:1] = [
            dict(id='a', name='A', type='basic', config={'operation': 'assign', 'variable': 'items', 'value': [9]}),
            dict(id='b', name='B', type='basic', config={'operation': 'assign', 'variable': 'items', 'value': [1, 2]}),
        ]
        task['activities'][-2]['config'] = {'operation': 'assign', 'variable': 'line', 'value': '${vars.currentElement}'}
        task['activities'][-1]['config']['inputMappings'] = {'rows': '${vars.selectedLines}'}
        task['transitions'] = [dict(id=str(index), source=source, target=target) for index, (source, target) in enumerate([
            ('start', 'a'), ('start', 'b'), ('a', 'first'), ('b', 'first'), ('first', 'end'),
        ])]
        expected = {'rows': [{'name': 'line', 'value': 1}, {'name': 'line', 'value': 2}]}
        for compiler, entry in [(engine_python_files, ('-m', 'application.main')), (raw_python_files, ('run.py',))]:
            with self.subTest(archive=compiler.__name__):
                self.assertEqual(self.execute_archive(compiler(project, {'local': []}), {}, entry), expected)

    def test_nested_transaction_cannot_reuse_its_parent_connection(self):
        project = project_for('transaction_jdbc', {'resourceId': 'database'}).model_dump()
        task = project['tasks'][0]
        task['activities'][1] = dict(id='first', name='Query', type='jdbc', config={'operation': 'query', 'resourceId': 'database'})
        task['groups'].append(dict(id='inner', name='Nested transaction', type='transaction_jdbc', parent_group_id='group',
                                  member_activity_ids=['first'], config={'resourceId': 'database'}))
        with self.assertRaisesRegex(ValueError, 'nested JDBC transactions cannot reuse the same connection'):
            raw_python_files(project, {'local': []})

    def test_direct_batching_and_engine_parallel_export(self):
        parallel = project_for('parallel_for_each', {'source': '${input.items}', 'batchSize': 2}).model_dump()
        output = self.execute_archive(engine_python_files(parallel, {'local': []}), {'items': [1, 2, 3]},
                                      entry=('-m', 'application.main'))
        self.assertEqual(output, {'result': [[1, 2], [3]]})
        with self.assertRaisesRegex(ValueError, 'engine-backed Python export'):
            raw_python_files(parallel, {'local': []})

        sequential = project_for('iterate', {'source': '${input.items}', 'batchSize': 2,
                                             'accumulateOutput': True, 'accumulatorVariable': 'batches'}).model_dump()
        task = sequential['tasks'][0]
        task['activities'][1]['config'] = {'operation': 'assign', 'variable': 'batch', 'value': '${vars.currentElement}'}
        task['activities'][2]['config'] = {'inputMappings': {'result': '${vars.batches}'}}
        output = self.execute_archive(raw_python_files(sequential, {'local': []}), {'items': [1, 2, 3]})
        self.assertEqual(output, [{'name': 'batch', 'value': [1, 2]}, {'name': 'batch', 'value': [3]}])
