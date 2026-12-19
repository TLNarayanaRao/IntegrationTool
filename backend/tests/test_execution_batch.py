import asyncio
import socket
import unittest
from uuid import uuid4
from unittest.mock import patch
from app import main

import httpx

from app.main import app


class ExecutionBatchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://studio.test')
        self.url = f'/api/projects/batch-{uuid4().hex}'
        self.batch_url = f'{self.url}/execution-batch'

    async def asyncTearDown(self):
        await self.client.post(f'{self.url}/stop')
        await self.client.delete(self.url)
        await self.client.aclose()

    async def create(self, tasks):
        response = await self.client.post('/api/projects', json={'id': self.url.rsplit('/', 1)[-1], 'name': 'Batch-test', 'tasks': tasks})
        self.assertEqual(response.status_code, 200, response.text)

    @staticmethod
    def subtask(task_id, delay=0.5):
        return {'id': task_id, 'name': task_id, 'kind': 'subtask', 'activities': [
            {'id': 'start', 'name': 'Start', 'type': 'start'},
            {'id': 'wait', 'name': 'Sleep', 'type': 'basic', 'config': {'operation': 'sleep', 'duration': delay, 'unit': 'seconds'}},
            {'id': 'end', 'name': 'End', 'type': 'end', 'config': {'inputMappings': {'marker': '${input.marker}'}}},
        ], 'transitions': [{'id': 'sleep', 'source': 'start', 'target': 'wait'}, {'id': 'return', 'source': 'wait', 'target': 'end'}]}

    async def launch(self, mode, *tasks):
        response = await self.client.post(self.batch_url, json={'mode': mode, 'tasks': tasks})
        self.assertEqual(response.status_code, 202, response.text)
        return f"{self.batch_url}/{response.json()['id']}"

    async def until(self, url, predicate, task_id=None):
        async with asyncio.timeout(8):
            while True:
                response = await self.client.get(url, params={'task_id': task_id} if task_id else None)
                self.assertEqual(response.status_code, 200, response.text)
                view = response.json()
                if predicate(view):
                    return view
                await asyncio.sleep(0.025)

    async def test_profile_route_checks_the_selected_transport_before_launch(self):
        router = self.subtask('router')
        router['activities'][1].update(type='call_task', config={
            'taskId':'fallback', 'dynamicTaskId':'${properties.route}'})
        fallback = self.subtask('fallback')
        fallback['activities'][1]['config']['aiTransportPlaceholder'] = {'role':'target', 'protocol':'pending'}
        response = await self.client.post('/api/projects', json={
            'id':self.url.rsplit('/', 1)[-1], 'name':'Route',
            'tasks':[router, fallback, self.subtask('ready', 0)],
            'properties':{'qa':[{'key':'route','value':'ready'}], 'local':[{'key':'route','value':'fallback'}]}})
        self.assertEqual(response.status_code, 200, response.text)
        for mode in ('run', 'debug'):
            launch = {'task_id':'router', 'environment':'local', 'input':{'marker':'ok'},
                      ('test_subtask' if mode == 'run' else 'test_mode'):True}
            blocked = await self.client.post(self.batch_url, json={'mode':mode, 'tasks':[launch, {**launch, 'task_id':'ready'}]})
            self.assertEqual(blocked.status_code, 400, blocked.text)
            self.assertIn('pending', blocked.text)
        qa = {'environment':'qa', 'test_subtask':True, 'input':{'marker':'ok'}}
        url = await self.launch('run', {**qa, 'task_id':'router'}, {**qa, 'task_id':'ready'})
        done = await self.until(url, lambda batch: not batch['active'], 'router')
        self.assertEqual(done['view']['output'], {'marker':'ok'})

    async def test_deleting_a_project_clears_application_values_before_reusing_its_id(self):
        task = self.subtask('variables')
        task['activities'][1:2] = [
            {'id': 'read', 'name': 'Read', 'type': 'basic', 'config': {
                'operation': 'get_shared_variable', 'name': 'code', 'default': 'empty'}},
            {'id': 'save', 'name': 'Save', 'type': 'basic', 'config': {
                'operation': 'set_shared_variable', 'name': 'code', 'value': 'saved'}},
        ]
        task['activities'][-1]['config']['inputMappings'] = {'prior': '${read.value}'}
        task['transitions'] = [{'id': f'e{i}', 'source': a['id'], 'target': b['id']}
                               for i, (a, b) in enumerate(zip(task['activities'], task['activities'][1:]))]

        async def run():
            response = await self.client.post(f'{self.url}/run', json={'task_id': 'variables', 'test_subtask': True})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()['output']

        await self.create([task])
        self.assertEqual(await run(), {'prior': 'empty'})
        self.assertEqual(await run(), {'prior': 'saved'})
        self.assertEqual((await self.client.delete(self.url)).status_code, 200)
        await self.create([task])
        state = (await self.client.get(f'{self.url}/runtime-state')).json()
        self.assertEqual(state['executions'], [])
        self.assertIsNone(state['lastExecution'])
        self.assertEqual(state['activityOutputs'], {})
        self.assertEqual(await run(), {'prior': 'empty'})

    async def test_delete_stops_and_clears_live_debug_session(self):
        await self.create([self.subtask('child')])
        response = await self.client.post(self.url+'/debug', json={'task_id':'child', 'test_mode':True})
        session = '/api/debug/' + response.json()['sessionId']
        self.assertEqual((await self.client.get(session)).status_code, 200)
        self.assertEqual((await self.client.delete(self.url)).status_code, 200)
        await self.create([self.subtask('child')])
        self.assertEqual((await self.client.get(session)).status_code, 404)

    async def test_batch_reads_one_revision_and_isolates_task_copies(self):
        await self.create([self.subtask('first', 0), self.subtask('second', 0)])
        for mode in ('run', 'debug'):
            field = 'test_mode' if mode == 'debug' else 'test_subtask'
            with patch.object(main, 'get_project', wraps=main.get_project) as reads:
                url = await self.launch(mode, *({'task_id': key, field: True, 'input': {'marker': key}}
                                                for key in ('first', 'second')))
                if mode == 'run':
                    done = await self.until(url, lambda batch: not batch['active'], 'first')
                    self.assertEqual(done['view']['output'], {'marker':'first'})
                else:
                    copies = []
                    for key in ('first', 'second'):
                        data = await self.until(url, lambda batch: 'sessionId' in batch['view'], key)
                        copies.append(main.debugger.sessions[data['view']['sessionId']]['project'])
                    self.assertIsNot(copies[0].tasks[0].activities[0].config, copies[1].tasks[0].activities[0].config)
                self.assertEqual(reads.call_count, 1)
            await self.client.post(self.url+'/stop')

    async def test_stop_still_releases_batch_when_workspace_is_unreadable(self):
        await self.create([self.subtask('first', 30), self.subtask('second', 30)])
        for mode in ('run', 'debug'):
            field = 'test_mode' if mode == 'debug' else 'test_subtask'
            url = await self.launch(mode, *({'task_id': key, field: True} for key in ('first', 'second')))
            if mode == 'debug':
                await self.until(url, lambda batch: 'sessionId' in batch['view'], 'second')
            else:
                await self.until(url, lambda batch: all(t['status'] == 'running' for t in batch['tasks']))
            with patch.object(main, 'get_project', side_effect=OSError('workspace unavailable')):
                response = await self.client.post(self.url+'/stop')
            self.assertEqual(response.status_code, 200)
            await self.until(url, lambda batch: not batch['active'])

    async def test_run_overlaps_tasks_and_keeps_inputs_outputs_and_history_separate(self):
        await self.create([self.subtask('first', 1.0), self.subtask('second', 1.0)])
        url = await self.launch('run', {'task_id': 'first', 'test_subtask': True, 'input': {'marker': 'A'}},
                                {'task_id': 'second', 'test_subtask': True, 'input': {'marker': 'B'}})
        await self.until(url, lambda batch: [task['status'] for task in batch['tasks']] == ['running', 'running'])
        for task_id in ('first', 'second'):
            snapshot = await self.until(url, lambda batch: any(log.get('runtimeActivityId') == 'wait' for log in batch['view'].get('logs', [])), task_id)
            self.assertEqual({log['taskId'] for log in snapshot['view']['logs'] if log.get('runtimeActivityId') == 'wait'}, {task_id})
        first = await self.until(url, lambda batch: not batch['active'], 'first')
        second = await self.until(url, lambda batch: not batch['active'], 'second')
        self.assertEqual(first['view']['output'], {'marker': 'A'})
        self.assertEqual(second['view']['output'], {'marker': 'B'})
        self.assertNotIn('executions', first['view'])
        self.assertNotIn('activityOutputs', first['view']['lastExecution'])
        history = await self.client.get(f'{self.url}/runtime-state')
        self.assertEqual(len(history.json()['executions']), 2)

    async def test_debug_sessions_step_independently_and_stop_together(self):
        await self.create([self.subtask('first'), self.subtask('second')])
        url = await self.launch('debug', {'task_id': 'first', 'test_mode': True}, {'task_id': 'second', 'test_mode': True})
        first = (await self.until(url, lambda batch: 'sessionId' in batch['view'], 'first'))['view']
        second = (await self.until(url, lambda batch: 'sessionId' in batch['view'], 'second'))['view']
        self.assertNotEqual(first['sessionId'], second['sessionId'])
        await self.client.post(f"/api/debug/{first['sessionId']}/action", json={'action': 'step_in'})
        untouched = (await self.client.get(f"/api/debug/{second['sessionId']}")).json()
        self.assertEqual(untouched['currentActivityId'], 'start')
        self.assertEqual((await self.client.post(f'{self.url}/stop')).status_code, 200)
        stopped = await self.until(url, lambda batch: not batch['active'])
        self.assertEqual([task['status'] for task in stopped['tasks']], ['stopped', 'stopped'])

    async def test_slow_run_log_write_cannot_undo_stop(self):
        await self.create([self.subtask('child', 0)])
        writing, release = asyncio.Event(), asyncio.Event()

        async def delayed(*args):
            writing.set()
            await release.wait()

        with patch.object(main, '_write_runtime_logs', delayed):
            run = asyncio.create_task(self.client.post(self.url+'/run', json={
                'task_id':'child', 'test_subtask':True, 'input':{'marker':'old'}}))
            try:
                await asyncio.wait_for(writing.wait(), 8)
                self.assertEqual((await self.client.post(self.url+'/stop')).status_code, 200)
            finally:
                release.set()
                await run
        state = (await self.client.get(self.url+'/runtime-state')).json()
        self.assertEqual(state['status'], 'stopped')
        self.assertEqual(state['activityOutputs'], {})

    async def test_single_listener_preview_keeps_revision_and_environment_until_restart(self):
        with socket.socket() as guard:
            guard.bind(('127.0.0.1', 0))
            port = guard.getsockname()[1]
        task = {'id':'web', 'name':'Web', 'kind':'starter', 'activities':[
            {'id':'in','name':'In','type':'http_listener','config':{
                'operation':'listen','host':'127.0.0.1','port':port,'methods':'GET','path':'/revision'}},
            {'id':'out','name':'Out','type':'http_response','config':{
                'operation':'response','inputMappings':{'body':'${properties.tag}'}}}],
            'transitions':[{'id':'send','source':'in','target':'out'}]}
        pid = self.url.rsplit('/',1)[-1]
        draft = {'id':pid,'name':'Revision','tasks':[task],
                 'properties':{'qa':[{'key':'tag','value':'original'}],'local':[{'key':'tag','value':'wrong'}]}}
        self.assertEqual((await self.client.put(self.url,json=draft)).status_code,200)
        async with httpx.AsyncClient() as live:
            for expected in ('original','updated'):
                launch = await self.client.post(self.url+'/run',json={'task_id':'web','environment':'qa'})
                self.assertEqual(launch.status_code,200,launch.text)
                preview = launch.json()['endpoints'][0]['previewUrl']
                draft['properties']['qa'][0]['value'] = 'updated'
                self.assertEqual((await self.client.put(self.url,json=draft)).status_code,200)
                real = await live.get(f'http://127.0.0.1:{port}/revision')
                self.assertIn(expected,real.text)
                self.assertEqual((await self.client.get(preview)).text,real.text)
                self.assertEqual((await self.client.post(self.url+'/stop')).status_code,200)
                self.assertNotIn(pid,main._http_snapshots)

    async def test_distinct_http_starters_stay_live_until_the_batch_stops(self):
        with socket.socket() as first, socket.socket() as second:
            first.bind(('127.0.0.1', 0))
            second.bind(('127.0.0.1', 0))
            ports = first.getsockname()[1], second.getsockname()[1]
        tasks = [{'id': f'http-{index}', 'name': f'HTTP-{index}', 'kind': 'starter', 'activities': [
            {'id': 'listen', 'name': 'Listen', 'type': 'http_listener',
             'config': {'operation': 'listen', 'host': '127.0.0.1', 'port': port, 'methods': 'GET', 'path': '/batch'}},
            {'id': 'reply', 'name': 'Reply', 'type': 'http_response',
             'config': {'operation': 'response', 'inputMappings': {'body': f'"listener-{index}"'}}},
        ], 'transitions': [{'id': 'reply', 'source': 'listen', 'target': 'reply'}]} for index, port in enumerate(ports)]
        await self.create(tasks)
        for mode in ('run', 'debug'):
            url = await self.launch(mode, *({'task_id': task['id']} for task in tasks))
            await self.until(url, lambda batch: [task['status'] for task in batch['tasks']] == ['listening', 'listening'])
            # A save while listening must not change just the preview.
            draft = (await self.client.get(self.url)).json()
            draft['tasks'][0]['activities'][1]['config']['inputMappings']['body'] = '"next-revision"'
            self.assertEqual((await self.client.put(self.url, json=draft)).status_code, 200)
            targets = [f'http://127.0.0.1:{port}/batch' for port in ports]
            async with httpx.AsyncClient() as client:
                for index, target in enumerate(targets):
                    response = await client.get(target)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertIn(f'listener-{index}', response.text)
                    selected = await self.until(url, lambda batch: batch['view'].get('endpoints'), f'http-{index}')
                    preview, = selected['view']['endpoints']
                    result = await self.client.get(preview['previewUrl'])
                    self.assertEqual(result.status_code, 200, result.text)
                    self.assertIn(f'listener-{index}', result.text)
            self.assertEqual((await self.client.post(f'{self.url}/stop')).status_code, 200)
            self.assertEqual((await self.client.get(preview['previewUrl'])).status_code, 404)
            self.assertFalse(any(row['key'] in main._http_snapshots for row in main.execution_batches[draft['id']]['tasks'].values()))
            await self.create(tasks)
            async with httpx.AsyncClient() as client:
                for target in targets:
                    with self.assertRaises(httpx.ConnectError):
                        await client.get(target)

    async def test_studio_openapi_operation_ids_are_unique(self):
        response = await self.client.get('/openapi.json')
        self.assertEqual(response.status_code, 200, response.text)
        paths = response.json()['paths']
        ids = [operation['operationId'] for operations in paths.values() for operation in operations.values() if 'operationId' in operation]
        self.assertEqual(len(ids), len(set(ids)))
