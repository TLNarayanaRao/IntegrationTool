"""Exported applications on a real host: secrets in logs and reports, empty settings, metrics,
standard input, the service script without ps, and pipeline files written on Windows."""
import contextlib
import io
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import unittest.mock
import urllib.error
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from app import cicd_export, raw_python
from app.models import Project
from app.raw_python import engine_python_files
from app.raw_python_support.connection_probe import MASK, masked
from app.raw_python_support.deployment_values import deployment_overrides
from app.raw_python_support.runtime_ops import RuntimeOps
from backend.tests.test_cp_engine_hooks import clean_environment, task

SUPPORT = Path(raw_python.__file__).with_name('raw_python_support')


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class Answer(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(b'{"ok":true}')

    def log_message(self, *_):
        pass


class ExportedApplicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.folder.cleanup)
        cls.root = Path(cls.folder.name)
        cls.server = HTTPServer(('127.0.0.1', 0), Answer)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        cls.port = free_port()

        def listener(name, step):
            return task(name, [('in', 'http_listener', {'path': f'/{name}', 'method': 'GET', 'host': '127.0.0.1', 'port': cls.port}),
                               *step, ('end', 'end', {'inputMappings': {'ok': 'yes'}})], 'starter')
        project = Project.model_validate({'id': 'r23', 'name': 'R23', 'tasks': [
            listener('good', []), listener('bad', [('stop', 'throw', {'message': 'no', 'code': 'E'})]),
            task('echo', [('start', 'start', {}), ('end', 'end', {'inputMappings': {'word': '${input.word}'}})]),
            task('call', [('start', 'start', {}), ('get', 'http', {'operation': 'request', 'method': 'GET', 'resourceId': 'api',
                                                                  'path': '/orders?api_key=hush-query&page=2'}), ('end', 'end', {})])],
            'resources': [{'id': 'api', 'type': 'http', 'name': 'Api', 'config': {
                'baseUrl': f'http://127.0.0.1:{cls.server.server_port}', 'headers': {'Authorization': 'Bearer hush-header'}}}]})
        rows = [{'key': key, 'value': value, 'data_type': 'string'} for key, value in (
            ('region', 'EU'), ('db.pwd', 'hush-pwd'), ('db.password.prod', 'hush-prod'), ('headers', '{"Authorization": "Bearer hush-json"}'))]
        cls.package = cls.root / 'app.pympkg'
        with zipfile.ZipFile(cls.package, 'w') as output:
            for path, data in engine_python_files(project.model_dump(), {'local': rows}).items():
                output.writestr(path, data)

    def run_app(self, *options, stdin=None, **environment):
        return subprocess.run([sys.executable, str(self.package), *options], cwd=self.root, capture_output=True, timeout=60,
                              input=stdin, env=clean_environment(**environment))

    def test_a_request_is_logged_without_its_query_values(self):
        result = self.run_app('--task', 'call')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(b'hush', result.stderr)
        self.assertIn(b'/orders?api_key=********&page=********', result.stderr)

    def test_an_empty_environment_variable_means_the_default(self):
        for options in (('--task', 'echo'), ('--check',)):
            result = self.run_app(*options, MINA_ENVIRONMENT='')
            self.assertNotIn(b'Unknown packaged environment', result.stderr)
            self.assertNotIn(b'Select a packaged environment', result.stdout)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_misspelled_option_is_refused_in_every_mode(self):
        for mode in (('--check',), ('--list-tasks',), ('--show-config',), ('--task', 'echo'), ()):
            for wrong in (('--enviroment', 'prod'), ('prod',)):
                result = self.run_app(*mode, *wrong)
                self.assertEqual((result.returncode, result.stdout), (2, b''), (mode, wrong))
                self.assertIn(b'unrecognized arguments: ' + ' '.join(wrong).encode(), result.stderr)

    def test_the_check_accepts_the_options_of_every_run(self):
        for options in (('--environment', 'local'), ('--environment=local', '--task', 'echo', '--input', '{}'), ('--task', 'echo', '--input-file', 'missing.json'),
                        ('--task', 'echo', '--batch-file', 'a', '--output-file', 'b', '--resume', '--concurrency', '2'), ('--list-tasks',), ('--show-config',),
                        ('--qualify-task', 'echo', '--iterations', '5', '--duration-seconds', '1', '--max-error-rate', '0', '--max-p95-ms', '9',
                         '--max-memory-growth-mb', '9'), ('--replay-file', 'job.json'), ('--check-connections', '--timeout-seconds', '1'), ('--task', 'echo', '--raw-output')):
            result = self.run_app('--check', *options)
            self.assertEqual(result.returncode, 0, (options, result.stderr))
            self.assertTrue(json.loads(result.stdout)['ready'])
        self.assertIn(b'--batch-file', self.run_app('--check', '--help').stdout)

    def test_the_configuration_report_hides_every_secret(self):
        result = self.run_app('--show-config')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(b'hush', result.stdout)
        self.assertIn(b'"EU"', result.stdout)

    def test_input_from_another_program(self):
        for body in ('{"word": "\u00e9\u4f60"}'.encode(), b'\xef\xbb\xbf{"word": "\xc3\xa9\xe4\xbd\xa0"}'):
            result = self.run_app('--task', 'echo', '--input-file', '-', stdin=body)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {'word': '\u00e9\u4f60'})
        for body in (b'', b'{word: 1}', b'\xff\xfe{'):
            result = self.run_app('--task', 'echo', '--input-file', '-', stdin=body)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn(b'The standard input is not valid JSON', result.stderr)

    def test_metrics_count_jobs_per_starter(self):
        health = free_port()
        process = subprocess.Popen([sys.executable, str(self.package)], cwd=self.root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   env=clean_environment(MINA_HEALTH_PORT=str(health)))
        try:
            def get(port, path):
                with urllib.request.urlopen(f'http://127.0.0.1:{port}{path}', timeout=10) as response:
                    return response.headers['Content-Type'], response.read().decode()
            for _ in range(200):
                try:
                    get(health, '/ready')
                    break
                except (urllib.error.URLError, OSError):
                    self.assertIsNone(process.poll())
                    time.sleep(.1)
            kind, before = get(health, '/metrics')
            self.assertTrue(kind.startswith('text/plain'))
            self.assertIn('mina_jobs_total{starter="good",result="completed"} 0\n', before)
            self.assertIn('mina_ready 1\n', before)
            get(self.port, '/good')
            get(self.port, '/good')
            with self.assertRaises(urllib.error.HTTPError) as failed:
                get(self.port, '/bad')
            failed.exception.close()
            after = get(health, '/metrics')[1]
            self.assertIn('mina_jobs_total{starter="good",result="completed"} 2\n', after)
            self.assertIn('mina_jobs_total{starter="bad",result="failed"} 1\n', after)
        finally:
            process.kill()
            process.wait(10)


