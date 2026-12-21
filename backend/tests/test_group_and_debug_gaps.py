"""Regression tests for the group activity and Run/Debug gaps fixed on 2026-12-21."""
import asyncio
import copy
import unittest

from app.debugger import DebugManager
from app.models import Activity, GroupDefinition, ProcessDefinition, Project, Transition
from app.runtime import WorkflowRuntime


def act(activity_id, kind='basic', operation='empty', **config):
    return Activity(id=activity_id, type=kind, name=activity_id.title(), config={'operation': operation, **config})


def edge(edge_id, source, target, kind='success', condition=''):
    return Transition(id=edge_id, source=source, target=target, type=kind, condition=condition)


class Recording(WorkflowRuntime):
    """Records what each scripted activity receives; ``fail`` lists attempt numbers that raise."""

    def __init__(self, fail=()):
        super().__init__()
        self.inputs, self.calls, self.fail = [], 0, set(fail)

    async def execute(self, current, ctx):
        if current.id == 'prep':
            return {'payload': 'original'}
        if current.id == 'work':
            self.calls += 1
            self.inputs.append(copy.deepcopy(ctx['last']))
            if self.calls in self.fail:
                raise RuntimeError(f'attempt {self.calls} failed')
            return {'n': self.calls}
        return await super().execute(current, ctx)


def run(process, payload=None, runtime=None, **kwargs):
    runtime = runtime or WorkflowRuntime()
    return runtime, asyncio.run(runtime.run(process, payload or {}, **kwargs))


def loop_process(groups, extra_activities=(), extra_edges=(), **task):
    return ProcessDefinition(
        id='t', name='T', activities=[act('start', 'start'), act('prep'), act('work'), *extra_activities, act('end', 'end')],
        transitions=[edge('1', 'start', 'prep'), edge('2', 'prep', 'work'), edge('3', 'work', 'end'), *extra_edges],
        groups=groups, **task)


