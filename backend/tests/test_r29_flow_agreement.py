"""Flows that ended differently, or wrongly, in Run, Debug, MYPYUnit and the exported engine."""
import asyncio
import unittest
from unittest.mock import patch

from app.debugger import DebugManager
from app.models import GroupDefinition, Project, TaskVariable
from app.mypyunit import run_case
from app.runtime import WorkflowRuntime
from tests.test_execution_parity_paths import act, assign, chain, debug_path, edge, export_path, run_path, starter, subtask


def project_of(*tasks):
    return Project(id='r29', name='R29', tasks=list(tasks), properties={'local': []}, active_environment='local')


def group(name, kind, members, parent=None, **config):
    return GroupDefinition(id=name, type=kind, name=name, member_activity_ids=members, parent_group_id=parent, config=config)


def add(name):
    return assign(name, 'seen', 'concat(${vars.seen}, ${vars.currentElement}, ";")')


SEEN = [TaskVariable(name='seen', data_type='string', value='')]
CAUGHT = [act('catch', 'catch', catchAll=True),
          act('caught', 'end', inputMappings={'type': '${context.error.type}', 'message': '${context.error.message}'})]


class AgreementCase(unittest.TestCase):
    maxDiff = None

    def everywhere(self, project, cases, *, export=True):
        async def studio():
            return [(await asyncio.wait_for(run_path(project, *case), 60),
                     await asyncio.wait_for(debug_path(project, *case), 60)) for case in cases]
        results = asyncio.run(studio())
        exported = export_path(project, cases) if export else [None] * len(cases)
        for case, (run, debug), engine in zip(cases, results, exported):
            with self.subTest(case=case):
                self.assertEqual(debug, run)
                if export:
                    self.assertEqual(engine, run)
        return [run for run, _debug in results]


class LoopThatStartsWithALoopTests(AgreementCase):
    """The body of an outer loop is an inner one."""

    def test_every_pass_enters_the_inner_loop_again(self):
        end = act('end', 'end', inputMappings={'seen': '${vars.seen}', 'last': '${last}'})

        def loop(name, kind, **config):
            return starter(name, [act('start', 'start'), add('inner'), end],
                           chain('start', 'inner', 'end'), task_variables=SEEN,
                           groups=[group('outer', 'for_each', [], source='${input.items}'),
                                   group('nested', kind, ['inner'], 'outer', **config)])

        tasks = [loop('condition', 'if', condition='${vars.currentElement} == "yes"'),
                 loop('empty', 'for_each', source='${input.none}'),
                 loop('while', 'while', condition='${input.go} == true'),
                 starter('each', [act('start', 'start'), assign('inner', 'x', 'concat(${vars.currentElement}, "!")'), end],
                         chain('start', 'inner', 'end'), task_variables=SEEN,
                         groups=[group('outer', 'repeat', [], count=2),
                                 group('nested', 'parallel_for_each', ['inner'], 'outer', source='${input.items}')])]
        payload = {'items': ['no', 'yes', 'no', 'no'], 'none': [], 'go': False}
        condition, empty, never, each = self.everywhere(project_of(*tasks), [(item.id, payload) for item in tasks])
        # The body ran for "no" from the second pass on, although the condition was false.
        self.assertEqual(condition['output']['seen'], 'yes;')
        self.assertEqual((empty['output']['seen'], never['output']['seen']), ('', ''))
        self.assertNotIn('inner', empty['executed'])
        # Each pass handled all items; before, only the first did.
        self.assertEqual([item['value'] for item in each['output']['last']], ['no!', 'yes!', 'no!', 'no!'])


class FailedBranchTests(AgreementCase):
    def test_a_branch_that_contains_a_fork_is_named(self):
        steps = [act('start', 'start'), act('left', 'basic', operation='empty'), act('right', 'basic', operation='empty'),
                 act('boom', 'throw', message='broken', errorType='X'), act('fine', 'basic', operation='empty'),
                 act('inner', 'basic', operation='empty'), act('join', 'basic', operation='empty'), act('end', 'end')]
        links = [edge('start', 'left'), edge('start', 'right'), edge('left', 'boom'), edge('left', 'fine'),
                 edge('boom', 'inner'), edge('fine', 'inner'), edge('inner', 'join'), edge('right', 'join'), edge('join', 'end')]
        run, = self.everywhere(project_of(starter('forks', steps, links)), [('forks', {})])
        self.assertEqual(run['error'], 'Parallel branch left failed from start: broken')

    def test_the_later_branch_keeps_its_value_when_a_fork_comes_first(self):
        # "late" is listed after "early" and wins; the join inside "early" is listed last and must not count.
        steps = [act('start', 'start'), act('early', 'basic', operation='empty'), assign('late', 'x', '"late"'),
                 act('a', 'basic', operation='empty'), act('b', 'basic', operation='empty'), act('join', 'basic', operation='empty'),
                 act('end', 'end', inputMappings={'x': '${vars.x}'}), assign('meet', 'x', '"early"')]
        links = [edge('start', 'early'), edge('start', 'late'), edge('early', 'a'), edge('early', 'b'), edge('a', 'meet'),
                 edge('b', 'meet'), edge('meet', 'join'), edge('late', 'join'), edge('join', 'end')]
        run, = self.everywhere(project_of(starter('forks', steps, links, task_variables=[
            TaskVariable(name='x', data_type='string', value='')])), [('forks', {})])
        self.assertEqual(run['output'], {'x': 'late'})


