"""Several HTTP, REST and SOAP starters on one connection: one port, routed by endpoint, in Run and Debug."""
import asyncio
import socket
import unittest
from uuid import uuid4

import httpx

from app import main

ENVELOPE = '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><ask xmlns="urn:t">1</ask></s:Body></s:Envelope>'


def starter(task_id, method, path, kind='rest', body=None, **config):
    return {'id': task_id, 'name': f'{method}-{task_id}', 'kind': 'starter', 'activities': [
        {'id': f'in-{task_id}', 'name': 'Receive', 'type': kind, 'config': {
            'operation': {'rest': 'receiver', 'soap': 'service'}.get(kind, 'listen'), 'resourceId': 'api', 'methods': method, 'path': path, **config}},
        {'id': f'out-{task_id}', 'name': 'Reply', 'type': 'http_response', 'config': {
            'operation': 'response', 'inputMappings': {'body': body or f'"{task_id}"'}}}],
        'transitions': [{'id': f't-{task_id}', 'source': f'in-{task_id}', 'target': f'out-{task_id}'}]}


class SharedPortTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.studio = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://studio.test')
        self.id = f'shared-{uuid4().hex}'
        self.url = f'/api/projects/{self.id}'
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            self.port = probe.getsockname()[1]
        self.live = httpx.AsyncClient(base_url=f'http://127.0.0.1:{self.port}', timeout=15)

    async def asyncTearDown(self):
        await self.live.aclose()
        await self.studio.post(f'{self.url}/stop')
        await self.studio.delete(self.url)
        await self.studio.aclose()

    async def create(self, *tasks):
        connection = {'id': 'api', 'name': 'API server', 'type': 'http', 'config': {'host': '127.0.0.1', 'port': self.port}}
        response = await self.studio.post('/api/projects', json={'id': self.id, 'name': 'Shared', 'tasks': list(tasks), 'resources': [connection]})
        self.assertEqual(response.status_code, 200, response.text)
        self.tasks = [task['id'] for task in tasks]

    async def launch(self, mode, status=202, **options):
        response = await self.studio.post(f'{self.url}/execution-batch', json={'mode': mode, 'tasks': [{'task_id': task, **options} for task in self.tasks]})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    async def view(self, batch, task_id):
        return (await self.studio.get(f"{self.url}/execution-batch/{batch['id']}", params={'task_id': task_id})).json()

    async def until(self, batch, check, task_id=None):
        async with asyncio.timeout(15):
            while True:
                view = await self.view(batch, task_id or self.tasks[0])
                if check(view):
                    return view
                await asyncio.sleep(.02)

    async def listening(self, batch):
        return await self.until(batch, lambda view: all(task['status'] == 'listening' for task in view['tasks']))

    async def create_api(self):
        await self.create(starter('hello', 'GET', '/hello'), starter('order', 'GET', '/orders/{id}', body='${last.pathParameters.id}'),
                          starter('echo', 'POST', '/echo', 'http_listener'))

    async def test_each_request_runs_the_task_of_its_endpoint(self):
        await self.create_api()
        for mode in ('run', 'debug'):
            with self.subTest(mode):
                batch = await self.launch(mode)
                await self.listening(batch)
                answers = [await self.live.get('/hello'), await self.live.get('/orders/42'), await self.live.post('/echo', json={})]
                self.assertEqual([answer.status_code for answer in answers], [200, 200, 200], [answer.text for answer in answers])
                for answer, expected in zip(answers, ('hello', '42', 'echo')):
                    self.assertIn(expected, answer.text)
                self.assertEqual((await self.live.get('/none')).status_code, 404)
                self.assertEqual((await self.live.get('/echo')).status_code, 405)
                for task_id in self.tasks:  # logs, results and preview stay with their own task
                    view = (await self.view(batch, task_id))['view']
                    ran = {entry['taskId'] for entry in view['logs'] if entry.get('runtimeActivityId') and entry.get('taskId')}
                    self.assertLessEqual(ran, {task_id})
                    self.assertIn(f'in-{task_id}', view['activityOutputs'])
                    endpoint, = view['endpoints']
                    preview = await self.studio.request(endpoint['methods'][0], endpoint['previewUrl'].replace('{id}', '42').replace('%7Bid%7D', '42'))
                    self.assertEqual(preview.status_code, 200, preview.text)
                self.assertEqual((await self.studio.post(f'{self.url}/stop')).status_code, 200)
                with self.assertRaises(httpx.ConnectError):
                    await self.live.get('/hello')

    async def test_a_paused_task_does_not_hold_up_the_others(self):
        await self.create_api()
        batch = await self.launch('debug', breakpoints=['out-hello'])
        await self.listening(batch)
        waiting = asyncio.create_task(self.live.get('/hello'))
        paused = await self.until(batch, lambda view: view['view']['status'] == 'paused', 'hello')
        self.assertEqual([task['status'] for task in paused['tasks']], ['paused', 'listening', 'listening'])
        self.assertEqual((await self.live.get('/orders/7')).status_code, 200)
        await self.studio.post(f"/api/debug/{paused['view']['sessionId']}/action", json={'action': 'continue'})
        self.assertIn('hello', (await waiting).text)

    async def test_stopping_one_debug_session_keeps_the_others(self):
        await self.create_api()
        batch = await self.launch('debug')
        await self.listening(batch)
        session = (await self.view(batch, 'hello'))['view']['sessionId']
        await self.studio.post(f'/api/debug/{session}/action', json={'action': 'stop'})
        stopped = await self.live.get('/hello')
        self.assertEqual(stopped.status_code, 503)
        self.assertIn('stopped', stopped.text)
        self.assertEqual((await self.live.get('/orders/7')).status_code, 200)

    async def test_a_soap_starter_shares_the_connection_and_can_be_debugged(self):
        reply = "'" + ENVELOPE.replace('ask', 'answer') + "'"
        await self.create(starter('hello', 'GET', '/hello'), starter('soap', 'POST', '/soap', 'soap', reply))
        batch = await self.launch('debug', breakpoints=['out-soap'])
        await self.listening(batch)
        preview = (await self.view(batch, 'soap'))['view']['endpoints'][0]['previewUrl']
        for send in (lambda: self.live.post('/soap', content=ENVELOPE, headers={'content-type': 'text/xml'}),
                     lambda: self.studio.post(preview, content=ENVELOPE, headers={'content-type': 'text/xml'})):
            waiting = asyncio.create_task(send())
            paused = await self.until(batch, lambda view: view['view']['status'] == 'paused', 'soap')
            await self.studio.post(f"/api/debug/{paused['view']['sessionId']}/action", json={'action': 'continue'})
            answer = await waiting
            self.assertEqual(answer.status_code, 200, answer.text)
            self.assertIn('answer', answer.text)
            await self.listening(batch)
        self.assertEqual((await self.live.get('/hello')).status_code, 200)

    async def test_a_used_port_is_reported_by_every_task_and_released(self):
        await self.create_api()
        with socket.socket() as taken:
            taken.bind(('127.0.0.1', self.port)); taken.listen()
            for mode in ('run', 'debug'):
                batch = await self.launch(mode)
                failed = await self.until(batch, lambda view: not view['active'])
                self.assertEqual([task['status'] for task in failed['tasks']], ['failed'] * 3)
                self.assertTrue(all(task['error'] for task in failed['tasks']), failed['tasks'])
        await self.listening(await self.launch('run'))
        self.assertEqual((await self.live.get('/hello')).status_code, 200)

    async def test_two_tasks_with_one_endpoint_or_two_host_names_are_refused(self):
        await self.create(starter('one', 'GET', '/orders/{id}'), starter('two', 'GET', '/orders/{number}'))
        problem = await self.launch('debug', 409)
        self.assertIn('GET-two and GET-one both answer GET /orders/{number}', problem['detail'])
        await self.studio.delete(self.url)
        await self.create(starter('one', 'GET', '/a'), starter('two', 'GET', '/b', host='0.0.0.0'))
        self.assertIn('different host names', (await self.launch('run', 409))['detail'])


if __name__ == '__main__':
    unittest.main()
