"""deploy-control-plane.sh against a real Control Plane, over a network that fails.

The Control Plane is a temporary one on a loopback port (test_cicd_delivery_team.ControlPlaneFixture).
A small proxy in front of it drops, delays or refuses the requests a test names. Needs Linux.
"""
from __future__ import annotations

import http.client
import json
import os
import subprocess
import sys
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_cicd_delivery_team as fixture  # noqa: E402  (as a module: its tests are not collected again)

APP = fixture.APP
GREETING = 'hi \U0001F339 ❤️ \U0001F468‍\U0001F469‍\U0001F467 \U0001F1EE\U0001F1F3 '
FAST = {'MINA_RELEASE_BAKE_SECONDS': '0', 'MINA_RELEASE_STRATEGY': 'all-at-once', 'MINA_RELEASE_WAIT_MINUTES': '3'}


class Proxy:
    """Passes requests on. ``faults``: [part of 'METHOD /path', what happens, how often]."""

    def __init__(self, port: int):
        self.faults, self.seen, self.lock = [], [], threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def handle_any(self):
                body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
                line = f'{self.command} {self.path}'
                with owner.lock:
                    owner.seen.append(line)
                    fault = next((row for row in owner.faults if row[0] in line and row[2] > 0), [None, None, 0])
                    fault[2] -= 1
                kind = fault[1]
                if isinstance(kind, int):  # what a load balancer answers while the server restarts
                    return self.reply(kind, {}, b'<html>busy</html>')
                if kind == 'before':
                    return self.drop()
                connection = http.client.HTTPConnection('127.0.0.1', port, timeout=200)
                connection.request(self.command, self.path, body, {key: value for key, value in self.headers.items() if key.lower() != 'host'})
                answer = connection.getresponse()
                data = answer.read()
                connection.close()
                if kind == 'after':  # the work was done, the answer is lost
                    return self.drop()
                headers = {key: value for key, value in answer.getheaders()
                           if key.lower() not in {'content-length', 'transfer-encoding', 'connection', 'date', 'server'}}
                return self.reply(answer.status, headers, data)
            do_GET = do_POST = do_PUT = do_DELETE = handle_any

            def drop(self):
                self.close_connection = True
                self.connection.close()

            def reply(self, status, headers, data):
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Page(BaseHTTPRequestHandler):
    """An application's own address: /ok answers, everything else is broken."""

    def do_GET(self):
        self.send_response(200 if self.path == '/ok' else 500)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def log_message(self, *args):
        pass


