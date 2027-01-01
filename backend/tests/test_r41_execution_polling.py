"""Studio refreshes a session more than once a second; large outputs must be sent once, not every time."""
import asyncio
import json
import threading
import unittest
from unittest.mock import patch

import httpx

from app import main
from app.models import Project

ROWS = [{'id': index, 'text': 'x' * 50} for index in range(2000)]


def project(shared=()):
    return Project.model_validate({
        'id': 'r41-poll', 'name': 'R41', 'active_environment': 'local', 'properties': {'local': []}, 'shared_variables': list(shared),
        'tasks': [{'id': 't', 'name': 'Orders', 'kind': 'subtask', 'activities': [
            {'id': 's', 'type': 'start', 'name': 'Start', 'position': {'x': 0, 'y': 0}, 'config': {}},
            {'id': 'l', 'type': 'log', 'name': 'Log', 'position': {'x': 0, 'y': 0}, 'config': {'message': 'm'}},
            {'id': 'e', 'type': 'end', 'name': 'End', 'position': {'x': 0, 'y': 0}, 'config': {}}],
            'transitions': [{'id': '1', 'source': 's', 'target': 'l'}, {'id': '2', 'source': 'l', 'target': 'e'}]}]})


class Polling(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://127.0.0.1')
        self.session = main.debugger.start(project(), 't', {'rows': ROWS}, {}, {}, ['l'])['sessionId']
        self.state = main.debugger.sessions[self.session]
        await main.debugger.action(self.session, 'continue')

    async def asyncTearDown(self):
        main.debugger.sessions.pop(self.session, None)
        await self.client.aclose()

    async def get(self, known=''):
        return await self.client.get(f'/api/debug/{self.session}', params={'known': known})

    async def test_an_unchanged_session_is_sent_once(self):
        first = (await self.get()).json()
        self.assertEqual(first['status'], 'paused')
        self.assertEqual((await self.get(first['stateToken'])).status_code, 204)
        self.state['logs'].append({'level': 'INFO', 'message': 'new'})
        changed = await self.get(first['stateToken'])
        self.assertEqual(changed.status_code, 200)
        await main.debugger.action(self.session, 'continue')
        ended = await self.get(changed.json()['stateToken'])
        self.assertEqual(ended.json()['status'], 'completed')
        self.assertEqual((await self.get(ended.json()['stateToken'])).status_code, 204)

    async def test_a_listening_session_is_sent_again_only_after_an_event(self):
        self.state.update(status='listening', listenerMode=True, endpoints=[{'status': 'ready'}])
        token = main.debugger.state_token(self.state)
        self.assertEqual((await self.get(token)).status_code, 204)
        self.state['endpoints'][0]['status'] = 'reconnecting'
        self.assertEqual((await self.get(token)).status_code, 200)

    async def test_values_that_change_without_a_log_entry_are_always_sent(self):
        for change in ({'status': 'running'}, {'watches': ['${input}']}, {'_testing': True},
                       {'project': project([{'name': 'total', 'data_type': 'integer', 'value': 0}])}):
            with self.subTest(change=list(change)):
                self.assertIsNone(main.debugger.state_token({**self.state, **change}))

    def batch(self):
        row = {'key': 'k', 'name': 'Orders', 'packagePath': '', 'status': 'listening', 'subtask': False, 'sessionId': self.session}
        other = {'key': 'k2', 'name': 'Other', 'packagePath': '', 'status': 'starting', 'subtask': False}
        return {'id': 'b', 'mode': 'debug', 'tasks': {'t': row, 'u': other}, 'listeners': {}}

    async def test_a_batch_is_sent_once_and_again_when_another_task_changes(self):
        batch = self.batch()
        with patch.dict(main.execution_batches, {'r41-poll': batch}):
            async def get(known=''):
                return await self.client.get('/api/projects/r41-poll/execution-batch/b', params={'task_id': 't', 'known': known})
            first = (await get()).json()
            self.state.pop('_lastSeen', None)
            self.assertEqual((await get(first['stateToken'])).status_code, 204)
            self.assertIn('_lastSeen', self.state, 'a session that Studio still shows must not expire')
            batch['tasks']['u']['status'] = 'failed'
            self.assertEqual((await get(first['stateToken'])).status_code, 200)

    async def test_a_run_listener_is_sent_once_and_again_after_an_event(self):
        waiting = {'status': 'listening', 'logs': [{'time': '1', 'message': 'ready'}], 'endpoints': [], 'activityOutputs': {'a': ROWS}, 'executions': [], 'lastExecution': None}
        with patch.dict(main.runtime_states, {'r41-poll': waiting}), patch.object(main, 'get_project', lambda *_args, **_kwargs: project()):
            async def get(known=''):
                return await self.client.get('/api/projects/r41-poll/runtime-state', params={'detail': 'live', 'known': known})
            first = (await get()).json()
            self.assertEqual((await get(first['stateToken'])).status_code, 204)
            waiting['logs'].append({'time': '2', 'message': 'event'})
            self.assertEqual((await get(first['stateToken'])).status_code, 200)
            waiting['status'] = 'running'
            self.assertNotIn('stateToken', (await get()).json())

    def test_pieces_make_the_same_json(self):
        def dump(value):
            return json.dumps(value, ensure_ascii=False, separators=(',', ':'))
        nested = value = {}
        for _ in range(12):
            nested['a"b'] = {'x': [1]}
            nested = nested['a"b']
        for item in ({}, [], [[]], {'a': []}, {'a': {}, 'b': [1] * 50, 'c': [{'x': 1}] * 51, 'd': list(range(101))}, {1: 'a', 'b': 2},
                     (1, 2), None, 'text', value, {'rows': ROWS, '\u00e9': '\u2028'}):
            with self.subTest(item=str(item)[:60]):
                self.assertEqual(''.join(main._json_pieces(item, dump)), dump(item))

    async def test_a_large_state_is_written_in_a_worker_and_in_small_pieces(self):
        workers, real = [], main._execution_response

        def watched(payload):
            workers.append(threading.current_thread() is not threading.main_thread())
            return real(payload)
        batch = self.batch()
        with patch.dict(main.execution_batches, {'r41-poll': batch}), patch.object(main, '_execution_response', watched):
            self.assertEqual((await self.client.get('/api/projects/r41-poll/execution-batch/b', params={'task_id': 't'})).status_code, 200)
        self.assertEqual(workers, [True])
        state = {'view': {'activityOutputs': {'a': {'output': {'result': {'rows': ROWS}}}}}}
        self.assertLess(max(map(len, main._json_pieces(state, json.dumps))), 10_000)


if __name__ == '__main__':
    unittest.main()
