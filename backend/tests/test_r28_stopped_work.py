"""A stopped or timed-out job leaves no work behind: custom Python, MQTT Receive, Studio worker threads."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app import main as studio
from app.models import Project
from app.raw_python import engine_python_files
from app.runtime import WorkflowRuntime
from app.thread_stop import StoppableCall
from tests.test_r26_mqtt_acknowledge import SessionBroker


def project(*activities, resources=()):
    steps = [{'id': 'start', 'type': 'start', 'name': 'Start'}, *activities, {'id': 'end', 'type': 'end', 'name': 'End'}]
    links = [{'id': f't{n}', 'source': a['id'], 'target': b['id']} for n, (a, b) in enumerate(zip(steps, steps[1:]))]
    return Project.model_validate({'id': 'stop', 'name': 'Stop', 'active_task_id': 'main', 'resources': list(resources),
                                   'properties': {'local': []},
                                   'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': steps, 'transitions': links}]})


def python_step(source, timeout=.3, function='run'):
    return {'id': 'code', 'type': 'python', 'name': 'Code',
            'config': {'operation': 'invoke', 'sourceCode': source, 'function': function, 'timeout': timeout}}


def start(runtime, item, payload=None):
    return runtime.run(item.tasks[0], payload or {}, {r.id: r for r in item.resources}, {}, project=item)


ENDLESS = 'def run(payload):\n    while True:\n        with open(payload["file"], "a") as out: out.write("x")\n'


class CustomPythonTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / 'beat.txt'
        self.file.write_text('')

    async def assert_code_ended(self):
        await asyncio.sleep(.3)
        size = self.file.stat().st_size
        await asyncio.sleep(.4)
        self.assertGreater(size, 0, 'the code never ran')
        self.assertEqual(self.file.stat().st_size, size, 'the custom code still runs')

    async def test_code_that_exceeds_its_timeout_ends(self):
        result = await start(WorkflowRuntime(), project(python_step(ENDLESS)), {'file': str(self.file)})
        self.assertEqual(result.status, 'failed')
        self.assertIn('exceeded its 0.3 second timeout', json.dumps(result.logs, default=str))
        await self.assert_code_ended()

    async def test_code_of_a_stopped_job_ends(self):
        job = asyncio.create_task(start(WorkflowRuntime(), project(python_step(ENDLESS, 60)), {'file': str(self.file)}))
        while not self.file.stat().st_size:
            await asyncio.sleep(.02)
        job.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await job
        await self.assert_code_ended()

    async def test_async_function_ends(self):
        source = ('import asyncio\nasync def run(payload):\n    while True:\n        await asyncio.sleep(.01)\n'
                  '        with open(payload["file"], "a") as out: out.write("x")\n')
        result = await start(WorkflowRuntime(), project(python_step(source)), {'file': str(self.file)})
        self.assertEqual(result.status, 'failed')
        await self.assert_code_ended()

    async def test_later_code_on_the_same_thread_is_not_hit(self):
        from concurrent.futures import ThreadPoolExecutor
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(1))
        slow = 'def run(payload):\n    end = __import__("time").monotonic() + payload["seconds"]\n    while __import__("time").monotonic() < end: pass\n    return 1\n'
        runtime = WorkflowRuntime()
        for turn in range(25):  # the code ends at about the moment of its timeout
            await start(runtime, project(python_step(slow, .05)), {'seconds': .05 + (turn % 5 - 2) * .002})
            result = await start(runtime, project(python_step('def run(payload):\n    return sum(range(20000))\n', 20)))
            self.assertEqual(result.status, 'completed', result.logs[-3:])

    def test_stop_and_finish_at_the_same_time(self):
        leaks = []
        def work():
            for _ in range(40): pass
            return 'done'
        for _ in range(3000):
            call, outcome = StoppableCall(work), []
            def body():
                try:
                    outcome.append(call())
                    for _ in range(20): pass
                except BaseException as error:
                    leaks.append(type(error).__name__)
            thread = threading.Thread(target=body)
            thread.start()
            call.stop()
            thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertIn(outcome, (['done'], [None]))
        self.assertEqual(leaks, [])

    def test_exported_application(self):
        item = project(python_step(ENDLESS))
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            for name, content in engine_python_files(item.model_dump(mode='json'), {'local': []}).items():
                path = Path(folder) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            self.assertTrue((Path(folder) / 'application/engine/thread_stop.py').is_file())
            started = time.monotonic()
            done = subprocess.run([sys.executable, 'run.py', '--task', 'main', '--input', json.dumps({'file': str(self.file)})],
                                  cwd=folder, capture_output=True, text=True, timeout=60,
                                  env={**os.environ, 'MINA_DATA_DIR': folder})
            self.assertEqual(done.returncode, 1, done.stderr[-2000:])
            self.assertIn('exceeded its 0.3 second timeout', done.stdout + done.stderr)
            self.assertLess(time.monotonic() - started, 40)
            # Input that no parser can read is a wrong call (exit code 2), not a failed job.
            deep = subprocess.run([sys.executable, 'run.py', '--task', 'main', '--input-file', '-'], input='[' * 200000, cwd=folder,
                                  capture_output=True, text=True, timeout=60, env={**os.environ, 'MINA_DATA_DIR': folder})
            self.assertEqual(deep.returncode, 2, deep.stderr[-2000:])
            self.assertIn('nested too deeply', deep.stderr)


class MqttStopTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.broker = SessionBroker()
        self.addCleanup(self.broker.stop)

    def receive(self, **config):
        return project({'id': 'mqtt', 'type': 'basic', 'name': 'MQTT Receive', 'config': {
            'operation': 'mqtt_receive', 'host': '127.0.0.1', 'port': self.broker.port, 'clientId': 'orders', 'cleanSession': False,
            'topicFilter': 'orders/#', 'qos': 1, 'waitSeconds': 30, 'timeoutSeconds': 5, **config}})

    async def stop_while_waiting(self, **config):
        job = asyncio.create_task(start(WorkflowRuntime(), self.receive(**config)))
        deadline = time.monotonic() + 10
        while 'orders' not in self.broker.queues and time.monotonic() < deadline:
            await asyncio.sleep(.02)
        await asyncio.sleep(.1)
        job.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await job
        await asyncio.sleep(.6)
        self.assertEqual(self.broker.connected, {}, 'the stopped job is still connected')
        self.broker.publish('A')
        await asyncio.sleep(.3)
        self.assertEqual((self.broker.acknowledged, self.broker.waiting()), ([], ['A']))
        result = await asyncio.wait_for(start(WorkflowRuntime(), self.receive(**config)), 15)
        self.assertEqual((result.status, self.broker.acknowledged), ('completed', ['A']))

    async def test_auto_takes_no_message_after_the_stop(self):
        await self.stop_while_waiting(acknowledgeMode='Auto')

    async def test_after_job_succeeds_frees_the_client_id_after_the_stop(self):
        await self.stop_while_waiting(acknowledgeMode='After job succeeds')


class StudioWorkerThreadsTest(unittest.IsolatedAsyncioTestCase):
    def test_the_rule_is_the_one_of_an_exported_application(self):
        default = max(32, (os.cpu_count() or 1) + 4)
        for text, expected in (('', default), ('auto', default), ('7', 7), ('1024', 1024), ('0', default), ('1025', default), ('x', default)):
            with patch.dict(os.environ, {'MINA_WORKER_THREADS': text}):
                self.assertEqual(studio._studio_worker_threads(), expected, text)

    async def test_blocking_calls_run_at_the_same_time(self):
        with patch.dict(os.environ, {'MINA_WORKER_THREADS': '40'}):
            await studio.size_worker_threads()
        together = threading.Barrier(40, timeout=10)
        await asyncio.gather(*(asyncio.to_thread(together.wait) for _ in range(40)))


if __name__ == '__main__':
    unittest.main()