@unittest.skipUnless(fixture.LINUX, 'bash, curl and sha256sum on Linux are required')
class DeployOverABadNetwork(fixture.ControlPlaneFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.proxy = Proxy(cls.port)
        cls.addClassCleanup(cls.proxy.close)
        cls.page = ThreadingHTTPServer(('127.0.0.1', 0), Page)
        threading.Thread(target=cls.page.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.page.server_close)
        cls.addClassCleanup(cls.page.shutdown)
        cls.build('2.0.0')
        cls.build('3.0.0', ['partner.key'])
        for version in ('1.0.0', '1.1.0'):
            cls.build(version, name=f'timer-{version}', sample='scheduler-logging')

    @classmethod
    def build(cls, version, secret_names=(), name=None, greeting=GREETING, sample='rest-service'):
        """The sample with a log message full of symbols, and with the given secret properties."""
        document = json.loads((ROOT / f'frontend/public/samples/{sample}.json').read_text(encoding='utf-8'))
        document['properties'] = {'dev': [{'key': 'greeting', 'value': greeting + version, 'data_type': 'string'},
                                          *({'key': key, 'value': 'placeholder', 'data_type': 'password'} for key in secret_names)]}
        document['active_environment'] = 'dev'
        log = next(step for step in document['tasks'][0]['activities'] if step['type'] == 'log')
        log['name'] = 'Log \U0001F339'
        log['config']['message'] = ' '.join('${properties.%s}' % key for key in ('greeting', *secret_names))
        project = cls.work / f'project-{name or version}.json'
        project.write_text(json.dumps(document, ensure_ascii=False), encoding='utf-8')
        result = subprocess.run([sys.executable, str(ROOT / 'CICD/scripts/mina_export.py'), 'export', '--project', str(project), '--version', version,
                                 '--output-dir', str(cls.work / (name or version))], capture_output=True, text=True, cwd=ROOT, timeout=300,
                                env={**os.environ, 'MINA_DATA_DIR': str(cls.work / 'studio')})
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)

    def setUp(self):
        self.proxy.faults, self.proxy.seen = [], []
        self.summary = self.work / 'summary.md'
        self.summary.unlink(missing_ok=True)

    def through(self, version='1.0.0', **changes):
        return self.deploy(version, **{'MINA_CONTROL_PLANE_URL': self.proxy.base, 'GITHUB_STEP_SUMMARY': str(self.summary), **FAST, **changes})

    def running(self, environment='dev', app=APP):
        return [item['packageId'].split(':')[1] for item in self.rows('orders')
                if item['state'] == 'RUNNING' and item['environment'] == environment and item['packageId'].startswith(app + ':')]

    def ops(self, operation, *args, **changes):
        env = {key: value for key, value in os.environ.items() if not key.startswith(('MINA_', 'GITHUB_'))}
        env.update({'MINA_CONTROL_PLANE_URL': self.base, 'MINA_DEPLOY_USERNAME': 'deployer', 'MINA_DEPLOY_PASSWORD': self.password, **changes})
        result = subprocess.run([sys.executable, str(ROOT / 'CICD/scripts/mina_ops.py'), operation, *args], capture_output=True, text=True,
                                timeout=300, env=env)
        return result.returncode, result.stdout + result.stderr

    def verify_url(self, version, path):
        """As apps.<app>.verify_url in the environment file does."""
        file = self.work / version / APP / 'deploy-dev.env'
        before = file.read_text(encoding='utf-8')
        self.addCleanup(file.write_text, before, encoding='utf-8')
        file.write_text(before + f'MINA_VERIFY_URL=http://127.0.0.1:{self.page.server_port}{path}\nMINA_VERIFY_SECONDS=1\n', encoding='utf-8')

    def test_1_a_dry_run_stores_nothing(self):
        code, output = self.through(MINA_RELEASE_PLAN_ONLY='true')
        self.assertEqual(code, 0, output)
        self.assertIn('first deployment of 1.0.0', output)
        self.assertIn('plan: mode=create problems=[]', output)
        self.assertEqual(self.call('/api/packages'), [])
        self.assertFalse([line for line in self.proxy.seen if line.startswith('POST')], self.proxy.seen)
        self.assertIn('dry run, nothing was changed', self.summary.read_text(encoding='utf-8'))

    def test_2_a_first_deployment_survives_lost_and_refused_requests(self):
        self.proxy.faults = [['deployment-targets', 503, 1], ['POST /api/packages', 'after', 1], ['POST /api/releases/plan', 502, 1],
                             ['POST /api/releases', 'none', 2], ['POST /api/releases', 'after', 1]]
        code, output = self.through()
        self.assertEqual((code, self.running()), (0, ['1.0.0']), output)
        self.assertIn('trying again', output)
        self.assertIn('already stored with the same SHA-256', output)
        self.assertEqual(len(self.call('/api/releases')), 1, 'the repeated request must not start a second release')
        self.assertIn(f'| {APP} | 1.0.0 | first deployment of 1.0.0 | deployed |', self.summary.read_text(encoding='utf-8'))

    def test_3_an_upgrade_says_what_changes_and_shows_no_value(self):
        code, output = self.through('2.0.0', MINA_RELEASE_COMMENT='release \U0001F339 ❤️ \U0001F600')
        self.assertEqual((code, self.running()), (0, ['2.0.0']), output)
        self.assertIn('1.0.0 -> 2.0.0', output)
        self.assertIn('tasks with other activities: api', output)
        self.assertNotIn(GREETING, output)
        self.assertIn('tasks with other activities: api', self.summary.read_text(encoding='utf-8'))
        self.assertIn('\U0001F339 ❤️ \U0001F600', json.dumps(self.call('/api/releases'), ensure_ascii=False))
        tasks = self.call(f'/api/packages/{APP}/2.0.0/tasks')
        self.assertIn('Log \U0001F339', [step['name'] for step in tasks[0]['activities']])

    def test_4_a_failed_check_of_the_application_returns_to_the_version_before(self):
        self.verify_url('1.1.0', '/broken')
        code, output = self.through('1.1.0')
        self.assertEqual((code, self.running()), (1, ['2.0.0']), output)
        self.assertIn('returned to the version before', output)
        self.assertIn('**Failed:** verify_url did not answer as expected (500)', self.summary.read_text(encoding='utf-8'))

    def test_5_a_good_check_and_the_choice_to_keep_a_version(self):
        self.verify_url('1.1.0', '/broken')
        code, output = self.through('1.1.0', MINA_VERIFY_ROLLBACK='false')
        self.assertEqual((code, self.running()), (1, ['1.1.0']), output)
        self.assertIn('was left running', output)
        self.verify_url('2.0.0', '/ok')
        code, output = self.through('2.0.0')
        self.assertEqual((code, self.running()), (0, ['2.0.0']), output)
        self.assertIn('verified: HTTP 200', output)

    def test_6_a_new_secret_is_named_before_anything_is_stored(self):
        code, output = self.through('3.0.0')
        self.assertEqual((code, self.running()), (1, ['2.0.0']), output)
        self.assertIn('needs new secrets in dev: partner.key', output)
        self.assertIn('MINA_SECRETS_JSON', output)
        self.assertFalse([line for line in self.proxy.seen if line.startswith('POST')], self.proxy.seen)

    def test_7_a_new_secret_is_stored_before_the_upgrade(self):
        folder = self.work / 'secrets'
        folder.mkdir()
        value = 'pä\U0001F339ss-word'
        (folder / f'{APP}.json').write_text(json.dumps({'partner.key': value}), encoding='utf-8')
        code, output = self.through('3.0.0', MINA_SECRETS_DIR=str(folder))
        self.assertNotIn(value, output)
        self.assertEqual((code, self.running()), (0, ['3.0.0']), output)
        self.assertIn('stored the new secrets: partner.key', output)

    def test_8_other_content_under_a_stored_version_fails_the_dry_run(self):
        self.build('2.0.0', name='other', greeting='different ')
        code, output = self.through('other', MINA_RELEASE_PLAN_ONLY='true')
        self.assertEqual(code, 1, output)
        self.assertIn('already stored with different content', output)

    def test_9_an_unreachable_control_plane_and_pasted_line_ends(self):
        started = time.monotonic()
        code, output = self.through(MINA_CONTROL_PLANE_URL='http://127.0.0.1:9', MINA_API_ATTEMPTS='2')
        self.assertEqual(code, 1)
        self.assertIn('cannot reach the Control Plane at http://127.0.0.1:9', output)
        self.assertIn('Check MINA_CONTROL_PLANE_URL', output)
        self.assertLess(time.monotonic() - started, 30)
        code, output = self.through('2.0.0', MINA_CONTROL_PLANE_URL=f' {self.base}/\n', MINA_DEPLOY_USERNAME='deployer\n',
                                    MINA_DEPLOY_PASSWORD=self.password + '\r\n', MINA_RELEASE_PLAN_ONLY='true')
        self.assertEqual(code, 0, output)
        code, output = self.ops('status', '--environment', 'dev', '--apps', APP, MINA_CONTROL_PLANE_URL=self.base + '\n',
                                MINA_DEPLOY_PASSWORD=self.password + '\n')
        self.assertEqual(code, 0, output)

    def test_a_promote_and_compare_between_environments(self):
        token = self.call('/api/governance/service-accounts', {
            'name': 'promoter', 'username': 'promoter', 'teamId': 'orders', 'scopes': ['read', 'deploy', 'operate', 'secrets'],
            'environmentScopes': {name: ['deploy', 'operate', 'secrets'] for name in ('dev', 'qa')}})['token']
        user = {'MINA_DEPLOY_USERNAME': 'promoter', 'MINA_DEPLOY_PASSWORD': token}
        app = 'sample-scheduler-logging'  # without a listener, so it can run twice on this machine
        for version, environment in (('1.0.0', 'qa'), ('1.1.0', 'dev')):
            code, output = self.deploy(f'timer-{version}', environment, **user, **FAST)
            self.assertEqual((code, self.running(environment, app)), (0, [version]), output)
        code, output = self.ops('compare', '--environment', 'qa', '--apps', app, '--options', 'with=dev', **user)
        self.assertEqual(code, 1, output)
        self.assertIn('different: qa has 1.0.0, dev has 1.1.0', output)
        code, output = self.ops('preview', '--environment', 'qa', '--apps', app, '--options', 'version=1.1.0', **user)
        self.assertEqual(code, 0, output)
        self.assertIn('1.0.0 -> 1.1.0', output)
        code, output = self.ops('promote', '--environment', 'qa', '--apps', app, '--options', 'from=dev bake_seconds=0', **user)
        self.assertEqual((code, self.running('qa', app)), (0, ['1.1.0']), output)
        code, output = self.ops('compare', '--environment', 'qa', '--apps', app, '--options', 'with=dev', **user)
        self.assertEqual(code, 0, output)

    def test_b_a_secret_stored_early_counts_and_a_newer_value_is_still_sent(self):
        self.build('4.0.0', ['partner.key', 'late.key'])
        archive = next((self.work / '4.0.0' / APP).glob('*.pympkg'))
        request = urllib.request.Request(self.base + '/api/packages?teamId=orders', method='POST', headers={
            'X-Admin-Key': self.key, 'Content-Type': 'multipart/form-data; boundary=b0undary'},
            data=b'--b0undary\r\nContent-Disposition: form-data; name="file"; filename="' + archive.name.encode()
            + b'"\r\n\r\n' + archive.read_bytes() + b'\r\n--b0undary--\r\n')
        urllib.request.urlopen(request, timeout=60).close()
        where = ('--environment', 'dev', '--apps', APP, '--options', 'version=4.0.0')
        code, output = self.ops('preview', *where)
        self.assertIn('new secrets that this deployment does not have: late.key', output)
        code, output = self.ops('update-secrets', *where, MINA_SECRETS_JSON='{"late.key": "first-value"}')
        self.assertEqual(code, 0, output)
        code, output = self.ops('preview', *where)
        self.assertEqual(code, 0, output)
        self.assertIn('new secrets, stored already: late.key', output)
        self.assertNotIn('does not have', output)
        code, output = self.through('4.0.0', MINA_RELEASE_PLAN_ONLY='true')
        self.assertEqual(code, 0, output)
        folder = self.work / 'later'
        folder.mkdir()
        (folder / f'{APP}.json').write_text('{"late.key": "second-value"}', encoding='utf-8')
        code, output = self.through('4.0.0', MINA_SECRETS_DIR=str(folder))  # the newer value goes first, then the release
        self.assertEqual((code, self.running()), (0, ['4.0.0']), output)
        self.assertIn('stored the new secrets: late.key', output)

    def test_c_a_secret_stored_early_does_not_need_a_value_in_the_pipeline(self):
        self.build('5.0.0', ['partner.key', 'late.key', 'last.key'])
        self.assertEqual(self.through('5.0.0', MINA_RELEASE_PLAN_ONLY='true')[0], 0)
        code, output = self.through('5.0.0')  # refused before anything is stored
        self.assertEqual((code, self.running()), (1, ['4.0.0']), output)
        archive = next((self.work / '5.0.0' / APP).glob('*.pympkg'))
        request = urllib.request.Request(self.base + '/api/packages?teamId=orders', method='POST', headers={
            'X-Admin-Key': self.key, 'Content-Type': 'multipart/form-data; boundary=b0undary'},
            data=b'--b0undary\r\nContent-Disposition: form-data; name="file"; filename="' + archive.name.encode()
            + b'"\r\n\r\n' + archive.read_bytes() + b'\r\n--b0undary--\r\n')
        urllib.request.urlopen(request, timeout=60).close()
        code, output = self.ops('update-secrets', '--environment', 'dev', '--apps', APP, '--options', 'version=5.0.0', MINA_SECRETS_JSON='{"last.key": "x-value"}')
        self.assertEqual(code, 0, output)
        code, output = self.through('5.0.0')
        self.assertEqual((code, self.running()), (0, ['5.0.0']), output)


if __name__ == '__main__':
    unittest.main()