class GroupRuntimeGaps(unittest.TestCase):
    def test_repeat_on_error_retries_with_the_group_input_and_clears_the_retried_fault(self):
        process = loop_process([GroupDefinition(id='g', type='repeat_on_error', name='Retry', member_activity_ids=['work'],
                                                config={'stopCondition': 'false', 'retryCount': 3, 'retryIntervalSeconds': 0})])
        runtime, result = run(process, runtime=Recording(fail={1}))
        self.assertEqual(result.status, 'completed')
        self.assertEqual(runtime.inputs, [{'payload': 'original'}, {'payload': 'original'}])

    def test_blank_retry_count_uses_the_environment_default(self):
        process = loop_process([GroupDefinition(id='g', type='repeat_on_error', name='Retry', member_activity_ids=['work'],
                                                config={'stopCondition': 'false', 'retryCount': '', 'retryIntervalSeconds': 0})])
        runtime, result = run(process, runtime=Recording(fail=range(1, 20)), properties={'advanced.retryCount': 2})
        self.assertEqual(result.status, 'failed')
        self.assertEqual(runtime.calls, 3)

    def test_failing_stop_condition_keeps_the_original_fault(self):
        process = loop_process([GroupDefinition(id='g', type='repeat_on_error', name='Retry', member_activity_ids=['work'],
                                                config={'stopCondition': 'no_such_function(1)', 'retryCount': 3})])
        runtime, result = run(process, runtime=Recording(fail={1}))
        self.assertEqual(result.status, 'failed')
        self.assertEqual(runtime.calls, 1)
        self.assertIn('attempt 1 failed', str(result.task_outputs['t'].get('error')))

    def test_accumulator_keeps_the_loop_results(self):
        process = loop_process([GroupDefinition(id='g', type='iterate', name='Each', member_activity_ids=['work'],
                                                config={'source': '${input.items}', 'accumulateOutput': True,
                                                        'accumulatorVariable': 'results'})])
        process.activities.insert(-1, act('report', 'basic', 'get_process_variable', variable='results'))
        process.transitions[2] = edge('3', 'work', 'report')
        process.transitions.append(edge('4', 'report', 'end'))
        _, result = run(process, {'items': [1, 2, 3]}, runtime=Recording())
        self.assertEqual(result.status, 'completed', result.logs[-3:])
        self.assertEqual(result.output['value'], [{'n': 1}, {'n': 2}, {'n': 3}])

    def test_one_object_is_a_collection_of_one(self):
        process = loop_process([GroupDefinition(id='g', type='iterate', name='Each', member_activity_ids=['work'],
                                                config={'source': '${input.order}'})])
        runtime, result = run(process, {'order': {'id': 'A', 'qty': 2}}, runtime=Recording())
        self.assertEqual(result.status, 'completed')
        self.assertEqual(runtime.calls, 1)

    def test_iteration_limit_is_checked_before_the_first_pass(self):
        process = loop_process([GroupDefinition(id='g', type='iterate', name='Each', member_activity_ids=['work'],
                                                config={'source': '${input.items}', 'maxIterations': 3})])
        runtime, result = run(process, {'items': [1, 2, 3, 4, 5]}, runtime=Recording())
        self.assertEqual(result.status, 'failed')
        self.assertEqual(runtime.calls, 0)
        self.assertEqual(result.task_outputs['t']['error']['type'], 'GROUP_ITERATION_LIMIT')

    def test_zero_max_iterations_means_the_environment_limit(self):
        process = loop_process([GroupDefinition(id='g', type='parallel_for_each', name='Each', member_activity_ids=['work'],
                                                config={'source': '${input.items}', 'maxIterations': 0})])
        _, result = run(process, {'items': [1, 2]}, runtime=Recording())
        self.assertEqual(result.status, 'completed', result.logs[-3:])

    def test_nested_critical_sections_with_one_lock_name_reenter(self):
        process = ProcessDefinition(
            id='t', name='T', activities=[act('start', 'start'), act('a'), act('b'), act('end', 'end')],
            transitions=[edge('1', 'start', 'a'), edge('2', 'a', 'b'), edge('3', 'b', 'end')],
            groups=[GroupDefinition(id='o', type='critical_section', name='Outer', member_activity_ids=['a'],
                                    config={'lockName': 'L', 'lockTimeoutSeconds': 1}),
                    GroupDefinition(id='i', type='critical_section', name='Inner', parent_group_id='o',
                                    member_activity_ids=['b'], config={'lockName': 'L', 'lockTimeoutSeconds': 1})])
        runtime, result = run(process)
        self.assertEqual(result.status, 'completed', result.logs[-3:])
        lock = runtime.group_locks.get('L')
        self.assertTrue(lock is None or not lock.locked())

    def test_error_transition_and_conditional_break_leave_a_loop(self):
        groups = [GroupDefinition(id='g', type='iterate', name='Loop', member_activity_ids=['a', 'b'],
                                  config={'source': '${input.items}'})]
        activities = [act('start', 'start'), act('a'), act('b'), act('handler'), act('end', 'end')]
        with_error = ProcessDefinition(id='t', name='T', activities=activities, groups=groups, transitions=[
            edge('1', 'start', 'a'), edge('2', 'a', 'b'), edge('3', 'b', 'end'),
            edge('4', 'a', 'handler', 'error'), edge('5', 'handler', 'end')])
        self.assertEqual(run(with_error, {'items': [1, 2]})[1].status, 'completed')
        with_break = ProcessDefinition(id='t', name='T', activities=activities[:3] + activities[4:], groups=groups, transitions=[
            edge('1', 'start', 'a'), edge('2', 'a', 'b', 'success_condition', '${vars.index} < 2'),
            edge('3', 'b', 'end'), edge('4', 'a', 'end', 'success_no_match')])
        self.assertEqual(run(with_break, {'items': [1, 2, 3]})[1].status, 'completed')


def project(activities, transitions, **task):
    return Project(id='p', name='p', tasks=[{'id': 'main', 'name': 'Main', 'kind': 'starter',
                                             'activities': activities, 'transitions': transitions, **task}])


THROWING = project([{'id': 'start', 'name': 'Start', 'type': 'start'},
                    {'id': 'boom', 'name': 'Boom', 'type': 'throw', 'config': {'message': 'bad'}},
                    {'id': 'end', 'name': 'End', 'type': 'end'}],
                   [{'id': 'a', 'source': 'start', 'target': 'boom'}, {'id': 'b', 'source': 'boom', 'target': 'end'}],
                   task_variables=[{'name': 'count', 'value': 1, 'data_type': 'integer'}])