class LogAndReportTests(unittest.TestCase):
    @staticmethod
    def main_names(*names):
        """Definitions of engine_main.py, which only imports inside an exported application."""
        import ast
        tree = ast.parse((SUPPORT / 'engine_main.py').read_text(encoding='utf-8'))
        tree.body = [node for node in tree.body if getattr(node, 'name', None) in names]
        module = types.SimpleNamespace(json=json, logging=logging)
        exec(compile(tree, 'engine_main.py', 'exec'), vars(module))
        return module

    def test_json_log_lines_are_json_and_have_a_time_and_level(self):
        formatter = self.main_names('_JsonLogFormatter')._JsonLogFormatter()

        def line(message):
            text = formatter.format(logging.LogRecord('mine', logging.WARNING, 'f', 1, message, (), None))
            return json.loads(text, parse_constant=lambda name: self.fail(f'{name} is not JSON'))
        row = line('{"order": 7, "rate": NaN}')
        self.assertEqual((row['order'], row['rate'], row['level'], row['logger']), (7, 'NaN', 'WARNING', 'mine'))
        self.assertTrue(row['time'])
        self.assertEqual(line('{"time": "t", "level": "INFO"}')['time'], 't')

    def test_debug_logs_of_libraries_hold_no_credentials(self):
        module = self.main_names('_hide_url_secrets', '_without_url_secrets', '_protect_library_logs')
        loggers = [logging.getLogger(name) for name in ('hpack', 'websockets')]
        http, root = logging.getLogger('httpx'), logging.getLogger()
        before = [(item, item.level) for item in (*loggers, root)]
        filters = list(http.filters)
        try:
            for item in loggers:
                item.setLevel(logging.NOTSET)
            root.setLevel(logging.DEBUG)
            module._protect_library_logs()
            self.assertEqual([logging.getLogger(name).isEnabledFor(logging.DEBUG) for name in ('hpack.hpack', 'websockets.client')], [False, False])
        finally:
            http.filters[:] = filters
            for item, level in before:
                item.setLevel(level)
        self.assertEqual(module._without_url_secrets('https://u:p@ss@h/x?sig=a=b&n'), 'https://********@h/x?sig=********&n')

    def test_logins_inside_addresses_are_masked(self):
        for value, expected in (
                ('jdbc:oracle:thin:scott/hush@//h:1521/x', f'jdbc:oracle:thin:{MASK}@//h:1521/x'),
                ('postgresql://u:pa/hush@h/x', f'postgresql://{MASK}@h/x'),
                ('postgresql://u:pa@hush@h/x', f'postgresql://{MASK}@h/x'),
                ('Password=hush;Server=h', f'Password={MASK};Server=h'),
                ('https://h/x?client_secret=hush&page=2', f'https://h/x?client_secret={MASK}&page=2')):
            self.assertEqual(masked('url', value), expected)
        self.assertEqual(masked('headers', {'Authorization': 'Basic hush', 'Accept': 'a/b'}), {'Authorization': MASK, 'Accept': 'a/b'})
        for value in ('jdbc:oracle:thin:@//h:1521/x', 'https://h:8443/users/@me', 'https://h/x?to=a@b.c', '{"a": 1}', '[not json', 'https://h/{id}'):
            self.assertEqual(masked('url', value), value)
        self.assertEqual(masked('oauthTokenUrl', 'https://h/token'), 'https://h/token')

    def test_metric_labels_are_escaped(self):
        ops = RuntimeOps()
        ops.release('a"b\\c\nd', True)
        text = ops.metrics({'status': 'starting', 'jobsInFlight': 0, 'startersRetrying': 0})
        self.assertIn('mina_jobs_total{starter="a\\"b\\\\c\\nd",result="completed"} 1\n', text)
        self.assertIn('mina_ready 0\n', text)

    def test_an_unreadable_secret_file_says_why(self):
        with self.assertRaisesRegex(ValueError, r'^MINA_SECRET_FILE must provide a readable JSON object: No such file'):
            deployment_overrides('no-such-file.json', '')
        with tempfile.TemporaryDirectory() as home, unittest.mock.patch.dict(os.environ, HOME=home, USERPROFILE=home):
            Path(home, 's.json').write_text('{"a": "b"}', encoding='utf-8')
            self.assertEqual(deployment_overrides('~/s.json', ''), {'a': 'b'})


