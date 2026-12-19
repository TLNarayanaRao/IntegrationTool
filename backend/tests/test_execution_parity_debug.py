"""Debug-specific correctness checked against Run.

Stepping across Call Task and groups, breakpoints in loops and parallel
branches, conditions and watches, pause-on-error into a Catch, cleanup on
Stop, session limits and MYPYUnit Debug mode must all agree with Run.
"""
import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.debugger import DebugManager
from app.models import GroupDefinition, Project, SharedResource, TaskVariable
from app.runtime import WorkflowRuntime
from tests.test_execution_parity_paths import act, assign, chain, edge, run_path, starter, subtask


def call_project():
    sub = subtask('sub', [act('start', 'start'), act('work', 'log', inputMappings={'message': '"in sub"'}),
                          act('end', 'end', inputMappings={'value': 'concat("sub-", ${input.value})'})],
                  chain('start', 'work', 'end'))
    main = starter('main', [act('start', 'start'), act('call', 'call_task', taskId='sub',
                                                        inputMappings={'value': '${input.value}'}),
                            act('after', 'log', inputMappings={'message': '"after"'}),
                            act('end', 'end', inputMappings={'result': '${activities.call.output.value}'})],
                   chain('start', 'call', 'after', 'end'))
    return Project(id='debug-parity', name='Debug Parity', tasks=[main, sub])


def loop_project():
    main = starter('loop', [act('start', 'start'), assign('work', 'total', 'add(${vars.total}, ${vars.currentElement})'),
                            act('end', 'end', inputMappings={'total': '${vars.total}'})],
                   chain('start', 'work', 'end'),
                   task_variables=[TaskVariable(name='total', data_type='integer', value=0)],
                   groups=[GroupDefinition(id='each', type='for_each', name='Each', member_activity_ids=['work'],
                                           config={'source': '${input.items}'})])
    fork = starter('fork', [act('start', 'start'), assign('a', 'x', '1'), assign('b', 'y', '2'),
                            act('join', 'basic', operation='empty'),
                            act('end', 'end', inputMappings={'x': '${vars.x}', 'y': '${vars.y}'})],
                   [edge('start', 'a'), edge('start', 'b'), edge('a', 'join'), edge('b', 'join'), edge('join', 'end')],
                   task_variables=[TaskVariable(name='x', data_type='integer', value=0),
                                   TaskVariable(name='y', data_type='integer', value=0)])
    faulty = starter('faulty', [act('start', 'start'), act('boom', 'throw', message='bad', errorType='BAD', code='B1'),
                                act('end', 'end'), act('catch', 'catch'),
                                act('caught', 'end', inputMappings={'type': '${context.error.type}',
                                                                    'code': '${context.error.code}'})],
                     chain('start', 'boom', 'end') + chain('catch', 'caught'))
    return Project(id='debug-loops', name='Debug Loops', tasks=[main, fork, faulty])


async def finish(manager, session_id, view):
    for _ in range(1000):
        if view['status'] in ('completed', 'failed', 'stopped'):
            return view
        view = await manager.action(session_id, 'continue')
    raise AssertionError('debug session did not finish')