class LoopThatCannotRunTests(AgreementCase):
    MESSAGE = 'Loop fan contains an unscoped parallel fan-out; use a routing loop'

    def body(self, make, name):
        return make(name, [act('start', 'start'), act('a', 'basic', operation='empty'), act('b', 'basic', operation='empty'),
                           act('c', 'basic', operation='empty'), act('d', 'basic', operation='empty'), act('end', 'end'), *CAUGHT],
                    [*chain('start', 'a', 'b', 'd', 'end'), edge('a', 'c'), edge('c', 'd'), edge('catch', 'caught')],
                    groups=[group('fan', 'repeat', ['a', 'b', 'c', 'd'], count=2)])

    def test_the_job_fails_and_a_caller_can_handle_it(self):
        project = project_of(
            self.body(starter, 'direct'), self.body(subtask, 'sub'),
            starter('caller', [act('start', 'start'), act('call', 'call_task', taskId='sub'), act('end', 'end')], chain('start', 'call', 'end')),
            starter('handles', [act('start', 'start'), act('call', 'call_task', taskId='sub'), act('end', 'end'), *CAUGHT],
                    [*chain('start', 'call', 'end'), edge('catch', 'caught')]))
        direct, caller, handles = self.everywhere(project, [('direct', {}), ('caller', {}), ('handles', {})])
        self.assertEqual((direct['status'], direct['error'], direct['executed']), ('failed', self.MESSAGE, []))
        # The reason used to be replaced by "Sub Task sub failed".
        self.assertEqual((caller['status'], caller['error']), ('failed', self.MESSAGE))
        self.assertEqual(handles['output'], {'type': 'GROUP_UNSUPPORTED', 'message': self.MESSAGE})

        async def unit(mode):
            case = {'task': 'direct', 'expectedStatus': 'failed', 'input': {}}
            return await run_case(project, case, 'local', {}, mode, 10)
        self.assertEqual([asyncio.run(unit(mode))['status'] for mode in ('Run', 'Debug')], ['failed', 'failed'])

    def test_debug_says_at_once_that_the_job_cannot_run(self):
        project = project_of(self.body(starter, 'direct'))
        view = DebugManager(WorkflowRuntime()).start(project, 'direct', {}, {}, {}, [])
        self.assertEqual(view['status'], 'paused')
        self.assertIn(f'This job cannot run: {self.MESSAGE}', [entry['message'] for entry in view['logs']])

    def test_a_receiver_is_still_refused_before_it_takes_a_message(self):
        task = self.body(starter, 'direct')
        listener = task.model_copy(update={'activities': [act('start', 'kafka', operation='receive'), *task.activities[1:]]})
        with self.assertRaisesRegex(Exception, 'unscoped parallel fan-out'):
            DebugManager(WorkflowRuntime()).start(project_of(listener), 'direct', {}, {}, {}, [])


class FlowThatGoesRoundInCirclesTests(AgreementCase):
    def body(self, make, name, *more):
        return make(name, [act('start', 'start'), act('a', 'basic', operation='empty'), act('b', 'basic', operation='empty'), act('end', 'end'), *more],
                    [edge('start', 'a'), edge('a', 'b'), edge('b', 'a', 'success_no_match'), edge('b', 'end', 'success_condition', '${input.stop} == true'),
                     *([edge('catch', 'caught')] if more else [])])

    def test_debug_ends_it_like_run(self):
        message = 'Execution step limit exceeded; check loop conditions'
        project = project_of(
            self.body(starter, 'direct', *CAUGHT), self.body(subtask, 'sub', *CAUGHT),
            starter('caller', [act('start', 'start'), act('call', 'call_task', taskId='sub'), act('end', 'end'), *CAUGHT],
                    [*chain('start', 'call', 'end'), edge('catch', 'caught')]),
            starter('branch', [act('start', 'start'), act('a', 'basic', operation='empty'), act('b', 'basic', operation='empty'),
                               act('c', 'basic', operation='empty'), act('join', 'basic', operation='empty'), act('end', 'end'), *CAUGHT],
                    [edge('start', 'a'), edge('start', 'c'), edge('a', 'b'), edge('b', 'a', 'success_no_match'),
                     edge('b', 'join', 'success_condition', '${input.stop} == true'), edge('c', 'join'), edge('join', 'end'), edge('catch', 'caught')]))
        with patch.object(WorkflowRuntime, 'STEP_LIMIT', 300):
            direct, caller, branch = self.everywhere(project, [('direct', {}), ('caller', {}), ('branch', {})], export=False)
        self.assertEqual((direct['status'], direct['error']), ('failed', message))
        for handled in (caller, branch):
            self.assertEqual(handled['output'], {'type': 'GROUP_ITERATION_LIMIT', 'message': message})


class UnconnectedActivityTests(AgreementCase):
    def test_a_step_left_beside_a_timer_does_not_stop_the_job(self):
        task = starter('timer', [act('t', 'timer', runOnceOnLocalStart=True), act('end', 'end', inputMappings={'done': 'true'}),
                                 act('stray', 'log', message='not connected')], chain('t', 'end'))
        run, = self.everywhere(project_of(task), [('timer', {})])
        self.assertEqual((run['status'], run['output']), ('completed', {'done': True}))

    def test_a_task_without_a_start_says_why_it_failed(self):
        task = starter('none', [act('a', 'log', message='1'), act('b', 'log', message='2')], [])
        result = asyncio.run(run_path(project_of(task), 'none', {}))
        self.assertEqual((result['status'], result['error']), ('failed', 'Process must have exactly one Start activity'))


if __name__ == '__main__':
    unittest.main()
