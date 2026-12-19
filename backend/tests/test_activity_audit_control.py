"""Regression tests from the control-flow / process-state activity audit."""
import asyncio
import json
import sys
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import MagicMock

from app.faults import MinaFault
from app.models import Activity, ProcessDefinition, Project, SharedVariable, TaskVariable, Transition
from app.runtime import WorkflowRuntime
from app.variable_state import SharedVariables


def act(identifier, kind='basic', operation='empty', **config):
    return Activity(id=identifier, type=kind, name=identifier.title(), config={'operation': operation, **config})


def edge(identifier, source, target, kind='success'):
    return Transition(id=identifier, source=source, target=target, type=kind)


def chain(*activities, extra=(), transitions=(), **process):
    links = [edge(f't{index}', a.id, b.id) for index, (a, b) in enumerate(zip(activities, activities[1:]))]
    return ProcessDefinition(id='p', name='P', activities=[*activities, *extra], transitions=[*links, *transitions], **process)


def run(process, payload=None, **kwargs):
    return asyncio.run(asyncio.wait_for(WorkflowRuntime().run(process, payload or {}, **kwargs), 30))


class TaskAndSharedVariableDecimalTests(unittest.TestCase):
    def test_assign_accepts_exact_decimal_for_number_variable(self):
        process = chain(act('start', 'start'), act('assign', 'basic', 'assign', variable='amount', value=Decimal('10.10')),
                        act('read', 'basic', 'get_process_variable', variable='amount'), act('end', 'end'),
                        task_variables=[TaskVariable(name='amount', data_type='number', value=0)])
        result = run(process)
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual(result.output, {'name': 'amount', 'value': Decimal('10.10')})

    def test_decimal_is_not_an_integer_or_non_finite_number(self):
        for name, data_type, value in (('count', 'integer', Decimal('3')), ('amount', 'number', Decimal('NaN'))):
            with self.subTest(data_type=data_type):
                process = chain(act('start', 'start'), act('assign', 'basic', 'assign', variable=name, value=value),
                                act('end', 'end'), task_variables=[TaskVariable(name=name, data_type=data_type, value=0)])
                self.assertEqual(run(process).status, 'failed')

    def test_set_shared_variable_accepts_exact_decimal_for_number_declaration(self):
        declaration = SharedVariable(id='rate', name='rate', data_type='number', value=0)
        result = SharedVariables().access('set_shared_variable', {'sharedVariableId': 'rate', 'value': Decimal('0.075')}, None,
                                          application=('p', 'local', None), job={}, declarations=[declaration])
        self.assertEqual(result, {'name': 'rate', 'value': Decimal('0.075')})


class CatchSelectionTests(unittest.TestCase):
    def handlers(self, *catches):
        extra, transitions = [], []
        for index, catch in enumerate(catches):
            extra += [catch, act(f'{catch.id}end', 'end', 'end', inputMappings={'result': catch.id})]
            transitions.append(edge(f'c{index}', catch.id, f'{catch.id}end'))
        return extra, transitions

    def test_specific_catch_wins_over_catch_all_listed_first(self):
        extra, transitions = self.handlers(act('all', 'catch', 'catch', catchAll=True),
                                           act('specific', 'catch', 'catch', catchAll=False, errorType='BizFault'))
        process = chain(act('start', 'start'), act('boom', 'throw', 'throw', errorType='BizFault', message='x'),
                        act('end', 'end'), extra=extra, transitions=transitions)
        result = run(process)
        self.assertEqual((result.status, result.output), ('completed', {'result': 'specific'}), result.logs)

    def test_catch_all_still_handles_unmatched_fault(self):
        extra, transitions = self.handlers(act('all', 'catch', 'catch', catchAll=True),
                                           act('specific', 'catch', 'catch', catchAll=False, errorType='BizFault'))
        process = chain(act('start', 'start'), act('boom', 'throw', 'throw', errorType='Other', message='x'),
                        act('end', 'end'), extra=extra, transitions=transitions)
        self.assertEqual(run(process).output, {'result': 'all'})

    def test_unset_catch_all_with_type_filter_only_catches_that_type(self):
        extra, transitions = self.handlers(act('specific', 'catch', 'catch', errorType='BizFault'))
        process = chain(act('start', 'start'), act('boom', 'throw', 'throw', errorType='Other', message='x'),
                        act('end', 'end'), extra=extra, transitions=transitions)
        self.assertEqual(run(process).status, 'failed')
        process = chain(act('start', 'start'), act('boom', 'throw', 'throw', errorType='BizFault', message='x'),
                        act('end', 'end'), extra=extra, transitions=transitions)
        self.assertEqual(run(process).output, {'result': 'specific'})