class DebugStepping(unittest.IsolatedAsyncioTestCase):
    async def test_step_into_and_out_of_a_call_task_returns_to_the_caller(self):
        project = call_project()
        manager = DebugManager(WorkflowRuntime())
        session = manager.start(project, 'main', {'value': 'v'}, {}, {}, [])['sessionId']
        view = await manager.action(session, 'step_over')
        self.assertEqual((view['currentTaskId'], view['currentActivityId']), ('main', 'call'))
        view = await manager.action(session, 'step_in')
        self.assertEqual((view['currentTaskId'], view['currentActivityId'], view['pauseReason']), ('sub', 'start', 'step-in'))
        self.assertEqual(view['variables']['input'], {'value': 'v'})
        self.assertEqual(len(view['callStack']), 2)
        view = await manager.action(session, 'step_over')
        self.assertEqual((view['currentTaskId'], view['currentActivityId']), ('sub', 'work'))
        view = await manager.action(session, 'step_out')
        self.assertEqual((view['currentTaskId'], view['currentActivityId'], view['pauseReason']), ('main', 'after', 'step_out'))
        self.assertEqual(view['activityOutputs']['call']['output'], {'value': 'sub-v'})
        view = await finish(manager, session, view)
        self.assertEqual(view['output'], (await run_path(project, 'main', {'value': 'v'}))['output'])

    async def test_step_over_a_call_task_runs_the_whole_sub_task(self):
        project = call_project()
        manager = DebugManager(WorkflowRuntime())
        session = manager.start(project, 'main', {'value': 'v'}, {}, {}, [])['sessionId']
        await manager.action(session, 'step_over')
        view = await manager.action(session, 'step_over')
        self.assertEqual((view['currentTaskId'], view['currentActivityId'], len(view['callStack'])), ('main', 'after', 1))

    async def test_breakpoint_in_a_loop_pauses_each_iteration_with_run_values(self):
        class Observed(WorkflowRuntime):
            seen = []

            async def execute(self, activity, ctx):
                if activity.id == 'work':
                    self.seen.append((ctx['vars']['currentElement'], ctx['vars']['total']))
                return await super().execute(activity, ctx)

        project = loop_project()
        runtime = Observed()
        expected = await run_path(project, 'loop', {'items': [1, 2, 3]}, runtime)
        manager = DebugManager(WorkflowRuntime())
        session = manager.start(project, 'loop', {'items': [1, 2, 3]}, {}, {}, ['work'], pause_on_error=False)['sessionId']
        pauses = []
        view = await manager.action(session, 'continue')
        while view['status'] == 'paused':
            variables = view['variables']['vars']
            pauses.append((variables['currentElement'], variables['total']))
            view = await manager.action(session, 'continue')
        self.assertEqual(pauses, runtime.seen)
        self.assertEqual(pauses, [(1, 0), (2, 1), (3, 3)])
        self.assertEqual(view['output'], expected['output'])

    async def test_conditional_breakpoint_and_watches_use_the_runtime_expression_language(self):
        manager = DebugManager(WorkflowRuntime())
        watches = ['${vars.currentElement}', 'vars.currentIndex', 'concat("item-", ${vars.currentElement})',
                   '${vars.currentIndex} > 1']
        session = manager.start(loop_project(), 'loop', {'items': [5, 6, 7]}, {}, {}, ['work'],
                                breakpoint_conditions={'work': '${vars.currentIndex} == 2'}, watches=watches)['sessionId']
        view = await manager.action(session, 'continue')
        self.assertEqual(view['pauseReason'], 'conditional-breakpoint:work')
        self.assertEqual([row.get('value') for row in view['watchValues']], [6, 2, 'item-6', True])
        view = await manager.action(session, 'continue')
        self.assertEqual(view['status'], 'completed')
        self.assertEqual(view['output'], {'total': 18})

    async def test_breakpoint_in_a_parallel_branch_and_variables_merge_at_the_join(self):
        project = loop_project()
        manager = DebugManager(WorkflowRuntime())
        session = manager.start(project, 'fork', {}, {}, {}, ['b'])['sessionId']
        view = await manager.action(session, 'continue')
        self.assertEqual((view['status'], view['currentActivityId']), ('paused', 'b'))
        # Each branch starts from the fork's variables, as in Run.
        self.assertEqual(view['variables']['vars'], {'x': 0, 'y': 0})
        view = await manager.action(session, 'continue')
        self.assertEqual(view['output'], (await run_path(project, 'fork', {}))['output'])
        self.assertEqual(view['output'], {'x': 1, 'y': 2})

    async def test_pause_on_error_then_continue_into_the_catch(self):
        project = loop_project()
        manager = DebugManager(WorkflowRuntime())
        session = manager.start(project, 'faulty', {}, {}, {}, [], pause_on_error=True)['sessionId']
        view = await manager.action(session, 'continue')
        self.assertEqual((view['status'], view['pauseReason'], view['currentActivityId']), ('paused', 'exception', 'catch'))
        self.assertEqual((view['lastException']['type'], view['lastException']['code']), ('BAD', 'B1'))
        self.assertEqual(view['variables']['context']['error']['type'], 'BAD')
        view = await manager.action(session, 'continue')
        self.assertEqual(view['output'], (await run_path(project, 'faulty', {}))['output'])


