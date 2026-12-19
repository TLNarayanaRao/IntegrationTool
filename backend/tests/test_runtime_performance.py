import asyncio
import unittest

from app.models import Activity, ProcessDefinition, Project, Transition
from app.runtime import WorkflowRuntime


class CountingTransitions(list):
    visits = 0

    def __iter__(self):
        for transition in super().__iter__():
            self.visits += 1
            yield transition


class RuntimePerformanceTests(unittest.TestCase):
    def test_live_activity_snapshot_is_project_scoped_and_cleared_on_stop(self):
        async def test():
            entered = asyncio.Event()
            class WaitingRuntime(WorkflowRuntime):
                async def execute_with_policy(self, activity, context):
                    entered.set()
                    await asyncio.Future()

            runtime = WaitingRuntime()
            process = ProcessDefinition(id='process',name='My-Task',activities=[Activity(id='start',name='Start',type='start')])
            task = asyncio.create_task(runtime.run(process, {'secret':'not published'}, project=Project(id='workspace',name='Workspace')))
            await asyncio.wait_for(entered.wait(), 1)
            activity, = runtime.active_activities('workspace')
            self.assertEqual((activity['taskName'],activity['activityName']),('My-Task','Start'))
            self.assertNotIn('secret', str(activity))
            self.assertEqual(runtime.active_activities('other'), [])
            snapshot = runtime.execution_snapshot('workspace')
            self.assertEqual(snapshot['status'], 'running')
            self.assertTrue(any('Activity started' in entry['message'] for entry in snapshot['logs']))
            self.assertIsNone(runtime.execution_snapshot('other'))
            task.cancel()
            with self.assertRaises(asyncio.CancelledError): await task
            self.assertEqual(runtime.active_activities('workspace'), [])
            self.assertIsNone(runtime.execution_snapshot('workspace'))
        asyncio.run(test())

    def test_execution_polling_limits_history_without_mutating_full_response(self):
        import httpx
        from unittest.mock import patch
        from app import main

        async def check():
            row = dict(runId='run', activityTimings=[{'durationMs': 2}], activityOutputs={'old': 'payload'},
                       taskOutputs={'private': 'history'}, sapIDoc={'number': '01'})
            state = dict(status='completed', logs=[], activityOutputs={'now': 1}, taskOutputs={'task': 2},
                         lastExecution=row, executions=[row])
            url = '/api/projects/perf-test/runtime-state'
            with patch.object(main, 'runtime_states', {'perf-test': state}), patch.object(main, 'get_project', return_value=True):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://studio.test') as client:
                    live = (await client.get(url + '?detail=live')).json()
                    analytics = (await client.get(url + '?detail=analytics')).json()
                    full = (await client.get(url)).json()
                    self.assertEqual(live['activityOutputs'], {'now': 1})
                    self.assertEqual(live['taskOutputs'], {'task': 2})
                    self.assertEqual(analytics, {'executions': [live['lastExecution']]})
                    self.assertEqual(live['executions'], analytics['executions'])
                    self.assertNotIn('history', str(analytics))
                    self.assertNotIn('payload', str(analytics))
                    self.assertEqual(live['lastExecution']['sapIDoc'], {'number': '01'})
                    self.assertEqual(live['lastExecution']['activityTimings'], [{'durationMs': 2}])
                    self.assertEqual(full, state)
                    self.assertEqual(full['executions'][0]['activityOutputs']['old'], 'payload')
                    self.assertEqual((await client.get(url + '?detail=pending')).json(), {'status': 'completed'})
                    state.update(status='running', activityOutputs={'a': {'input': 'large', 'output': 5}})
                    pending = (await client.get(url + '?detail=pending')).json()
                    self.assertEqual(pending['activityOutputs'], {'a': {'output': 5}})
                    self.assertEqual(pending['taskOutputs'], {})
                    self.assertEqual(state['activityOutputs']['a']['input'], 'large')
        asyncio.run(check())

    def test_execution_response_preserves_framework_encoding(self):
        import json
        from decimal import Decimal
        from fastapi.responses import JSONResponse
        from app.main import _execution_response
        rows = [{'key': i, 'data': [False, None, 'text']} for i in range(10000)]
        response = _execution_response({'rows': rows})
        self.assertIsInstance(response, JSONResponse)
        self.assertEqual(json.loads(response.body)['rows'], rows)
        for item in ({'data': b'text'}, {'nested': [{'_sa_instance_state': 1}]}):
            self.assertIs(_execution_response(item), item)
        # Decimals are written as exact JSON numbers (FastAPI's encoder would round them through float).
        exact = _execution_response({'cost': Decimal('12345678901234567.89')})
        self.assertEqual(exact.body, b'{"cost":12345678901234567.89}')

    def test_large_schema_arrays_validate_every_row_and_keep_indexes(self):
        from app.schema_validation import schema_errors, ValidationBudgetExceeded
        rows = [{'id': 1}] * 100000
        shape = {'type': 'array', 'items': {'type': 'object'}}
        schema = {'properties': {'before': shape, 'after': shape}}
        self.assertEqual(schema_errors({'before': rows, 'after': rows}, schema), [])
        errors = schema_errors({'before': rows, 'after': [*rows, False]}, schema)
        self.assertEqual(len(errors), 1)
        self.assertTrue(errors[0].startswith('after.100000:'), errors)
        with self.assertRaisesRegex(ValidationBudgetExceeded, 'smaller batch'):
            schema_errors([None] * 1000001, shape)
        self.assertEqual(len(schema_errors([False] * 100, shape)), 20)

    def test_array_fast_path_preserves_draft_and_complex_item_constraints(self):
        from app.schema_validation import schema_errors
        self.assertEqual(schema_errors(['first', 1], {'prefixItems': [{'type': 'string'}],
                                                       'items': {'type': 'integer'}}), [])
        self.assertTrue(schema_errors([True], {'items': {'type': 'integer'}}))
        self.assertTrue(schema_errors([{}], {'items': {'type': 'object', 'required': ['id']}}))
        self.assertEqual(schema_errors(['a', 1], {'items': {'type': ['string', 'number']}}), [])

    def test_long_process_indexes_transitions_once_instead_of_scanning_each_step(self):
        count = 250
        process = ProcessDefinition(
            id='large', name='Large',
            activities=[Activity(id=str(i), name=str(i), type='start' if i == 0 else 'end' if i == count - 1 else 'basic', config={'operation': 'empty'}) for i in range(count)],
            transitions=[Transition(id=str(i), source=str(i), target=str(i + 1)) for i in range(count - 1)],
        )
        transitions = CountingTransitions(process.transitions)
        process.transitions = transitions
        runtime = WorkflowRuntime()
        result = asyncio.run(runtime.run(process, {}, project=Project(id='long-process',name='Long-Process')))
        self.assertEqual(result.status, 'completed')
        self.assertIsNone(runtime.execution_snapshot('long-process'))
        self.assertIn(str(count - 1), result.activity_outputs)
        self.assertLessEqual(transitions.visits, len(transitions) * 10)


if __name__ == '__main__':
    unittest.main()