class PipelineTests(unittest.TestCase):
    def test_a_secrets_file_with_a_byte_order_mark_or_none_at_all(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'releases.json').write_text(json.dumps({'releases': [{'app': 'a', 'requiredSecrets': {'dev': ['x']}}]}), encoding='utf-8')
            (root / 'secrets.json').write_text('{"x": "y"}', encoding='utf-8-sig')

            def call(name):
                output = io.StringIO()
                with contextlib.redirect_stderr(output), contextlib.redirect_stdout(output):
                    code = cicd_export.main(['secrets', '--dist', folder, '--environment', 'dev', '--secrets-file', str(root / name)])
                return code, output.getvalue()
            self.assertEqual(call('secrets.json')[0], 0)
            code, text = call('missing.json')
            self.assertEqual(code, 1)
            self.assertIn('Cannot read --secrets-file', text)

    def test_replicas_must_be_a_whole_number(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'dev.yaml')
            for layout in ('apps: {a: {replicas: %s}}', 'deploy: {kubernetes: {replicas: %s}}'):
                for value, shown in (('two', "'two'"), ('-1', '-1'), ('1.5', '1.5'), ('true', 'True'), ('1000', '1000')):
                    path.write_text(layout % value, encoding='utf-8')
                    with self.assertRaises(cicd_export.CicdError) as wrong:
                        cicd_export.load_environment(path)
                    self.assertIn('dev.yaml', str(wrong.exception))
                    self.assertIn(f'.replicas {shown} must be a whole number', str(wrong.exception))
                for value in ('0', '3', '"2"', ''):
                    path.write_text(layout % value, encoding='utf-8')
                    cicd_export.load_environment(path)

    def test_a_smoke_task_may_print_any_text(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder, 'a.pympkg')
            with zipfile.ZipFile(archive, 'w') as output:
                output.writestr('run.py', 'import sys\nsys.stdout.buffer.write("\\u00c1\\u4f60".encode())\n')
            self.assertEqual(cicd_export.smoke_task(archive, 'dev', sys.executable, 't', '{}'), (0, '\u00c1\u4f60'))


@unittest.skipUnless(sys.platform.startswith('linux'), 'service.sh needs a POSIX shell')
class ServiceScriptTests(unittest.TestCase):
    def test_a_host_without_ps(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copy(SUPPORT / 'service.sh', root / 'service.sh')
            (root / '.venv' / 'bin').mkdir(parents=True)
            (root / '.venv' / 'bin' / 'python').symlink_to(sys.executable)
            (root / 'run.py').write_text('import json, os, signal, time\njson.dump(dict(os.environ), open("seen.json", "w"))\n'
                                         'signal.signal(signal.SIGTERM, lambda *_: exit(0))\ntime.sleep(60)\n')
            (root / 'app.env').write_text('  # note\n   \nexport FIRST=1\n SECOND= two \n')
            tools = root / 'tools'
            tools.mkdir()
            for name in ('sh', 'cat', 'dirname', 'env', 'nohup', 'sleep', 'mkdir', 'chmod', 'rm', 'tail', 'cut', 'tr'):
                (tools / name).symlink_to(shutil.which(name))

            def call(command):
                return subprocess.run([str(tools / 'sh'), str(root / 'service.sh'), command], capture_output=True, text=True, timeout=30,
                                      env={'PATH': str(tools)})
            started = call('start')
            self.assertEqual(started.returncode, 0, started.stderr)
            process = int((root / 'service.pid').read_text())
            try:
                self.assertIn('Running', call('status').stdout)
                self.assertIn('Already running', call('start').stdout)
                seen = json.loads((root / 'seen.json').read_text())
                self.assertEqual((seen['FIRST'], seen['SECOND']), ('1', ' two '))
                self.assertIn('Stopped', call('stop').stdout)
                self.assertEqual(call('status').returncode, 3)
                (root / 'app.env').write_text('# note\n\nFIRST=1\nhush-value\n')
                wrong = call('run')
                self.assertEqual((wrong.returncode, wrong.stderr), (1, 'app.env: line 4 is not NAME=value\n'))
            finally:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(process, 9)
                    self.fail('stop left the application running')


if __name__ == '__main__':
    unittest.main()
