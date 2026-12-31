"""Python export defects found in round 32: numeric secrets, stop signals, exact numbers, back-off, one-shot starters."""
import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from app.main import build_deployment_archive
from app.models import Project
from app.raw_python_support.deployment_values import typed_override

SUPPORT = Path(__file__).parents[1] / 'app/raw_python_support'
EXACT = '{"amount": 12345678901234567.89}'


def app(activities, folder, properties=(), more_tasks=()):
    def task(id, steps):
        return {'id': id, 'name': id.title(), 'kind': 'starter', 'activities': steps, 'transitions': [
            {'id': f'{id}{n}', 'source': a['id'], 'target': b['id']} for n, (a, b) in enumerate(zip(steps, steps[1:]))]}
    project = Project.model_validate({'id': 'r32', 'name': 'R32', 'properties': {'local': list(properties)},
                                      'tasks': [task('main', activities), *(task(*item) for item in more_tasks)]})
    raw, *_ = build_deployment_archive(project, 'on-prem', ['local'], None, 'python-engine', None)
    zipfile.ZipFile(io.BytesIO(raw)).extractall(folder)


START = {'id': 'Start', 'name': 'Start', 'type': 'start'}
END = {'id': 'End', 'name': 'End', 'type': 'end'}


class Export(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(holder.cleanup)
        self.folder = Path(holder.name)

    def environment(self, **values):
        return {**{key: value for key, value in os.environ.items() if not key.startswith('MINA_')},
                'MINA_DATA_DIR': str(self.folder / 'data'), **values}

    def run_app(self, *arguments, script='run.py', **values):
        stdin = values.pop('stdin', None)
        return subprocess.run([sys.executable, script, *arguments], cwd=self.folder, input=stdin, capture_output=True, text=True,
                              encoding='utf-8', timeout=60, env=self.environment(**values))

    def test_a_secret_written_as_a_number_stays_hidden_text(self):
        app([START, {'id': 'Log', 'name': 'Log', 'type': 'log', 'config': {'message': 'with ${properties.db.password}'}}, END],
            self.folder, [{'key': 'db.password', 'value': 'x', 'data_type': 'password'}])
        result = self.run_app('--task', 'main', MINA_SECRET_VALUES='{"db.password": 98765432}')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('98765432', result.stdout + result.stderr)
        self.assertIn('with ****', result.stderr)

    def test_inputs_keep_every_digit(self):
        app([START, {**END, 'config': {'inputMappings': {'amount': '${Start.amount}'}}}], self.folder)
        (self.folder / 'lines.jsonl').write_text(EXACT + '\n', encoding='utf-8')
        for name, result in (('--input', self.run_app('--task', 'main', '--input', EXACT)),
                             ('stdin', self.run_app('--task', 'main', '--input-file', '-', stdin=EXACT)),
                             ('batch', self.run_app('--task', 'main', '--batch-file', 'lines.jsonl'))):
            with self.subTest(name):
                self.assertIn('12345678901234567.89', result.stdout, result.stderr)

    def test_a_starter_task_that_runs_once_is_counted(self):
        app([START, {'id': 'Bad', 'name': 'Bad', 'type': 'throw', 'config': {'message': 'no'}}, END], self.folder,
            more_tasks=[('tick', [{'id': 'T', 'name': 'T', 'type': 'timer', 'config': {'interval': 1, 'intervalUnit': 'seconds'}}, END])])
        status = self.folder / 'status.json'
        with open(self.folder / 'out.log', 'wb') as log:
            running = subprocess.Popen([sys.executable, 'run.py'], cwd=self.folder, stdout=log, stderr=log,
                                       env=self.environment(MINA_RUNTIME_STATUS_FILE=str(status)))
        self.addCleanup(running.wait)
        self.addCleanup(running.kill)
        found, deadline = None, time.monotonic() + 30
        while time.monotonic() < deadline and not (found and found.get('failed')):
            time.sleep(.2)
            try: found = json.loads(status.read_text(encoding='utf-8'))['starters'].get('main')
            except (OSError, ValueError): pass
        self.assertEqual((found or {}).get('failed'), 1, (self.folder / 'out.log').read_text(encoding='utf-8')[-1500:])

    @unittest.skipIf(os.name == 'nt', 'SIGTERM needs Linux')
    def test_sigterm_ends_a_command_and_the_program_it_started(self):
        app([START, {'id': 'Run', 'name': 'Run', 'type': 'basic', 'config': {'operation': 'external_command', 'command': 'sleep 47', 'timeout': 60}}, END],
            self.folder)
        with open(self.folder / 'out.log', 'wb') as log:
            running = subprocess.Popen([sys.executable, 'run.py', '--task', 'main'], cwd=self.folder, stdout=log, stderr=log,
                                       env=self.environment())
        time.sleep(6)
        running.send_signal(signal.SIGTERM)
        self.assertEqual(running.wait(20), 143)
        self.assertIn('Stop signal received', (self.folder / 'out.log').read_text(encoding='utf-8'))


class Units(unittest.TestCase):
    def test_text_values_become_text(self):
        for kind in ('string', 'password', 'dateTime'):
            self.assertEqual([typed_override(kind, value) for value in (7, 1.5, True, 'a', None)], ['7', '1.5', 'true', 'a', None])
        self.assertEqual(typed_override('integer', 7), 7)
        self.assertEqual(typed_override('json', {'a': 1}), {'a': 1})

    def test_the_back_off_starts_again_after_an_idle_poll(self):
        source = (SUPPORT / 'engine_main.py').read_text(encoding='utf-8')
        idle = source[source.index('if not _event_available(output):'):]
        self.assertIn('retry_delay = 1.0', idle[:idle.index('continue')])

    def test_every_single_command_ends_cleanly_on_sigterm(self):
        source = (SUPPORT / 'engine_main.py').read_text(encoding='utf-8')
        for name in ('_qualify_task', '_replay_job', '_run_cli_batch', '_run_cli_task'):
            self.assertRegex(source, rf'_run_async\(_until_terminated\({name}\(')

    def test_app_env_may_start_with_a_byte_order_mark(self):
        text = (SUPPORT / 'service.sh').read_bytes()
        self.assertNotIn(b'\r\n', text)
        self.assertIn(rb'\357\273\277', text)
        self.assertTrue(re.search(rb'"\$number" -eq 1', text))


if __name__ == '__main__':
    unittest.main()