class DebugCleanup(unittest.IsolatedAsyncioTestCase):
    async def test_stop_rolls_back_the_open_transaction_and_releases_locks(self):
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / 'stop.sqlite'
            connection = sqlite3.connect(database)
            connection.execute('create table rows (id text)')
            connection.commit()
            connection.close()
            resource = SharedResource(id='db', type='jdbc', name='DB', config={'driver': 'sqlite', 'url': str(database)})
            tx = starter('tx', [act('start', 'start'),
                                act('insert', 'jdbc', operation='insert', resourceId='db', sql='insert into rows(id) values (?)',
                                    parameters=['one']),
                                act('hold', 'log', inputMappings={'message': '"holding"'}), act('end', 'end')],
                         chain('start', 'insert', 'hold', 'end'),
                         groups=[GroupDefinition(id='g', type='transaction_jdbc', name='Tx', member_activity_ids=[],
                                                 config={'resourceId': 'db'}),
                                 GroupDefinition(id='lock', type='critical_section', name='Lock', member_activity_ids=['insert', 'hold'],
                                                 parent_group_id='g', config={'lockName': 'debug-stop-lock'})])
            project = Project(id='debug-stop', name='Debug Stop', tasks=[tx], resources=[resource])
            runtime = WorkflowRuntime()
            manager = DebugManager(runtime)
            session = manager.start(project, 'tx', {}, {'db': resource}, {}, ['hold'])['sessionId']
            view = await manager.action(session, 'continue')
            self.assertEqual((view['status'], view['currentActivityId']), ('paused', 'hold'))
            self.assertIn('debug-stop-lock', runtime.group_locks)
            view = await manager.stop(session)
            self.assertEqual(view['status'], 'stopped')
            self.assertNotIn('debug-stop-lock', runtime.group_locks)
            # The insert was rolled back and the database is not left locked.
            connection = sqlite3.connect(database, timeout=0.5)
            try:
                self.assertEqual(connection.execute('select count(*) from rows').fetchone()[0], 0)
                connection.execute("insert into rows(id) values ('after')")
                connection.commit()
            finally:
                connection.close()
            self.assertEqual(manager.sessions[session]['frames'], [])
            self.assertEqual(await manager.stop(session), view)

    async def test_finished_sessions_are_pruned_to_the_history_limit(self):
        manager = DebugManager(WorkflowRuntime())
        manager.history_limit = 2
        project = call_project()
        for _ in range(6):
            session = manager.start(project, 'main', {'value': 'v'}, {}, {}, [], pause_on_error=False)['sessionId']
            await manager.action(session, 'continue')
        self.assertLessEqual(len(manager.sessions), 3)
        self.assertIn(session, manager.sessions)

    async def test_mypyunit_debug_mode_matches_run_mode(self):
        from app.mypyunit import run_case
        project = Project.model_validate({**loop_project().model_dump(), 'tasks': [
            *loop_project().model_dump()['tasks'],
            subtask('listSub', [act('start', 'start'), act('item', 'basic', operation='empty'), act('end', 'end')],
                    chain('start', 'item', 'end'),
                    groups=[GroupDefinition(id='items', type='parallel_for_each', name='Items',
                                            member_activity_ids=['item'], config={'source': '${input.items}'})]).model_dump(),
            starter('callsList', [act('start', 'start'), act('call', 'call_task', taskId='listSub',
                                                             inputMappings={'items': '${input.items}'}),
                                  act('end', 'end')], chain('start', 'call', 'end')).model_dump()]})
        for task, payload in (('fork', {}), ('faulty', {}), ('callsList', {'items': [1, 2]}), ('loop', {'items': [1, 2]})):
            case = {'task': task, 'input': payload}
            with self.subTest(task=task):
                ran = await run_case(project, case, 'local', {}, 'Run', 30, mock_only=False)
                debugged = await run_case(project, case, 'local', {}, 'Debug', 30, mock_only=False)
                self.assertEqual((debugged['status'], debugged['output']), (ran['status'], ran['output']))
                self.assertEqual(debugged['coverage'], ran['coverage'])


if __name__ == '__main__':
    unittest.main()