class DebugGaps(unittest.IsolatedAsyncioTestCase):
    async def test_pause_on_error_stops_on_an_unhandled_error_then_fails(self):
        manager = DebugManager(WorkflowRuntime())
        session = manager.start(THROWING, 'main', {'k': 1}, {}, {}, [], pause_on_error=True)['sessionId']
        manager.sessions[session]['pauseOnUnhandled'] = True  # Studio turns this on with Pause on error.
        view = await manager.action(session, 'continue')
        self.assertEqual((view['status'], view['pauseReason'], view['currentActivityId']), ('paused', 'unhandled-exception', 'boom'))
        self.assertEqual([item['value'] for item in view['taskVariables']], [1])
        view = await manager.action(session, 'continue')
        self.assertEqual(view['status'], 'failed')
        self.assertIsNone(view['pauseReason'])

    async def test_without_pause_on_error_the_job_fails_at_once(self):
        manager = DebugManager(WorkflowRuntime())
        session = manager.start(THROWING, 'main', {}, {}, {}, [], pause_on_error=False)['sessionId']
        manager.sessions[session]['pauseOnUnhandled'] = True
        self.assertEqual((await manager.action(session, 'continue'))['status'], 'failed')
        # API clients that do not ask for the unhandled stop keep the old behaviour.
        session = manager.start(THROWING, 'main', {}, {}, {}, [], pause_on_error=True)['sessionId']
        self.assertEqual((await manager.action(session, 'continue'))['status'], 'failed')

    async def test_declared_task_variable_can_be_edited_with_its_type(self):
        manager = DebugManager(WorkflowRuntime())
        session = manager.start(THROWING, 'main', {}, {}, {}, [])['sessionId']
        view = await manager.action(session, 'set_value', {'path': 'vars.count', 'value': 5})
        self.assertEqual(view['variables']['vars']['count'], 5)
        with self.assertRaisesRegex(ValueError, 'expects integer'):
            await manager.action(session, 'set_value', {'path': 'vars.count', 'value': 'five'})
        with self.assertRaisesRegex(ValueError, 'cannot be removed'):
            await manager.action(session, 'set_value', {'path': 'vars', 'value': {}})

    async def test_evaluate_reports_unknown_expressions(self):
        manager = DebugManager(WorkflowRuntime())
        session = manager.start(THROWING, 'main', {'a': 2}, {}, {}, [])['sessionId']
        view = await manager.action(session, 'evaluate', {'expression': 'input.a'})
        self.assertEqual(view['lastEvaluation']['value'], 2)
        view = await manager.action(session, 'evaluate', {'expression': 'vars'})
        self.assertEqual(view['lastEvaluation']['value'], {'count': 1})
        view = await manager.action(session, 'evaluate', {'expression': 'nosuch.path'})
        self.assertIn('Unknown expression root', view['lastEvaluation']['error'])

    async def test_pause_reason_is_cleared_when_the_job_completes(self):
        manager = DebugManager(WorkflowRuntime())
        quiet = project([{'id': 'start', 'name': 'Start', 'type': 'start'}, {'id': 'end', 'name': 'End', 'type': 'end'}],
                        [{'id': 'a', 'source': 'start', 'target': 'end'}])
        session = manager.start(quiet, 'main', {}, {}, {}, ['end'])['sessionId']
        view = await manager.action(session, 'continue')
        self.assertEqual(view['pauseReason'], 'breakpoint:end')
        view = await manager.action(session, 'continue')
        self.assertEqual(view['status'], 'completed')
        self.assertIsNone(view['pauseReason'])

    async def test_listener_session_keeps_listening_after_a_failed_event(self):
        manager = DebugManager(WorkflowRuntime())
        listener = project([{'id': 'receive', 'name': 'Receive', 'type': 'basic', 'config': {'operation': 'sqs_receive'}},
                            {'id': 'boom', 'name': 'Boom', 'type': 'throw', 'config': {'message': 'bad'}},
                            {'id': 'end', 'name': 'End', 'type': 'end'}],
                           [{'id': 'a', 'source': 'receive', 'target': 'boom'}, {'id': 'b', 'source': 'boom', 'target': 'end'}])
        session = manager.start(listener, 'main', {}, {}, {}, [], pause_on_error=False)['sessionId']
        self.assertEqual((await manager.trigger_event(session, {'n': 1}))['status'], 'listening')
        view = await manager.trigger_event(session, {'n': 2})
        self.assertEqual(view['status'], 'listening')
        self.assertEqual(sum('Event received' in entry['message'] for entry in view['logs']), 2)

    async def test_breakpoints_that_cannot_pause_are_reported(self):
        manager = DebugManager(WorkflowRuntime())
        session = manager.start(THROWING, 'main', {}, {}, {}, [],
                                breakpoint_rules=[{'task_id': 'main', 'activity_id': 'missing'}])['sessionId']
        messages = [entry['message'] for entry in manager.sessions[session]['logs'] if entry.get('level') == 'WARN']
        self.assertTrue(any('will not pause' in message for message in messages), messages)


if __name__ == '__main__':
    unittest.main()
