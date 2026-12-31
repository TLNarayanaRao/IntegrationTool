"""Operating an exported application: job logs stay bounded, a custom Python step cannot end
the application, and slow steps, jobs in work and step timings can be seen."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from app.models import GroupDefinition, Project
from app.raw_python_support.health_port import _same_machine
from app.runtime import MinaFault, WorkflowRuntime
from tests.test_execution_parity_export import exported, write_files
from tests.test_execution_parity_paths import act, chain, debug_path, edge, export_path, run_path, starter, subtask


def python(source, id='p', **config):
    return act(id, 'python', function='go', sourceCode=source, **config)


def one_step(name, step, **fields):
    return starter(name, [act('start', 'start'), step, act('end', 'end', inputMappings={'r': '${last}'})], chain('start', step.id, 'end'), **fields)


def run(project, task_id='main', payload=None, runtime=None):
    runtime = runtime or WorkflowRuntime()
    task = next(item for item in project.tasks if item.id == task_id)
    return asyncio.run(runtime.run(task, {} if payload is None else payload, {}, {}, project=project))


class BoundedJobLogTests(unittest.TestCase):
    def check(self, logs, limit, produced):
        self.assertEqual(len(logs), limit)
        markers = [entry for entry in logs if entry.get('kind') == 'log_truncated']
        self.assertEqual(len(markers), 1)
        self.assertEqual(markers[0]['dropped'], produced - limit + 1)
        self.assertIn(str(markers[0]['dropped']), markers[0]['message'])

    def loop(self, kind):
        child = subtask('child', [act('start', 'start'), act('end', 'end')], chain('start', 'end'))
        group = GroupDefinition(id='g', type=kind, name='g', member_activity_ids=['c'], config={'source': '${input.items}'})
        main = starter('main', [act('start', 'start'), act('c', 'call_task', taskId='child'), act('end', 'end')], chain('start', 'c', 'end'), groups=[group])
        return Project(id='p', name='P', tasks=[main, child])

    def test_the_logs_of_called_sub_tasks_count_towards_the_limit(self):
        project = self.loop('for_each')
        produced = len(run(project, payload={'items': list(range(60))}).logs)
        with patch.object(WorkflowRuntime, 'MAX_JOB_LOG_ENTRIES', 100):
            result = run(project, payload={'items': list(range(60))})
        self.assertEqual(result.status, 'completed')
        self.check(result.logs, 100, produced)
        self.assertIn('Job started: main', result.logs[0]['message'])
        self.assertIn('Job completed: main', result.logs[-1]['message'])

    def test_the_logs_of_parallel_branches_count_towards_the_limit(self):
        steps = [act(f'b{index}', 'basic', operation='empty') for index in range(12)]
        project = Project(id='p', name='P', tasks=[starter('main', [act('start', 'start'), *steps, act('end', 'end')],
                          [edge('start', step.id) for step in steps] + [edge(step.id, 'end') for step in steps])])
        produced = len(run(project).logs)
        with patch.object(WorkflowRuntime, 'MAX_JOB_LOG_ENTRIES', 30):
            self.check(run(project).logs, 30, produced)

    def test_a_dropped_count_of_a_sub_task_is_added_and_not_counted_as_one(self):
        runtime = WorkflowRuntime()
        logs = [{'message': str(index)} for index in range(8)]
        with patch.object(WorkflowRuntime, 'MAX_JOB_LOG_ENTRIES', 10):
            runtime.add_logs(logs, [{'kind': 'log_truncated', 'dropped': 500}] + [{'message': 'new'}] * 9)
        marker = logs[1]
        # 18 entries, 10 kept with the marker: 9 dropped, one of which stands for 500.
        self.assertEqual((len(logs), marker['kind'], marker['dropped']), (10, 'log_truncated', 508))


class CustomPythonTests(unittest.TestCase):
    CASES = {
        'exit': ('import sys\ndef go(p):\n    sys.exit(3)\n', 'failed', r'called sys\.exit\(3\)'),
        'import': ('raise SystemExit\ndef go(p):\n    return 1\n', 'failed', r'called sys\.exit\(\)'),
        'async': ('import asyncio\nasync def go(p):\n    await asyncio.sleep(0)\n    return p["n"] + 1\n', 'completed', None),
        'yield': ('def go(p):\n    yield 1\n', 'failed', 'return a list instead'),
        'asyncyield': ('async def go(p):\n    yield 1\n', 'failed', 'return a list instead'),
    }

    def test_run_debug_and_the_exported_engine_end_the_step_and_not_the_application(self):
        project = Project(id='p', name='P', tasks=[one_step(name, python(case[0])) for name, case in self.CASES.items()])
        exports = export_path(project, [[name, {'n': 1}] for name in self.CASES])
        for (name, (_, status, message)), export in zip(self.CASES.items(), exports):
            with self.subTest(name):
                studio = asyncio.run(run_path(project, name, {'n': 1}))
                self.assertEqual(studio['status'], status)
                if message:
                    self.assertRegex(studio['error'], message)
                else:
                    self.assertEqual(studio['output']['r']['result'], 2)
                self.assertEqual(asyncio.run(debug_path(project, name, {'n': 1})), studio)
                self.assertEqual(export, studio)

    def test_a_catch_handles_sys_exit(self):
        task = starter('main', [act('start', 'start'), python('def go(p):\n    raise SystemExit("stop")\n'), act('end', 'end'),
                                act('c', 'catch'), act('e', 'end', inputMappings={'type': '${context.error.type}'})],
                       chain('start', 'p', 'end') + chain('c', 'e'))
        self.assertEqual(run(Project(id='p', name='P', tasks=[task])).output, {'type': 'PYTHON_INVOCATION'})

    def test_an_external_command_that_cannot_start_is_named(self):
        project = Project(id='p', name='P', tasks=[one_step('main', act('x', 'basic', operation='external_command', command='no-such-program --x'))])
        result = run(project)
        self.assertEqual(result.status, 'failed')
        self.assertTrue(any("The command 'no-such-program' could not be started" in entry['message'] for entry in result.logs))


class SlowStepTests(unittest.TestCase):
    def warnings(self, step, limit):
        with patch.dict(os.environ, {'MINA_SLOW_STEP_SECONDS': limit}):
            result = run(Project(id='p', name='P', tasks=[one_step('main', step)]))
        self.assertEqual(result.status, 'completed')
        return result, [entry for entry in result.logs if entry.get('kind') == 'slowStep']

    def test_a_step_still_running_is_reported_again_each_time_the_elapsed_time_doubles(self):
        result, found = self.warnings(act('nap', 'basic', operation='sleep', duration=900, unit='milliseconds'), '0.2')
        self.assertEqual([entry['elapsedSeconds'] for entry in found], [.2, .4, .8])
        self.assertEqual(found[0]['message'], 'main / nap is still running after 0.2 seconds')
        self.assertEqual({(entry['level'], entry['runId'], entry['correlationId']) for entry in found}, {('WARN', result.run_id, result.correlation_id)})

    def test_fast_steps_an_unset_limit_and_a_bad_limit_report_nothing(self):
        nap = act('nap', 'basic', operation='sleep', duration=150, unit='milliseconds')
        for limit in ('5', '', '0', 'abc', '-1', 'nan'):
            with self.subTest(limit):
                self.assertEqual(self.warnings(nap, limit)[1], [])
        with patch.dict(os.environ, {'MINA_SLOW_STEP_SECONDS': 'abc'}), self.assertRaisesRegex(ValueError, "number of seconds, 0 or more, not 'abc'"):
            WorkflowRuntime.slow_step_seconds()

    def test_no_warning_follows_after_the_step_failed_or_the_job_was_cancelled(self):
        async def scenario():
            runtime = WorkflowRuntime()
            project = Project(id='p', name='P', tasks=[one_step('main', act('nap', 'basic', operation='sleep', duration=60000, unit='milliseconds'))])
            seen = []
            runtime.log_sink = lambda entry: seen.append(entry) if entry.get('kind') == 'slowStep' else None
            job = asyncio.create_task(runtime.run(project.tasks[0], {}, {}, {}, project=project))
            await asyncio.sleep(.3)
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)
            count = len(seen)
            await asyncio.sleep(.5)
            self.assertEqual((count, len(seen)), (2, 2))
            self.assertEqual(runtime.jobs_in_work(), [])
        with patch.dict(os.environ, {'MINA_SLOW_STEP_SECONDS': '0.1'}):
            asyncio.run(scenario())


class ExportedApplicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)
        child = subtask('child', [act('start', 'start'), act('nap', 'basic', operation='sleep', duration=6000, unit='milliseconds'), act('end', 'end')], chain('start', 'nap', 'end'))
        write_files(cls.folder, exported(Project(id='p', name='P', tasks=[
            one_step('main', act('call', 'call_task', taskId='child')), child,
            one_step('talk', python('def go(p):\n    print("printed \U0001F339")\n    if p.get("bad"):\n        raise ValueError("no")\n    return p\n')),
            one_step('nap', python('import threading, time\nbusy = getattr(threading, "busy", None) or []\nthreading.busy = busy\n'
                                   'def go(p):\n    busy.append(1)\n    seen = len(busy)\n    time.sleep(.5)\n    busy.pop()\n    return seen\n')),
            one_step('keys', python('def go(p):\n    return {(1, 2): 3}\n'))])))

    def environment(self, **values):
        clean = {key: value for key, value in os.environ.items() if not key.startswith(('MINA_', 'PYTHON'))}
        return {**clean, 'MINA_DATA_DIR': str(self.folder / 'data'), **values}

    def command(self, *arguments, **values):
        return subprocess.run([sys.executable, 'run.py', *arguments], cwd=self.folder, env=self.environment(**values),
                              capture_output=True, encoding='utf-8', timeout=60)

    def test_what_a_step_prints_does_not_mix_with_the_json_result(self):
        done = self.command('--task', 'talk', '--input', '{"a": 1}')
        self.assertEqual(json.loads(done.stdout)['r']['result'], {'a': 1})
        self.assertIn('printed \U0001F339', done.stderr)
        report = self.command('--qualify-task', 'talk', '--iterations', '3')
        self.assertEqual(json.loads(report.stdout)['successes'], 3)
        batch = self.folder / 'in.jsonl'
        batch.write_text('{"n": 1}\n{"n": 2}\n', encoding='utf-8')
        lines = self.command('--task', 'talk', '--batch-file', str(batch)).stdout.splitlines()
        self.assertEqual([json.loads(line)['output']['r']['result']['n'] for line in lines], [1, 2])

    def test_a_result_json_cannot_hold_is_explained_in_one_line(self):
        done = self.command('--task', 'keys')
        self.assertEqual((done.returncode, done.stdout), (1, ''))
        self.assertIn('The Task completed, but its result cannot be written as JSON', done.stderr)
        self.assertNotIn('Traceback', done.stderr)

    def test_timings_list_every_step_with_runs_and_failures(self):
        batch = self.folder / 'timed.jsonl'
        batch.write_text('{"n": 1}\n{"bad": true}\n{"n": 2}\n', encoding='utf-8')
        done = self.command('--task', 'talk', '--batch-file', str(batch), '--timings')
        self.assertEqual(len(done.stdout.splitlines()), 3)
        row = next(line for line in done.stderr.splitlines() if line.endswith('talk / p (python)'))
        self.assertEqual(row.split()[1:3], ['3', '1'])
        self.assertIn('average ms', done.stderr)
        self.assertNotIn('average ms', self.command('--task', 'talk').stderr)
        refused = self.command('--timings')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('--timings requires --task', refused.stderr)

    def test_the_health_port_lists_jobs_in_work_and_the_log_names_the_slow_step(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        log = self.folder / 'app.log'
        with log.open('wb') as stream:
            app = subprocess.Popen([sys.executable, 'run.py'], cwd=self.folder, stdout=subprocess.DEVNULL, stderr=stream,
                                   env=self.environment(MINA_HEALTH_PORT=str(port), MINA_SLOW_STEP_SECONDS='1', MINA_ENABLED_STARTERS='["main"]'))
            try:
                body, deadline = {'jobs': []}, time.monotonic() + 20
                while len(body['jobs']) < 2 or 'step' not in body['jobs'][1]:
                    self.assertLess(time.monotonic(), deadline, log.read_text('utf-8'))
                    try:
                        with urllib.request.urlopen(f'http://127.0.0.1:{port}/jobs', timeout=5) as answer:
                            body = json.load(answer)
                    except urllib.error.URLError:
                        pass
                    time.sleep(.05)
                self.assertEqual([(job['task'], job['step']) for job in body['jobs']], [('main', 'call'), ('child', 'nap')])
                self.assertEqual(body['total'], 2)
                self.assertEqual(set(body['jobs'][0]), {'task', 'taskId', 'runId', 'runningSeconds', 'step', 'stepSeconds'})
                while 'child / nap is still running after 1 seconds' not in log.read_text('utf-8'):
                    self.assertLess(time.monotonic(), deadline, log.read_text('utf-8'))
                    time.sleep(.05)
                # Every other entry of a job is written when it ends.
                self.assertNotIn('Job started', log.read_text('utf-8'))
            finally:
                app.kill()
                app.wait()

    def test_a_bad_slow_step_limit_is_refused_at_start(self):
        done = self.command(MINA_SLOW_STEP_SECONDS='soon')
        self.assertEqual(done.returncode, 2)
        self.assertIn('MINA_SLOW_STEP_SECONDS must be a number of seconds', done.stderr)

    def test_blocking_steps_run_side_by_side_whatever_the_number_of_cpus(self):
        lines = self.folder / 'naps.jsonl'
        lines.write_text('{}\n' * 24, encoding='utf-8')
        # Python alone allows (CPUs + 4) threads: at most 5 on one CPU.
        nap = [sys.executable, '-c', 'import os, sys; os.cpu_count = os.process_cpu_count = lambda: 1; sys.argv[0] = "run.py"\n'
               'from application.main import main; sys.exit(main())', '--task', 'nap', '--batch-file', str(lines), '--concurrency', '24']

        def peak(**values):
            done = subprocess.run(nap, cwd=self.folder, env=self.environment(**values), capture_output=True, encoding='utf-8', timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
            return max(json.loads(line)['output']['r']['result'] for line in done.stdout.splitlines())
        self.assertGreater(peak(), 12)
        self.assertEqual(peak(MINA_WORKER_THREADS='2'), 2)
        refused = self.command('--task', 'talk', MINA_WORKER_THREADS='many')
        self.assertEqual(refused.returncode, 2)
        self.assertIn("MINA_WORKER_THREADS must be a whole number between 1 and 1024, not 'many'", refused.stderr)

    def test_only_clients_on_the_same_machine_may_list_jobs(self):
        for peer, allowed in ((('127.0.0.1', 1), True), (('::1', 1, 0, 0), True), (('::ffff:127.0.0.1', 1, 0, 0), True),
                              (('10.0.0.8', 1), False), (('fe80::1%eth0', 1, 0, 0), False), (None, False), (('', 1), False)):
            with self.subTest(peer):
                self.assertEqual(_same_machine(peer), allowed)


if __name__ == '__main__':
    unittest.main()