class CallSubTaskFaultTests(unittest.TestCase):
    def project(self, task_id):
        return Project.model_validate({'id': 'pr', 'name': 'PR', 'tasks': [
            {'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': [
                {'id': 'start', 'name': 'Start', 'type': 'start'},
                {'id': 'call', 'name': 'Call', 'type': 'call_task', 'config': {'taskId': task_id}},
                {'id': 'end', 'name': 'End', 'type': 'end'},
                {'id': 'typed', 'name': 'Typed', 'type': 'catch', 'config': {'catchAll': False, 'errorType': 'ChildFault'}},
                {'id': 'typedEnd', 'name': 'Typed End', 'type': 'end'},
                {'id': 'all', 'name': 'All', 'type': 'catch', 'config': {'catchAll': True}},
                {'id': 'allEnd', 'name': 'All End', 'type': 'end'}],
             'transitions': [{'id': 'a', 'source': 'start', 'target': 'call'}, {'id': 'b', 'source': 'call', 'target': 'end'},
                             {'id': 'c', 'source': 'typed', 'target': 'typedEnd'}, {'id': 'd', 'source': 'all', 'target': 'allEnd'}]},
            {'id': 'child', 'name': 'Child', 'kind': 'subtask', 'activities': [
                {'id': 'start', 'name': 'Start', 'type': 'start'},
                {'id': 'fail', 'name': 'Fail', 'type': 'throw',
                 'config': {'errorType': 'ChildFault', 'code': 'C1', 'message': 'child failed', 'details': '{"order": 7}'}},
                {'id': 'end', 'name': 'End', 'type': 'end'}],
             'transitions': [{'id': 'a', 'source': 'start', 'target': 'fail'}, {'id': 'b', 'source': 'fail', 'target': 'end'}]}]})

    def test_parent_catch_receives_sub_task_fault_not_job_summary(self):
        project = self.project('child')
        result = asyncio.run(WorkflowRuntime().run(project.tasks[0], {}, project=project))
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual({key: result.output[key] for key in ('type', 'code', 'message', 'details', 'activityId')},
                         {'type': 'ChildFault', 'code': 'C1', 'message': 'child failed', 'details': {'order': 7}, 'activityId': 'call'})

    def test_missing_sub_task_is_task_not_found(self):
        project = self.project('missing')
        result = asyncio.run(WorkflowRuntime().run(project.tasks[0], {}, project=project))
        self.assertEqual((result.output['type'], result.output['message']), ('TASK_NOT_FOUND', "Sub Task 'missing' was not found"))


class ConfirmFaultTypeTests(unittest.TestCase):
    def confirm(self, runtime, **config):
        process = chain(act('start', 'start'), act('confirm', 'confirm', 'acknowledge', **config), act('end', 'end'),
                        extra=[act('all', 'catch', 'catch', catchAll=True), act('caught', 'end', 'end')],
                        transitions=[edge('c', 'all', 'caught')])
        return asyncio.run(runtime.run(process, {}))

    def test_missing_or_unknown_handle_is_acknowledgement_not_found(self):
        runtime = WorkflowRuntime()
        self.assertEqual(self.confirm(runtime).output['type'], 'ACKNOWLEDGEMENT_NOT_FOUND')
        self.assertEqual(self.confirm(runtime, ackId='unknown').output['type'], 'ACKNOWLEDGEMENT_NOT_FOUND')
        with self.assertRaises(RuntimeError):  # direct callers still see RuntimeError
            asyncio.run(runtime.confirm_messages('unknown'))

    def test_broker_rejection_is_acknowledgement_failed(self):
        runtime = WorkflowRuntime()

        def broken():
            raise RuntimeError('broker unavailable')
        token = runtime.register_acknowledgement('kafka', 'm1', broken, MagicMock())
        output = self.confirm(runtime, ackId=token).output
        self.assertEqual((output['type'], output['message']), ('ACKNOWLEDGEMENT_FAILED', 'broker unavailable'))


class TimerTimezoneTests(unittest.TestCase):
    def test_naive_date_time_uses_selected_utc_zone(self):
        process = chain(act('start', 'start'), act('timer', 'timer', 'schedule', runOnceOnLocalStart=False,
                                                   scheduledDateTime='2000-01-01T00:00', timezone='UTC'), act('end', 'end'))
        result = run(process)
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual(datetime.fromisoformat(result.output['scheduledTime']), datetime(2000, 1, 1, tzinfo=timezone.utc))

    def test_naive_date_time_defaults_to_machine_local_zone(self):
        process = chain(act('start', 'start'), act('timer', 'timer', 'schedule', runOnceOnLocalStart=False,
                                                   scheduledDateTime='2000-01-01T00:00'), act('end', 'end'))
        expected = datetime(2000, 1, 1).astimezone().astimezone(timezone.utc)
        self.assertEqual(datetime.fromisoformat(run(process).output['scheduledTime']), expected)


class ExternalCommandInputTests(unittest.TestCase):
    def test_object_standard_input_is_sent_as_json(self):
        command = f'"{sys.executable}" -c "import sys; sys.stdout.write(sys.stdin.read())"'
        process = chain(act('start', 'start'),
                        act('cmd', 'basic', 'external_command', command=command, timeoutSeconds=60,
                            inputMappings={'input': '${input}'}), act('end', 'end'))
        result = run(process, {'name': 'café', 'amount': Decimal('1.10')})
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual(json.loads(result.output['output'], parse_float=Decimal), {'name': 'café', 'amount': Decimal('1.10')})


if __name__ == '__main__':
    unittest.main()
