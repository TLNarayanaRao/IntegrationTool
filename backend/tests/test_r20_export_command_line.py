"""Command-line options of an exported Python application: task list, batch files and the health port."""
import asyncio
import json
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
import urllib.error
import urllib.request
from pathlib import Path

from app.models import Project
from backend.tests.test_cp_engine_hooks import archive, clean_environment, task


def project():
    double = task('double', [('start', 'start', {}), ('end', 'end', {'inputMappings': {'word': '${input.word}'}})])
    broken = task('broken', [('start', 'start', {}), ('stop', 'throw', {'message': 'Order rejected', 'code': 'E1'}), ('end', 'end', {})])
    timer = task('nightly', [('tick', 'timer', {'operation': 'schedule', 'scheduleMode': 'interval', 'repeatEnabled': True, 'interval': 60, 'unit': 'seconds'}),
                             ('end', 'end', {})], 'starter')
    return Project.model_validate({'id': 'cli', 'name': 'Cli', 'tasks': [timer, double, broken]})


class ExportCommandLineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.folder.cleanup)
        cls.root = Path(cls.folder.name)
        cls.package = archive(cls.folder.name, project())

    def run_app(self, *options, **environment):
        return subprocess.run([sys.executable, str(self.package), '--environment', 'local', *map(str, options)], cwd=self.root,
                              capture_output=True, text=True, encoding='utf-8', timeout=60, env=clean_environment(**environment))

    def test_tasks_are_listed(self):
        result = self.run_app('--list-tasks')
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {row['id']: row for row in json.loads(result.stdout)}
        self.assertEqual(rows['nightly'], {'id': 'nightly', 'name': rows['nightly']['name'], 'kind': 'starter', 'startsOn': 'timer'})
        self.assertNotIn('startsOn', rows['double'])

    def test_a_batch_keeps_order_and_reports_bad_lines(self):
        source, target = self.root / 'in.jsonl', self.root / 'out.jsonl'
        lines = [json.dumps({'word': f'\u00e9{number}'}, ensure_ascii=False) for number in range(40)]
        source.write_text('\n'.join([*lines[:3], 'not json', '', *lines[3:]]) + '\n', encoding='utf-8')
        result = self.run_app('--task', 'double', '--batch-file', source, '--output-file', target, '--concurrency', 8)
        self.assertEqual(result.returncode, 1, result.stderr)
        rows = [json.loads(line) for line in target.read_text(encoding='utf-8').splitlines()]
        self.assertEqual([row['line'] for row in rows], [1, 2, 3, 4, *range(6, 43)])
        self.assertEqual(rows[0], {'line': 1, 'status': 'completed', 'output': {'word': '\u00e90'}})
        self.assertIn('not valid JSON', rows[3]['error'])
        source.write_text(lines[0], encoding='utf-8')
        result = self.run_app('--task', 'double', '--batch-file', source)
        self.assertEqual((result.returncode, json.loads(result.stdout)['output']), (0, {'word': '\u00e90'}), result.stderr)
        result = self.run_app('--task', 'broken', '--batch-file', source)
        self.assertEqual(result.returncode, 1)
        self.assertIn('Order rejected', json.loads(result.stdout)['error'])

    def test_a_result_json_cannot_hold_fails_only_its_line(self):
        import app
        import app.json_exact as json_exact
        engine = 'app.raw_python_support.engine'  # the exported package layout
        with unittest.mock.patch.dict(sys.modules, {engine: app, f'{engine}.json_exact': json_exact}):
            from app.raw_python_support import batch_file
        source, target = self.root / 'odd.jsonl', self.root / 'odd-out.jsonl'
        source.write_text('{"n":1}\n{"n":2}\n{"n":3}\n', encoding='utf-8')

        async def run(payload):
            return {(1, 2): 'tuple key'} if payload['n'] == 2 else payload
        counts = asyncio.run(batch_file.run_batch(run, str(source), str(target)))
        rows = [json.loads(line) for line in target.read_text(encoding='utf-8').splitlines()]
        self.assertEqual((counts, [row['status'] for row in rows]), ({'completed': 2, 'failed': 1}, ['completed', 'failed', 'completed']))

    def test_a_stopped_batch_continues_after_its_last_result(self):
        source, target = self.root / 'resume.jsonl', self.root / 'resume-out.jsonl'
        source.write_text(''.join(json.dumps({'word': str(number)}) + '\n' for number in range(6)), encoding='utf-8')
        options = ('--task', 'double', '--batch-file', source, '--output-file', target, '--resume')
        result = self.run_app(*options)  # Nothing written yet: a normal run
        self.assertEqual(result.returncode, 0, result.stderr)
        complete = target.read_bytes()
        rows = complete.splitlines(keepends=True)
        kept = rows[0].replace(b'"0"', b'"kept"') + b'{"line":2,"status":"failed","error":"x"}\n'
        target.write_bytes(kept + rows[2][:9])  # stopped in the middle of line 3
        result = self.run_app(*options)
        self.assertEqual(result.returncode, 1, result.stderr)  # line 2 failed in the earlier run
        self.assertEqual(target.read_bytes(), kept + b''.join(rows[2:]))
        self.assertIn('continues after line 2', result.stderr)
        before = target.read_bytes()
        self.assertEqual(self.run_app(*options).returncode, 1)  # Everything is done: nothing runs again
        self.assertEqual(target.read_bytes(), before)
        self.assertEqual(self.run_app(*options[:-1]).returncode, 0)  # Without --resume the file starts again
        self.assertEqual(target.read_bytes(), complete)

    def test_resume_never_changes_a_file_that_is_no_result_file(self):
        source, target = self.root / 'resume-in.jsonl', self.root / 'notes.txt'
        source.write_text('{}\n', encoding='utf-8')
        for text in ('my notes\nmore\n', '{"line":2,"status":"completed"}\n{"line":1,"status":"completed"}\n{}\n', '[]\n[]\n'):
            target.write_text(text, encoding='utf-8')
            result = self.run_app('--task', 'double', '--batch-file', source, '--output-file', target, '--resume')
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn('not a result file', result.stderr)
            self.assertEqual(target.read_text(encoding='utf-8'), text)
        result = self.run_app('--task', 'double', '--batch-file', source, '--resume')
        self.assertEqual(result.returncode, 2)

    def test_a_replay_file_must_be_a_job_record(self):
        source = self.root / 'replay.json'
        source.write_text('[]', encoding='utf-8')
        result = self.run_app('--replay-file', source)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('not a MINA failed-job record', result.stderr)
        self.assertNotIn('Traceback', result.stderr)

    def test_wrong_batch_options_are_refused(self):
        source = self.root / 'same.jsonl'
        source.write_text('{}\n', encoding='utf-8')
        for options in (('--batch-file', source), ('--task', 'double', '--output-file', 'x'),
                        ('--task', 'double', '--batch-file', self.root / 'missing'), ('--task', 'nope', '--batch-file', source),
                        ('--task', 'double', '--batch-file', source, '--output-file', source),
                        ('--task', 'double', '--batch-file', source, '--concurrency', 0)):
            result = self.run_app(*options)
            self.assertEqual(result.returncode, 2, (options, result.stderr))
            self.assertNotIn('Traceback', result.stderr)
        self.assertEqual(source.read_text(encoding='utf-8'), '{}\n')

    def test_the_health_port_reports_live_and_ready(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        process = subprocess.Popen([sys.executable, str(self.package), '--environment', 'local'], cwd=self.root, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, env=clean_environment(MINA_HEALTH_PORT=str(port)))
        try:
            for _ in range(200):
                try:
                    with urllib.request.urlopen(f'http://127.0.0.1:{port}/ready', timeout=2) as response:
                        self.assertEqual(json.load(response)['status'], 'ready')
                    break
                except (urllib.error.URLError, OSError):
                    self.assertIsNone(process.poll())
                    time.sleep(.1)
            else:
                self.fail('never ready')
            with urllib.request.urlopen(f'http://127.0.0.1:{port}/live', timeout=2) as response:
                self.assertEqual(json.load(response), {'status': 'live'})
            with self.assertRaises(urllib.error.HTTPError) as missing:
                urllib.request.urlopen(f'http://127.0.0.1:{port}/other', timeout=2)
            self.assertEqual(missing.exception.code, 404)
            missing.exception.close()
            busy = self.run_app(MINA_HEALTH_PORT=str(port))
            self.assertEqual(busy.returncode, 2)
            self.assertIn('cannot be opened', busy.stderr)
        finally:
            process.kill()
            process.wait(10)
        self.assertEqual(self.run_app(MINA_HEALTH_PORT='abc').returncode, 2)


if __name__ == '__main__':
    unittest.main()
