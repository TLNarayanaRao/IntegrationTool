"""Starter Tasks of a deployed application start and stop while the others keep running."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from app import http_server
from app.live_starters import STARTER, LiveStarters

ROOT = Path(__file__).resolve().parents[2]


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def write(path, enabled, revision):
    temporary = Path(path).with_suffix('.new')
    temporary.write_text(json.dumps({'revision': revision, 'enabled': enabled}), encoding='utf-8')
    for _ in range(50):
        try:
            return os.replace(temporary, path)
        except PermissionError:
            time.sleep(.02)
    raise AssertionError('the control file stayed busy')


def status_of(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


class LiveStarterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.control, self.status = Path(folder.name) / 'a.starters', Path(folder.name) / 'a.starters-status'
        self.port, self.count, self.logs, self.stopped = free_port(), 0, [], []
        self.live = LiveStarters(self.control, self.status, lambda: 5)
        self.task = None

    async def asyncTearDown(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    def route(self, name, path, port=None, **config):
        return (SimpleNamespace(id=name, name=f'Task {name}'), None), {'host': '127.0.0.1', 'port': port or self.port}, \
            {'operation': 'receiver', 'methods': 'GET', 'path': path, **config}

    async def start(self, enabled, routes=(), work=None, handler=None, finished=None):
        async def answer(metadata, _payload):
            return {'statusCode': 200, 'body': metadata[0].id}
        write(self.control, enabled, 'first')
        initial = self.live.initial(set())
        names = {**{key: f'Task {key}' for key in work or {}}, **{value[0][0].id: value[0][0].name for value in routes}}
        ready = asyncio.Event()
        self.task = asyncio.create_task(self.live.run(
            names, initial, work or {}, {value[0][0].id: value for value in routes}, handler or answer, http_server, ready.set,
            lambda level, text: self.logs.append((level, text)), self.stopped.append, finished))
        waiter = asyncio.create_task(ready.wait())
        await asyncio.wait({self.task, waiter}, timeout=20, return_when=asyncio.FIRST_COMPLETED)
        waiter.cancel()
        if self.task.done():
            await self.task
        await self.answered('first')

    async def answered(self, revision):
        for _ in range(400):
            if self.task.done():
                await self.task
            if status_of(self.status).get('revision') == revision:
                return status_of(self.status)
            await asyncio.sleep(.03)
        raise AssertionError(f'no answer for {revision}: {status_of(self.status)}')

    async def change(self, *enabled):
        self.count += 1
        await asyncio.to_thread(write, self.control, list(enabled), f'r{self.count}')
        return await self.answered(f'r{self.count}')

    async def get(self, path, port=None):
        async with httpx.AsyncClient(trust_env=False, timeout=10) as client:
            return await client.get(f'http://127.0.0.1:{port or self.port}{path}')

    async def test_one_endpoint_stops_and_starts_while_the_other_answers_every_request(self):
        await self.start(['a', 'b'], [self.route('a', '/a'), self.route('b', '/b')])
        seen, going = [], True

        async def poll():
            async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
                while going:
                    seen.append((await client.get(f'http://127.0.0.1:{self.port}/b')).status_code)
        poller = asyncio.create_task(poll())
        self.assertEqual((await self.change('b'))['running'], ['b'])
        stopped = await self.get('/a')
        self.assertEqual((stopped.status_code, stopped.headers['retry-after']), (503, '30'))
        self.assertIn('Task a is stopped', stopped.text)
        await self.change('a', 'b')
        self.assertEqual((await self.get('/a')).status_code, 200)
        going = False
        await poller
        self.assertGreater(len(seen), 5)
        self.assertEqual(set(seen), {200})

    async def test_a_starter_that_was_stopped_at_the_start_can_be_started(self):
        other = free_port()
        await self.start(['a'], [self.route('a', '/a'), self.route('b', '/b'), self.route('c', '/c', other)])
        self.assertEqual((await self.get('/b')).status_code, 503)
        with self.assertRaises(httpx.ConnectError):
            await self.get('/c', other)
        await self.change('a', 'b', 'c')
        self.assertEqual([(await self.get('/b')).status_code, (await self.get('/c', other)).status_code], [200, 200])

    async def test_the_port_is_free_after_its_last_starter_stopped(self):
        await self.start(['a', 'b'], [self.route('a', '/a'), self.route('b', '/b')])
        self.assertEqual((await self.change())['running'], [])
        http_server.bind_exclusive('127.0.0.1', self.port).close()
        await self.change('b')
        self.assertEqual([(await self.get('/a')).status_code, (await self.get('/b')).status_code], [503, 200])

    async def test_a_running_request_finishes_before_its_starter_stops(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def handler(metadata, _payload):
            async def job():
                entered.set()
                await release.wait()
                return {'statusCode': 200, 'body': 'done'}
            work = asyncio.ensure_future(job())
            self.live.track(work)
            return await work
        await self.start(['a'], [self.route('a', '/a')], handler=handler)
        request = asyncio.create_task(self.get('/a'))
        await entered.wait()
        change = asyncio.create_task(self.change())
        await asyncio.sleep(.8)
        self.assertFalse(change.done())
        release.set()
        self.assertEqual((await request).text, 'done')
        self.assertEqual((await change)['running'], [])

    async def test_a_busy_port_is_reported_and_the_others_keep_running(self):
        busy = http_server.bind_exclusive('127.0.0.1', 0)
        self.addCleanup(busy.close)
        busy.listen()
        await self.start(['a'], [self.route('a', '/a'), self.route('b', '/b', busy.getsockname()[1])])
        answer = await self.change('a', 'b')
        self.assertEqual(answer['running'], ['a'])
        self.assertIn('already in use', answer['errors']['b'])
        self.assertEqual((await self.get('/a')).status_code, 200)
        self.assertEqual((await self.change('a'))['errors'], {})

    async def test_two_starters_with_one_endpoint_can_take_turns(self):
        await self.start(['a', 'c'], [self.route('a', '/x/{id}'), self.route('b', '/x/{key}'), self.route('c', '/c')])
        self.assertEqual((await self.get('/x/1')).text, 'a')
        answer = await self.change('a', 'b', 'c')
        self.assertIn('Starter Tasks Task a and Task b both answer it', answer['errors']['b'])
        self.assertEqual((await self.get('/x/1')).text, 'a')
        self.assertEqual((await self.change('b', 'c'))['errors'], {})
        self.assertEqual([(await self.get('/x/1')).text, (await self.get('/c')).text], ['b', 'c'])

    async def test_a_stopped_starter_with_wrong_settings_does_not_stop_the_others(self):
        await self.start(['a'], [self.route('a', '/a'), self.route('b', '/b', methods='FETCH')])
        self.assertEqual((await self.get('/a')).status_code, 200)
        self.assertIn('Unsupported listener HTTP method', (await self.change('a', 'b'))['errors']['b'])
        self.assertEqual((await self.get('/a')).status_code, 200)

    async def test_a_consumer_finishes_its_job_and_takes_no_new_one(self):
        jobs, release, going = [], asyncio.Event(), asyncio.Event()

        async def consumer():
            self.assertEqual(STARTER.get(), 'queue')
            while not self.live.stopping():
                async def job():
                    going.set()
                    await release.wait()
                    jobs.append(1)
                work = asyncio.ensure_future(job())
                self.live.track(work)
                await asyncio.shield(work)
        async def other():
            await asyncio.Event().wait()
        await self.start(['queue', 'other'], work={'queue': consumer, 'other': other})
        await going.wait()
        change = asyncio.create_task(self.change('other'))
        await asyncio.sleep(.6)
        self.assertFalse(change.done())
        release.set()
        self.assertEqual((await change)['running'], ['other'])
        self.assertEqual((jobs, self.stopped), ([1], ['queue']))
        await self.change('queue', 'other')
        self.assertIn(('INFO', 'Starter Task Task queue started'), self.logs)

    async def test_a_failure_of_a_running_starter_still_ends_the_application(self):
        async def broken():
            await asyncio.sleep(.1)
            raise RuntimeError('broken')
        with self.assertRaisesRegex(RuntimeError, 'broken'):
            await self.start(['x'], work={'x': broken})
            await self.task

    async def test_a_one_time_starter_runs_again_when_it_is_started_again(self):
        runs, ends = [], []

        async def once():
            runs.append(1)

        async def finished():
            ends.append(1)
        await self.start(['once'], work={'once': once}, finished=finished)
        await self.change()
        await self.change('once')
        await asyncio.sleep(.5)
        self.assertEqual((len(runs), len(ends)), (2, 2))

    async def test_a_damaged_control_file_changes_nothing(self):
        await self.start(['a'], [self.route('a', '/a')])
        for text in ('{', '[]', '{"revision": "x"}', '{"revision": "y", "enabled": "a"}'):
            self.control.write_text(text, encoding='utf-8')
            await asyncio.sleep(.4)
            self.assertEqual((await self.get('/a')).status_code, 200)
        self.assertEqual((await self.change('a', 'unknown'))['running'], ['a'])

    def test_without_the_variables_nothing_changes(self):
        with patch.dict(os.environ):
            os.environ.pop('MINA_STARTERS_FILE', None)
            self.assertIsNone(LiveStarters.from_environment(lambda: 1))


class DeployedApplicationTests(unittest.TestCase):
    """The two kinds of packages, each as the Control Plane starts it."""

    def project(self, port):
        from app.models import Project

        def starter(name):
            return {'id': name, 'name': f'GET-{name}', 'kind': 'starter', 'activities': [
                {'id': f'in-{name}', 'type': 'rest', 'name': 'Receive', 'position': {'x': 0, 'y': 0},
                 'config': {'operation': 'receiver', 'resourceId': 'api', 'methods': 'GET', 'path': f'/{name}'}},
                {'id': f'out-{name}', 'type': 'http_response', 'name': 'Reply', 'position': {'x': 9, 'y': 0},
                 'config': {'operation': 'response', 'inputMappings': {'body': name}}}],
                'transitions': [{'id': f't-{name}', 'source': f'in-{name}', 'target': f'out-{name}'}]}
        return Project.model_validate({
            'id': 'live', 'name': 'live', 'active_environment': 'dev', 'properties': {'dev': []},
            'resources': [{'id': 'api', 'type': 'http', 'name': 'API', 'config': {'host': '127.0.0.1', 'port': port}}],
            'tasks': [starter('one'), starter('two')]})

    def check(self, folder, command, port):
        control, status = folder / 'w.starters', folder / 'w.starters-status'
        write(control, ['one', 'two'], 'first')
        environment = {**os.environ, 'MINA_STARTERS_FILE': str(control), 'MINA_STARTERS_STATUS_FILE': str(status), 'MINA_DEPLOYMENT_ID': 'd1',
                       'MINA_ENABLED_STARTERS': '["one", "two"]', 'MINA_DATA_DIR': str(folder / 'data'), 'PYTHONDONTWRITEBYTECODE': '1'}
        with open(folder / 'w.log', 'wb') as log:
            process = subprocess.Popen(command, cwd=folder, env=environment, stdout=log, stderr=subprocess.STDOUT)
        try:
            def wait(revision):
                end = time.monotonic() + 90
                while status_of(status).get('revision') != revision:
                    self.assertIsNone(process.poll(), (folder / 'w.log').read_text(encoding='utf-8', errors='replace')[-3000:])
                    self.assertLess(time.monotonic(), end, (folder / 'w.log').read_text(encoding='utf-8', errors='replace')[-3000:])
                    time.sleep(.05)
            with httpx.Client(base_url=f'http://127.0.0.1:{port}', trust_env=False, timeout=20) as client:
                codes = lambda: [client.get('/one').status_code, client.get('/two').status_code]
                wait('first')
                self.assertEqual(codes(), [200, 200])
                write(control, ['two'], 'second')
                wait('second')
                self.assertEqual(codes(), [503, 200])
                write(control, ['one', 'two'], 'third')
                wait('third')
                self.assertEqual(codes(), [200, 200])
                self.assertIsNone(process.poll())
        finally:
            process.kill()
            process.wait(20)

    def test_a_python_archive(self):
        from app.raw_python import engine_python_files
        port = free_port()
        project = self.project(port).model_dump(mode='json')
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
            folder = Path(name)
            for path, body in engine_python_files(project, project['properties'], {}).items():
                (folder / path).parent.mkdir(parents=True, exist_ok=True)
                (folder / path).write_bytes(body)
            self.assertTrue((folder / 'application' / 'live_starters.py').is_file())
            self.check(folder, [sys.executable, '-W', 'ignore', '-m', 'application.main', '--environment', 'dev'], port)

    def test_a_standard_package(self):
        port = free_port()
        project = self.project(port).model_dump(mode='json')
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
            folder = Path(name)
            application = folder / 'application'
            (application / 'tasks').mkdir(parents=True)
            (application / 'resources' / 'http').mkdir(parents=True)
            for task in project['tasks']:
                (application / 'tasks' / f"{task['id']}.json").write_text(json.dumps(task), encoding='utf-8')
            (application / 'resources' / 'http' / 'api.json').write_text(json.dumps(project['resources'][0]), encoding='utf-8')
            (application / 'project.json').write_text(json.dumps(project), encoding='utf-8')
            self.check(folder, [sys.executable, '-W', 'ignore', str(ROOT / 'backend' / 'run_deployment.py'), '--application', str(application),
                                '--environment', 'dev'], port)


if __name__ == '__main__':
    unittest.main()
