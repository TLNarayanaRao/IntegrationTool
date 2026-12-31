"""Round 33: timers that follow the clock, batches with a slow line, the start of a Python timeout, options of --check and --replay-file."""
import asyncio
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import app
import app.json_exact as json_exact
from app import runtime as runtime_module
from app.models import Activity, Project
from app.raw_python import engine_python_files
from app.runtime import WorkflowRuntime
from backend.tests.test_cp_engine_hooks import clean_environment, task

with unittest.mock.patch.dict(sys.modules, {'app.raw_python_support.engine': app, 'app.raw_python_support.engine.json_exact': json_exact}):
    from app.raw_python_support import batch_file


class TimerTests(unittest.TestCase):
    def test_a_wait_that_ends_early_continues_until_the_scheduled_time(self):
        due, waits, reported = datetime.now(timezone.utc) + timedelta(seconds=.4), [], []
        real = asyncio.sleep

        async def short(seconds):  # the clock of the wait runs ahead of the clock of the schedule
            waits.append(seconds)
            await real(seconds / 2 if seconds > .02 else seconds)
        activity = Activity(id='t', type='timer', name='T', config={'operation': 'schedule', 'scheduleMode': 'dateTime', 'runOnceOnLocalStart': False,
                                                                    'scheduledDateTime': due.isoformat()})
        context = {'logs': [], 'last': {}, 'context': {'environment': 'prod'}, 'properties': {}, 'vars': {}, 'activities': {}, 'input': {},
                   '_timerWaiting': reported.append}
        with unittest.mock.patch.object(runtime_module.asyncio, 'sleep', short):
            output = asyncio.run(WorkflowRuntime()._execute_activity(activity, context))
        self.assertGreaterEqual(datetime.fromisoformat(output['actualTime']), due)
        self.assertGreater(len(waits), 1)
        self.assertAlmostEqual(reported[0], .4, delta=.3)


class PythonTimeoutTests(unittest.TestCase):
    def invoke(self, code, timeout, count=1, threads=2):
        async def main():
            asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(threads))
            activity = Activity(id='p', type='python', name='P', config={'operation': 'invoke', 'sourceCode': code, 'function': 'run', 'timeout': timeout})
            context = lambda: {'logs': [], 'last': {}, 'context': {}, 'properties': {}, 'vars': {}, 'activities': {}, 'input': {}}  # noqa: E731
            return await asyncio.gather(*(WorkflowRuntime()._execute_activity(activity, context()) for _ in range(count)), return_exceptions=True)
        return asyncio.run(main())

    def test_waiting_for_a_thread_is_not_the_time_of_the_function(self):
        results = self.invoke('import time\ndef run(payload):\n    time.sleep(.2)\n    return 1', .5, count=10)  # 1 second in 2 threads
        self.assertEqual([result['result'] if isinstance(result, dict) else result for result in results], [1] * 10)

    def test_a_slow_function_still_ends(self):
        began = time.monotonic()
        result, = self.invoke('def run(payload):\n    while True: pass', .3)
        self.assertIn('exceeded its 0.3 second timeout', str(result))
        self.assertLess(time.monotonic() - began, 5)


class BatchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source, self.target = Path(folder.name) / 'in.jsonl', Path(folder.name) / 'out.jsonl'
        self.waiting = Path(f'{self.target}.waiting')
        self.runs = []

    def lines(self, count):
        self.source.write_text(''.join(f'{{"n":{number}}}\n' for number in range(1, count + 1)), encoding='utf-8')

    def rows(self):
        return [json.loads(line) for line in self.target.read_text(encoding='utf-8').splitlines()]

    def test_a_slow_line_holds_up_no_other_and_a_resumed_run_repeats_only_it(self):
        self.lines(30)

        async def stopped():
            async def run(payload):
                self.runs.append(payload['n'])
                await asyncio.sleep(60 if payload['n'] == 1 else .001)
                return payload
            job = asyncio.create_task(batch_file.run_batch(run, str(self.source), str(self.target), 4))
            while len(self.runs) < 30:
                await asyncio.sleep(.01)
            await asyncio.sleep(.1)
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)
        asyncio.run(asyncio.wait_for(stopped(), 20))
        self.assertEqual(self.target.read_text(), '')
        with open(self.waiting, 'ab') as stream:
            stream.write(b'{"line":1,"sta')  # stopped while writing
        self.runs.clear()

        async def run(payload):
            self.runs.append(payload['n'])
            return payload
        counts = asyncio.run(batch_file.run_batch(run, str(self.source), str(self.target), 4, True))
        self.assertEqual((self.runs, counts), ([1], {'completed': 30, 'failed': 0}))
        self.assertEqual([(row['line'], row['output']['n']) for row in self.rows()], [(n, n) for n in range(1, 31)])
        self.assertFalse(self.waiting.exists())

    def test_never_more_lines_at_once_and_a_bounded_number_of_results_ahead(self):
        self.lines(200)
        active, most, released = [0], [0], asyncio.Event()

        async def run(payload):
            self.runs.append(payload['n'])
            active[0] += 1
            most[0] = max(most[0], active[0])
            await (released.wait() if payload['n'] == 1 else asyncio.sleep(0))
            active[0] -= 1
            return payload

        async def main():
            job = asyncio.create_task(batch_file.run_batch(run, str(self.source), str(self.target), 3))
            await asyncio.sleep(.5)
            ahead = len(self.runs)
            released.set()
            await job
            return ahead
        self.assertEqual(asyncio.run(main()), 3 * batch_file.AHEAD)
        self.assertEqual((most[0], [row['line'] for row in self.rows()]), (3, list(range(1, 201))))

    def test_failures_of_the_earlier_run_count(self):
        self.lines(3)
        self.target.write_text('{"line":1,"status":"failed","error":"x"}\n', encoding='utf-8')

        async def run(payload):
            return payload
        self.assertEqual(asyncio.run(batch_file.run_batch(run, str(self.source), str(self.target), 2, True)), {'completed': 2, 'failed': 1})

    def test_a_new_run_ignores_the_results_of_an_older_one(self):
        self.lines(2)
        self.waiting.write_text('{"line":2,"status":"completed","output":"old"}\n', encoding='utf-8')

        async def run(payload):
            return payload
        asyncio.run(batch_file.run_batch(run, str(self.source), str(self.target)))
        self.assertEqual(self.rows()[1]['output'], {'n': 2})

    def test_resume_refuses_a_file_with_one_line_that_is_no_result(self):
        self.lines(1)
        for text in ('my notes\n', 'my notes', '{"other": 1}\n', '[]\n'):
            with self.subTest(text):
                self.target.write_text(text, encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'is not a result file'):
                    asyncio.run(batch_file.run_batch(None, str(self.source), str(self.target), 1, True))
                self.assertEqual(self.target.read_text(encoding='utf-8'), text)


class CommandLineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        echo = task('echo', [('start', 'start', {}), ('end', 'end', {'inputMappings': {'amount': '${input.amount}'}})])
        daily = task('daily', [('tick', 'timer', {'operation': 'schedule', 'scheduleMode': 'cron', 'cronExpression': '0 3 29 2 *', 'runOnceOnLocalStart': False}),
                               ('end', 'end', {})], 'starter')
        fetch = task('fetch', [('start', 'start', {}), ('get', 'http', {'operation': 'request', 'resourceId': 'web', 'path': '/'}), ('end', 'end', {})])
        properties = [{'key': 'app.name', 'value': 'x', 'data_type': 'string'}]
        project = Project.model_validate({
            'id': 'cli', 'name': 'Cli', 'tasks': [daily, echo, fetch], 'properties': {'local': properties},
            'resources': [{'id': 'web', 'name': 'Web', 'type': 'http', 'config': {'baseUrl': 'http://localhost:1', 'headers': {'a': '1'}}}]})
        cls.package = cls.root / 'fixture.pympkg'
        with zipfile.ZipFile(cls.package, 'w') as output:
            for path, data in engine_python_files(project.model_dump(), {'local': properties}).items():
                output.writestr(path, data)

    def run_app(self, *options):
        return subprocess.run([sys.executable, str(self.package), '--environment', 'local', *map(str, options)], cwd=self.root,
                              capture_output=True, text=True, encoding='utf-8', timeout=60, env=clean_environment())

    def test_a_replay_keeps_exact_numbers(self):
        path = self.root / 'job.json'
        path.write_text('{"taskId":"echo","input":{"amount":12345678901234567.89}}', encoding='utf-8')
        result = self.run_app('--replay-file', path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('12345678901234567.89', result.stdout)

    def test_check_knows_the_same_names_as_the_run(self):
        for name, known in (('app.name=y', True), ('resources.web.config.headers.a=2', True), ('typo.x=1', False), ('resources.nothing.config.x=1', False)):
            with self.subTest(name):
                check, run = self.run_app('--check', '--set', name), self.run_app('--task', 'echo', '--input', '{"amount":1}', '--set', name)
                self.assertEqual((check.returncode, run.returncode), (0, 0) if known else (2, 2), check.stdout + run.stderr)
                self.assertEqual('names the unknown property' in check.stdout, not known)

    def test_an_idle_cron_timer_shows_its_next_run(self):
        status = self.root / 'status.json'
        process = subprocess.Popen([sys.executable, str(self.package), '--environment', 'local'], cwd=self.root, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, env=clean_environment(MINA_RUNTIME_STATUS_FILE=str(status)))
        try:
            for _ in range(200):
                time.sleep(.1)
                try:
                    timer = json.loads(status.read_text(encoding='utf-8'))['starters']['daily']
                except (OSError, ValueError, KeyError):
                    continue
                if timer['nextRunAt']:
                    break
        finally:
            process.kill()
            process.wait()
        self.assertEqual((timer['nextRunAt'][5:10], timer['inFlight'], timer['completed']), ('02-29', 0, 0))


if __name__ == '__main__':
    unittest.main()