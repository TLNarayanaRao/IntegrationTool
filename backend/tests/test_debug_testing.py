import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from app.debugger import DebugManager
from app.models import DebugAction, Project
from app.runtime import WorkflowRuntime


class DebugTestingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.runtime = WorkflowRuntime()
        self.manager = DebugManager(self.runtime)
        self.project = Project(id='debug-test', name='Debug Test', tasks=[{
            'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': [
                {'id': 'start', 'name': 'Start', 'type': 'start'},
                {'id': 'log', 'name': 'Log', 'type': 'log', 'config': {
                    'message': '${input.message}', 'inputMappings': {'payload': '${last.payload}'}}},
                {'id': 'end', 'name': 'End', 'type': 'end'}],
            'transitions': [{'id': 'a', 'source': 'start', 'target': 'log'},
                            {'id': 'b', 'source': 'log', 'target': 'end'}]}])
        self.session = self.manager.start(self.project, 'main', {'message': 'original'}, {}, {}, [])['sessionId']

    async def test_paused_snapshot_only_reused_when_unchanged(self):
        import httpx
        from app import main
        url = '/api/debug/' + self.session
        with patch.object(main, 'debugger', self.manager):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://studio.test') as client:
                token = (await client.get(url)).json()['pauseToken']
                self.assertTrue(token)
                old = {'known_pause': token}
                unchanged = await client.get(url, params=old)
                self.assertEqual((unchanged.status_code, unchanged.content), (204, b''))
                await self.manager.action(self.session, 'evaluate', {'expression': '${input.message}'})
                fresh = (await client.get(url, params=old)).json()
                self.assertEqual(fresh['lastEvaluation']['value'], 'original')
                self.assertNotEqual(fresh['pauseToken'], token)
                view = await self.manager.action(self.session, 'configure', {'watches': ['${input.message}']})
                self.assertIsNone(view['pauseToken'])
                self.assertEqual((await client.get(url, params=old)).status_code, 200)
                await self.manager.action(self.session, 'continue')
                self.assertEqual((await client.get(url, params=old)).json()['status'], 'completed')

    async def rules(self, *rules):
        action = DebugAction(action='configure', breakpoint_rules=list(rules))
        return await self.manager.action(self.session, action.action, action.model_dump(exclude={'action'}, exclude_unset=True))

    async def test_before_and_after_breakpoints_do_not_repeat_the_activity(self):
        await self.rules(*[dict(task_id='main', activity_id='log', phase=phase) for phase in ('before', 'after')])
        before = await self.manager.action(self.session, 'continue')
        self.assertEqual((before['status'], before['currentActivityId'], before['pausePhase']), ('paused', 'log', 'before'))
        self.assertNotIn('log', before['activityOutputs'])
        after = await self.manager.action(self.session, 'continue')
        self.assertEqual((after['status'], after['currentActivityId'], after['pausePhase']), ('paused', 'log', 'after'))
        self.assertIn('log', after['activityOutputs'])
        with self.assertRaisesRegex(ValueError, 'before an activity executes'):
            await self.manager.action(self.session, 'mock_step', {'activity_id': 'log', 'value': {}})
        finished = await self.manager.action(self.session, 'step_over')
        self.assertEqual(finished['status'], 'completed')
        self.assertEqual(sum(entry.get('activityId') == 'log' and entry['message'].startswith('Activity started:') for entry in finished['logs']), 1)

    async def test_after_call_and_child_breakpoints_keep_task_scope(self):
        task = self.project.tasks[0]
        child = task.model_copy(deep=True, update={'id': 'child', 'name': 'Child', 'kind': 'subtask'})
        self.project.tasks.append(child)
        task.activities.insert(1, type(task.activities[0])(id='call', name='Call', type='call_task', config={'taskId':'child'}))
        task.transitions[0].target = 'call'
        task.transitions.append(type(task.transitions[0])(id='c', source='call', target='log'))
        await self.rules(dict(task_id='child', activity_id='log'), dict(task_id='main', activity_id='call', phase='after'))
        child_pause = await self.manager.action(self.session, 'continue')
        self.assertEqual((child_pause['currentTaskId'], child_pause['currentActivityId']), ('child', 'log'))
        after_call = await self.manager.action(self.session, 'continue')
        self.assertEqual((after_call['currentTaskId'], after_call['currentActivityId'], after_call['pausePhase']), ('main', 'call', 'after'))
        self.assertEqual((await self.manager.action(self.session, 'continue'))['status'], 'completed')

    async def test_logpoints_and_breakpoints_count_only_matching_visits(self):
        task = self.project.tasks[0]
        task.transitions.append(type(task.transitions[0])(id='loop', source='log', target='log', type='success_condition', condition='${vars.count} < 3'))
        task.transitions[1].type = 'success_no_match'
        await self.rules(dict(task_id='main', activity_id='log', phase='after', mode='log', every=2, log_expression='${vars.count}'),
                         dict(task_id='main', activity_id='log', phase='before', condition='${vars.count} > 0', every=2))
        execute = self.runtime.execute_with_policy

        async def count_activity(activity, context):
            if activity.id == 'log':
                context['vars']['count'] = context['vars'].get('count', 0) + 1
            else:
                context['vars'].setdefault('count', 0)
            return await execute(activity, context)

        with patch.object(self.runtime, 'execute_with_policy', side_effect=count_activity):
            paused = await self.manager.action(self.session, 'continue')
            self.assertEqual((paused['currentActivityId'], paused['pausePhase']), ('log', 'before'))
            self.assertEqual(paused['variables']['vars']['count'], 2)
            self.assertEqual([entry['message'] for entry in paused['logs'] if entry['message'].startswith('Logpoint')],
                             ['Logpoint after Log (match 2): 2'])
            self.assertEqual({hit['phase']: hit['count'] for hit in paused['breakpointHits']}, {'before': 2, 'after': 2})
            completed = await self.manager.action(self.session, 'continue_without_breakpoints')
            self.assertEqual(completed['status'], 'completed')
            self.assertEqual(completed['breakpointHits'], paused['breakpointHits'])

    async def test_listener_after_rule_pauses_at_intake_and_rearms(self):
        project = Project(id='listener', name='Listener', tasks=[{'id': 'main', 'name': 'Main', 'kind': 'starter',
            'activities': [{'id': 'receive', 'name': 'Receive', 'type': 'basic', 'config': {'operation': 'sqs_receive'}},
                           {'id': 'end', 'name': 'End', 'type': 'end'}],
            'transitions': [{'id': 'edge', 'source': 'receive', 'target': 'end'}]}])
        session = self.manager.start(project, 'main', {}, {}, {}, [], breakpoint_rules=[
            {'task_id': 'main', 'activity_id': 'receive', 'phase': 'after'}])['sessionId']
        paused = await self.manager.trigger_event(session, {'orderId': 7})
        self.assertEqual((paused['status'], paused['currentActivityId'], paused['pausePhase']), ('paused', 'receive', 'after'))
        self.assertEqual(paused['variables']['last'], {'orderId': 7})
        resumed = await self.manager.action(session, 'continue')
        self.assertEqual(resumed['status'], 'listening')
        self.assertEqual(resumed['output'], {'orderId': 7})
        self.assertEqual(resumed['breakpointHits'][0]['count'], 1)

    async def test_listener_jobs_tag_runtime_messages_with_independent_ids(self):
        project = Project(id='log-scope', name='Log Scope', tasks=[{'id': 'main', 'name': 'Main', 'kind': 'starter',
            'activities': [{'id': 'receive', 'name': 'Receive', 'type': 'basic', 'config': {'operation': 'sqs_receive'}},
                           {'id': 'log', 'name': 'Check Order', 'type': 'log', 'config': {'level': 'WARN', 'message': 'Check order'}},
                           {'id': 'end', 'name': 'End', 'type': 'end'}],
            'transitions': [{'id': 'first', 'source': 'receive', 'target': 'log'},
                            {'id': 'second', 'source': 'log', 'target': 'end'}]}])
        session = self.manager.start(project, 'main', {}, {}, {}, [])['sessionId']
        await self.manager.trigger_event(session, {'orderId': 10})
        view = await self.manager.trigger_event(session, {'orderId': 11})
        warnings = [entry for entry in view['logs'] if entry['level'] == 'WARN']
        self.assertEqual([(entry['sessionId'], entry['debugJob'], entry['taskId'], entry['activityId']) for entry in warnings],
                         [(session, 1, 'main', 'log'), (session, 2, 'main', 'log')])
        self.assertEqual([(entry['debugJob'], entry['threadId']) for entry in warnings],
                         [(entry['debugJob'], entry['threadId']) for entry in view['logs'] if entry.get('kind') == 'event'])

    async def test_shared_variables_survive_only_in_their_scope_and_test_bench_cannot_write_them(self):
        scopes = ('job', 'application')
        body = [{'id': f'{verb}-{scope}', 'name': f'{verb}-{scope}', 'type': 'basic', 'config': {
            'operation': f'{verb}_shared_variable', 'name': 'order', 'scope': scope,
            **({'inputMappings': {'value': '${input.orderId}'}} if verb == 'set' else {'default': 'unset'}),
        }} for verb in ('get', 'set') for scope in scopes]

        def task(task_id, kind, activities):
            return {'id': task_id, 'name': task_id, 'kind': kind, 'activities': activities,
                    'transitions': [{'id': f'{task_id}-{i}', 'source': a['id'], 'target': b['id']}
                                    for i, (a, b) in enumerate(zip(activities, activities[1:]))]}

        project = Project(id='shared-listener', name='Shared Listener', tasks=[
            task('main', 'starter', [
                {'id': 'receive', 'name': 'Receive', 'type': 'basic', 'config': {'operation': 'sqs_receive'}},
                *body, {'id': 'call', 'name': 'Call', 'type': 'call_task', 'config': {
                    'taskId': 'child', 'inputMappings': {'payload': '${input}'}}},
                {'id': 'end', 'name': 'End', 'type': 'end'},
            ]),
            task('child', 'subtask', [
                {'id': 'start', 'name': 'Start', 'type': 'start'},
                *[{**item, 'id': f"child-{item['id']}"} for item in body[2:]],
                {'id': 'child-end', 'name': 'End', 'type': 'end'},
            ]),
        ])
        session = self.manager.start(project, 'main', {}, {}, {}, ['call'], environment='dev')['sessionId']
        first = await self.manager.trigger_event(session, {'orderId': 1})
        self.assertEqual(first['currentActivityId'], 'call')
        self.assertEqual(first['sharedVariables'], {scope: {'order': 1} for scope in scopes})
        for activity_id in ('set-job', 'set-application', 'call'):
            preview = await self.manager.action(session, 'test_activity', {
                'activity_id': activity_id, 'value': {'orderId': 99},
            })
            self.assertEqual(preview['lastActivityTest']['status'], 'passed', preview['lastActivityTest'])
            self.assertEqual(preview['lastActivityTest']['output']['value'], 99)
            self.assertEqual(preview['sharedVariables'], first['sharedVariables'])

        listening = await self.manager.action(session, 'continue')
        self.assertEqual(listening['status'], 'listening')
        self.assertEqual(listening['sharedVariables'], {'job': {}, 'application': {'order': 1}})
        second = await self.manager.trigger_event(session, {'orderId': 2})
        self.assertEqual(second['activityOutputs']['get-job']['output']['value'], 'unset')
        self.assertEqual(second['activityOutputs']['get-application']['output']['value'], 1)
        self.assertEqual(second['sharedVariables'], {scope: {'order': 2} for scope in scopes})
        stopped = await self.manager.stop(session)
        self.assertEqual(stopped['sharedVariables'], {scope: {} for scope in scopes})

    async def test_application_restart_isolates_late_writes_from_a_stopping_job(self):
        store = self.runtime.shared_variables
        application = (self.project.id, 'dev', None)
        old_state = store.bind_application(self.project.id)
        store.access('set_shared_variable', {'name': 'order'}, 1, application=application, job={}, application_state=old_state)
        store.clear_application(self.project.id)
        store.access('set_shared_variable', {'name': 'order'}, 2, application=application, job={}, application_state=old_state)
        current = store.access('get_shared_variable', {'name': 'order', 'default': 'unset'}, None,
                               application=application, job={})
        self.assertEqual(current['value'], 'unset')

    async def test_whole_payload_replacement_and_null(self):
        for value in ([1, 2], 'text', None, {'id': 3}):
            options = DebugAction(action='set_value', path='input', value=value).model_dump(exclude={'action'}, exclude_unset=True)
            view = await self.manager.action(self.session, 'set_value', options)
            self.assertEqual(view['variables']['input'], value)
            self.assertEqual(view['variables']['last'], {'message': 'original'})

    async def test_nested_edit_does_not_mutate_aliased_last(self):
        view = await self.manager.action(self.session, 'set_value', {'path': 'input.message', 'value': 'changed'})
        self.assertEqual(view['variables']['input']['message'], 'changed')
        self.assertEqual(view['variables']['last']['message'], 'original')

    async def test_preview_resolves_mappings_then_literal_field_overrides(self):
        with patch.object(self.runtime, 'execute_with_policy', new_callable=AsyncMock) as execute:
            view = await self.manager.action(self.session, 'preview_activity', {
                'activity_id': 'log', 'value': {'message': 'test', 'payload': [1, 2]},
                'fields': {'message': 'literal ${not.resolved}'}})
            execute.assert_not_awaited()
        result = view['lastActivityTest']
        self.assertEqual(result['resolvedInputs']['payload'], [1, 2])
        self.assertEqual(result['resolvedInputs']['message'], 'literal ${not.resolved}')
        self.assertEqual(view['currentActivityId'], 'start')

    async def test_single_activity_assertions_and_history(self):
        view = await self.manager.action(self.session, 'test_activity', {
            'activity_id': 'start', 'value': {'count': 3}, 'assertion': '${last.count} > 0'})
        self.assertEqual(view['lastActivityTest']['status'], 'passed')
        self.assertEqual(view['lastActivityTest']['output'], {'count': 3})
        self.assertEqual(view['currentActivityId'], 'start')
        self.assertEqual(view['variables']['input'], {'message': 'original'})
        view = await self.manager.action(self.session, 'test_activity', {
            'activity_id': 'start', 'value': {'count': 0}, 'assertion': '${last.count} > 0'})
        self.assertEqual(view['lastActivityTest']['status'], 'assertion_failed')
        self.assertEqual(len(view['testHistory']), 2)

    async def test_mock_steps_without_executing_activity(self):
        with patch.object(self.runtime, 'execute_with_policy', new_callable=AsyncMock) as execute:
            view = await self.manager.action(self.session, 'mock_step', {'activity_id': 'start', 'value': None})
            execute.assert_not_awaited()
        self.assertEqual(view['currentActivityId'], 'log')
        self.assertIsNone(view['variables']['last'])

    async def test_failed_test_does_not_fail_paused_workflow(self):
        with patch.object(self.runtime, 'execute_with_policy', new_callable=AsyncMock, side_effect=RuntimeError('test failure')):
            view = await self.manager.action(self.session, 'test_activity', {'activity_id': 'log', 'value': {}})
        self.assertEqual(view['lastActivityTest']['error'], 'test failure')
        self.assertEqual(view['status'], 'paused')
        self.assertEqual(view['currentActivityId'], 'start')

    async def test_timeout_leaves_session_available(self):
        async def slow_activity(*args):
            await asyncio.sleep(10)
        with patch.object(self.runtime, 'execute_with_policy', side_effect=slow_activity):
            view = await self.manager.action(self.session, 'test_activity', {
                'activity_id': 'log', 'value': {}, 'timeout_seconds': 0.1})
        self.assertEqual(view['lastActivityTest']['status'], 'failed')
        self.assertEqual(view['lastActivityTest']['error'], 'TimeoutError')
        self.assertEqual(view['status'], 'paused')
        self.assertFalse(self.manager.sessions[self.session]['_testing'])

    async def test_activity_selection_is_scoped_to_selected_process(self):
        self.project.tasks.append(type(self.project.tasks[0])(id='child', name='Child', kind='subtask', activities=[
            {'id': 'start', 'type': 'start', 'name': 'Child Start'},
            {'id': 'log', 'type': 'log', 'name': 'Child Log', 'config': {'message': '${context.taskId}'}}]))
        view = await self.manager.action(self.session, 'preview_activity', {
            'task_id': 'child', 'activity_id': 'log', 'value': {'child': True}})
        self.assertEqual(view['lastActivityTest']['taskId'], 'child')
        self.assertEqual(view['lastActivityTest']['resolvedInputs']['message'], 'child')
        self.assertEqual(view['currentTaskId'], 'main')
        view = await self.manager.action(self.session, 'test_activity', {
            'task_id': 'child', 'activity_id': 'start', 'value': [1, 2]})
        self.assertEqual(view['lastActivityTest']['output'], [1, 2])
        self.assertEqual(view['currentTaskId'], 'main')
        with self.assertRaisesRegex(ValueError, 'currently paused'):
            await self.manager.action(self.session, 'mock_step', {
                'task_id': 'child', 'activity_id': 'start', 'value': {}})
        with self.assertRaisesRegex(ValueError, 'process was not found'):
            await self.manager.action(self.session, 'preview_activity', {
                'task_id': 'missing', 'activity_id': 'start'})


if __name__ == '__main__':
    unittest.main()
