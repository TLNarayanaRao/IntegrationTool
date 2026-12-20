"""The packaged deployment worker (run_deployment.py) drains in-flight jobs on stop.

Parity with the exported engine (see test_execution_parity_matrix.EngineShutdown):
SIGTERM / Ctrl+Break stops intake, running jobs get MINA_SHUTDOWN_GRACE_SECONDS to
finish, HTTP requests arriving while stopping get 503 + Retry-After.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from app.models import Activity, EnvironmentProperty, Project, TaskDefinition, TaskVariable, Transition

BACKEND = Path(__file__).resolve().parents[1]


def act(identifier, kind, **config):
    return Activity(id=identifier, type=kind, name=identifier, config=config)


TIMER = dict(operation='schedule', scheduleMode='dateTime', scheduledDateTime='2022-01-01T00:00:00Z',
             runOnceOnLocalStart=True, repeatEnabled=False)


def timer_project(sleep_ms):
    steps = [act('start', 'timer', **TIMER),
             act('begin', 'file', operation='write', createDirectories=True, overwrite=True,
                 inputMappings={'filePath': '"out/started.txt"', 'textContent': '"started"'}),
             act('wait', 'basic', operation='sleep', duration=sleep_ms, unit='milliseconds'),
             act('finish', 'file', operation='write', createDirectories=True, overwrite=True,
                 inputMappings={'filePath': '"out/done.txt"', 'textContent': '"done"'}),
             act('end', 'end')]
    ids = [step.id for step in steps]
    transitions = [Transition(id=f'{a}-{b}', source=a, target=b) for a, b in zip(ids, ids[1:])]
    flow = TaskDefinition(id='tick', name='tick', kind='starter', activities=steps, transitions=transitions,
                          task_variables=[TaskVariable(name='n', data_type='integer', value=1)])
    return Project(id='worker-shutdown', name='Worker Shutdown', tasks=[flow], active_environment='local',
                   properties={'local': [EnvironmentProperty(key='app.region', value='emea')]})


def worker_environment(folder: Path, **extra):
    environment = {key: value for key, value in os.environ.items() if not key.startswith(('PYTHON', 'MINA_'))}
    home = folder / 'home'
    home.mkdir(parents=True, exist_ok=True)
    environment.update(HOME=str(home), USERPROFILE=str(home), MINA_DATA_DIR=str(folder / 'data'),
                       PYTHONPATH=str(BACKEND), OPENAI_API_KEY='', **extra)
    return environment


def stop_signal():
    import signal
    return signal.CTRL_BREAK_EVENT if os.name == 'nt' else signal.SIGTERM


class WorkerShutdown(unittest.TestCase):
    def run_until_signalled(self, sleep_ms, grace):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            application = folder / 'package' / 'application'
            application.mkdir(parents=True)
            (application / 'project.json').write_text(json.dumps(timer_project(sleep_ms).model_dump(mode='json')),
                                                      encoding='utf-8')
            flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0
            process = subprocess.Popen([sys.executable, str(BACKEND / 'run_deployment.py'), '--application',
                                        str(application), '--environment', 'local'], cwd=folder, creationflags=flags,
                                       env=worker_environment(folder, MINA_SHUTDOWN_GRACE_SECONDS=str(grace)),
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8')
            try:
                deadline = time.monotonic() + 120
                while not (folder / 'out' / 'started.txt').exists():
                    if process.poll() is not None or time.monotonic() > deadline:
                        out, err = process.communicate(timeout=30) if process.poll() is not None else ('', '')
                        self.fail('The worker did not start its job: ' + (out + err)[-3000:])
                    time.sleep(.05)
                signalled = time.monotonic()
                process.send_signal(stop_signal())
                out, err = process.communicate(timeout=90)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
            return process.returncode, time.monotonic() - signalled, (folder / 'out' / 'done.txt').exists(), out + err

    def test_in_flight_job_finishes_before_the_worker_exits(self):
        code, elapsed, done, output = self.run_until_signalled(1500, 30)
        self.assertTrue(done, 'the in-flight job was cut off: ' + output[-3000:])
        self.assertEqual(code, 0, output[-3000:])
        self.assertIn('Shutdown requested', output)
        self.assertIn('Shutdown complete', output)
        self.assertLess(elapsed, 30)

    def test_job_still_running_after_the_grace_period_is_cancelled(self):
        code, elapsed, done, output = self.run_until_signalled(60000, 0.5)
        self.assertEqual(code, 0, output[-3000:])
        self.assertFalse(done)
        self.assertIn('Cancelled 1 job(s) still running', output)
        self.assertLess(elapsed, 20)


def http_project():
    steps = [act('listen', 'http_listener', path='/slow', methods='POST'),
             act('wait', 'basic', operation='sleep', duration=2000, unit='milliseconds'),
             act('reply', 'http_response', statusCode=200, inputMappings={'body': {'done': 'true'}})]
    transitions = [Transition(id='a', source='listen', target='wait'), Transition(id='b', source='wait', target='reply')]
    flow = TaskDefinition(id='api', name='api', kind='starter', activities=steps, transitions=transitions)
    return Project(id='worker-http', name='Worker HTTP', tasks=[flow], active_environment='local')


def free_port():
    import socket
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class WorkerHttpShutdown(unittest.TestCase):
    def test_in_flight_request_is_answered_and_the_worker_exits_cleanly(self):
        import threading
        import urllib.error
        import urllib.request
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            application = folder / 'package' / 'application'
            application.mkdir(parents=True)
            (application / 'project.json').write_text(json.dumps(http_project().model_dump(mode='json')), encoding='utf-8')
            port = free_port()
            flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0
            process = subprocess.Popen([sys.executable, str(BACKEND / 'run_deployment.py'), '--application',
                                        str(application), '--environment', 'local'], cwd=folder, creationflags=flags,
                                       env=worker_environment(folder, MINA_HTTP_HOST='127.0.0.1', MINA_HTTP_PORT=str(port),
                                                              MINA_SHUTDOWN_GRACE_SECONDS='30'),
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8')
            # Drain the pipe continuously: a full pipe would block the worker's log writes.
            collected = []
            reader = threading.Thread(target=lambda: collected.append(process.stdout.read()), daemon=True)
            reader.start()
            answers = {}

            def call():
                request = urllib.request.Request(f'http://127.0.0.1:{port}/slow', data=b'{}', method='POST',
                                                 headers={'Content-Type': 'application/json'})
                try:
                    with urllib.request.urlopen(request, timeout=60) as response:
                        answers['slow'] = (response.status, response.read())
                except urllib.error.HTTPError as error:
                    answers['slow'] = (error.code, error.read())
                except Exception as error:  # noqa: BLE001 - reported by the assertion below
                    answers['slow'] = ('error', repr(error))
            try:
                deadline = time.monotonic() + 120
                import socket
                while True:
                    if process.poll() is not None or time.monotonic() > deadline:
                        process.wait(30); reader.join(30)
                        self.fail('The worker did not listen: ' + ''.join(collected)[-3000:])
                    try:
                        socket.create_connection(('127.0.0.1', port), timeout=.5).close()
                        break
                    except OSError:
                        time.sleep(.1)
                caller = threading.Thread(target=call)
                caller.start()
                time.sleep(.8)  # the request is now inside its 2 s job
                process.send_signal(stop_signal())
                caller.join(60)
                process.wait(90)
                reader.join(30)
                out, err = ''.join(collected), ''
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(30)
            self.assertEqual(answers.get('slow', (None,))[0], 200, str(answers) + (out + err)[-3000:])
            self.assertEqual(process.returncode, 0, (out + err)[-3000:])
            self.assertIn('Shutdown complete', out + err)


class WorkerIntakeWhileStopping(unittest.TestCase):
    def test_http_request_while_stopping_gets_503_with_retry_after(self):
        import run_deployment
        from app.http_transport import HTTPFault

        calls = []

        class Runtime:
            async def run(self, *args, **kwargs):
                calls.append(args)
                raise AssertionError('no job may start while stopping')

        async def scenario():
            handler = run_deployment.http_handler(Runtime(), object(), 'local', {}, {}, lambda *_: asyncio.sleep(0))
            run_deployment._STOP = asyncio.Event()
            run_deployment._STOP.set()
            try:
                with self.assertRaises(HTTPFault) as raised:
                    await handler((object(), Activity(id='l', type='http_listener', name='l')), {})
            finally:
                run_deployment._STOP = None
            return raised.exception

        fault = asyncio.run(scenario())
        self.assertEqual(getattr(fault, 'status', None) or getattr(fault, 'status_code', None), 503)
        self.assertIn('Retry-After', fault.headers)
        self.assertEqual(calls, [])

    def test_nested_call_task_runs_are_not_refused_or_tracked_separately(self):
        import run_deployment

        seen = []

        class Runtime:
            async def run(self, depth=0):
                seen.append((depth, len(run_deployment._IN_FLIGHT)))
                if depth < 2:
                    return await self.run(depth + 1)  # a Call Task re-enters run()
                return 'ok'

        async def scenario():
            runtime = Runtime()
            run_deployment.track_runtime_jobs(runtime)
            return await runtime.run()

        self.assertEqual(asyncio.run(scenario()), 'ok')
        self.assertEqual(seen, [(0, 1), (1, 1), (2, 1)])
        self.assertFalse(run_deployment._IN_FLIGHT)


if __name__ == '__main__':
    unittest.main()
