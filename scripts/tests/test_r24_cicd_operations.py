"""CICD/scripts/mina_ops.py against a small stand-in for the Control Plane API.

Runs on every platform. The real Control Plane is used in test_r24_cicd_control_plane.py.
"""
from __future__ import annotations

import base64
import contextlib
import importlib.util
import io
import json
import os
import re
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qsl, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('mina_ops', ROOT / 'CICD' / 'scripts' / 'mina_ops.py')
ops = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ops)

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

TOKEN = 'mina-sa_' + 'a' * 43
ALLOWED = {'start': {'DEPLOYED', 'STOPPED', 'FAILED'}, 'stop': {'RUNNING', 'FAILED'}, 'restart': {'RUNNING', 'STOPPED', 'FAILED'},
           'kill': {'RUNNING'}, 'undeploy': {'DEPLOYED', 'STOPPED', 'FAILED'}}


class FakeControlPlane:
    """Just enough state to show whether the tool did the right calls in the right order."""

    def __init__(self):
        self.lock, self.clock, self.changes, self.calls = threading.RLock(), 0, [], []
        self.items, self.intake, self.releases, self.commands, self.failed, self.faults = {}, {}, [], [], [], []
        self.unhealthy, self.job_status, self.versions = set(), 'SUCCEEDED', []
        self.packages = {}  # by 'app:version'
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def handle_any(self):
                body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
                parts = urlsplit(self.path)
                with owner.lock:
                    status, value, headers = owner.answer(self.command, unquote(parts.path), dict(parse_qsl(parts.query)),
                                                          json.loads(body) if body else None, self.headers)
                data = value if isinstance(value, bytes) else json.dumps(value).encode()
                self.send_response(status)
                for name, text in headers.items():
                    self.send_header(name, text)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_POST = do_PUT = do_DELETE = handle_any

            def log_message(self, *args):
                pass
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .02}, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def now(self):
        self.clock += 1
        return f'2026-12-30T10:{self.clock // 60:02}:{self.clock % 60:02}+00:00'

    def add(self, name, app='orders', version='1.0.0', state='RUNNING', team='orders', environment='dev', instances=1, **extra):
        item = {'id': name, 'packageId': f'{app}:{version}', 'application': extra.pop('application', app.title()), 'state': state, 'teamId': team,
                'environment': environment, 'dataPlaneId': 'linux-1', 'namespace': team, 'desiredInstances': instances, 'createdAt': self.now(),
                'secrets': [{'name': 'DB_PASSWORD'}], **extra}
        self.items[name] = item
        self.settle(item)
        return item

    def settle(self, item):
        running = item['state'] == 'RUNNING'
        item['instances'] = [{'id': f"{item['id']}-{index}", 'state': 'RUNNING' if running else 'STOPPED'} for index in range(item['desiredInstances'])]
        item['updatedAt'] = self.now()
        bad = item['id'] in self.unhealthy
        item['health'] = {'status': ('UNHEALTHY' if bad else 'HEALTHY') if running else 'PENDING', 'message': 'probe ::error::failed' if bad else 'ok',
                          'checkedAt': self.now()}

    def answer(self, method, path, query, body, headers):
        self.calls.append((method, path, query, body, headers.get('Authorization')))
        if self.faults and self.faults[0][0] in f'{method} {path}':
            return self.faults.pop(0)[1:]
        expected = 'Basic ' + base64.b64encode(f'deployer:{TOKEN}'.encode()).decode()
        if headers.get('Authorization') != expected and headers.get('X-Control-Plane-Key') != TOKEN:
            return 401, {'detail': 'Unknown'}, {}
        if method != 'GET' and path != '/api/releases/plan':
            self.changes.append((method, path, body))
        return (*self.route(method, path, query, body), {})

    def route(self, method, path, query, body):
        if path == '/api/deployments':
            return 200, [item for item in self.items.values() if query.get('teamId') in (None, item['teamId'])]
        if path == '/api/releases/plan':
            return 200, {'mode': 'canary', 'problems': [], 'targets': [{}, {}], 'requiredApprovals': 1, 'freeze': None}
        if path == '/api/releases' and method == 'GET':
            return 200, [row for row in self.releases if query.get('packageId') in (None, row['packageId'])]
        if path == '/api/releases':
            row = {'id': f'rel-{len(self.releases) + 1}', 'status': 'IN_PROGRESS', 'mode': 'canary', 'message': 'wave 1', 'ci': {'done': False}, **body}
            self.releases.append(row)
            return 202, row
        if match := re.fullmatch(r'/api/releases/([^/]+)(/cancel)?', path):
            row = next(row for row in self.releases if row['id'] == match[1])
            if match[2]:
                row.update(status='CANCELLED')
            elif row['status'] == 'IN_PROGRESS':
                bad = row.get('fails')
                row.update(status='ROLLED_BACK' if bad else 'SUCCEEDED', message='done', ci={'done': True, 'success': not bad})
            return 200, row
        if path == '/api/runtime-ops/commands':
            return 200, self.commands
        if path == '/api/runtime-ops/failed-jobs':
            return 200, {'total': len(self.failed), 'items': self.failed}
        if path == '/api/runtime-ops/failed-jobs/replay':
            queued = []
            for job in body['jobIds']:
                self.commands.append({'id': f'cmd-{job}', 'status': self.job_status, 'result': {'message': 'boom'}})
                queued.append({'jobId': job, 'commandId': f'cmd-{job}'})
            return 200, {'queued': queued, 'skipped': []}
        if match := re.fullmatch(r'/api/runtime-ops/(intake|schedules)/([^/]+)(?:/([^/]+))?(?:/([^/]+))?', path):
            kind, name, task, action = match.groups()
            rows = self.intake.setdefault(name, [{'taskId': 'orders-main', 'name': 'Orders main', 'state': 'STARTED', 'paused': False,
                                                  'settings': {'paused': False, 'maxConcurrent': 7, 'breaker': {'failures': 3}}}])
            if method == 'GET':
                return 200, {'starters' if kind == 'intake' else 'timers': rows}
            if action == 'run-now':
                self.commands.append({'id': 'cmd-1', 'status': self.job_status, 'result': {'message': 'boom'}})
                return 202, {'command': {'id': 'cmd-1', 'status': 'PENDING'}}
            if method == 'PUT':
                rows[0]['settings'] = {key: value for key, value in body.items() if key != 'reason'}
            elif action:
                rows[0]['paused'] = action == 'pause'
            return 200, {}
        if match := re.fullmatch(r'/api/packages/([^/]+)/([^/]+)', path):
            name = f'{match[1]}:{match[2]}'
            if name not in self.packages:
                return 404, {'detail': 'Package not found'}
            return 200, {'packageId': name, 'environments': ['dev', 'prod'], **self.packages[name]}
        if match := re.fullmatch(r'/api/change-control/releases/([^/]+)', path):
            return 200, {'versions': self.versions, 'revisions': [
                {'revision': number, 'action': 'deploy', 'actor': 'x', 'time': 't', 'state': {'packageId': f'orders:1.{number}.0', 'instances': 1}}
                for number in (3, 2, 1)]}
        match = re.fullmatch(r'/api/deployments/([^/]+)(?:/(.+))?', path)
        item = self.items.get(match[1]) if match else None
        if item is None:
            return 404, {'detail': 'Not found'}
        action = match[2]
        if method == 'GET' and action == 'logs':
            return 200, [{'instanceId': item['instances'][0]['id'], 'lines': ['ready', '::add-mask::x', '##[error] \x1b[31mred']}]
        if method == 'GET':
            return 200, item
        if method == 'DELETE':
            del self.items[item['id']]
            return 200, {}
        if action in ALLOWED:
            if item['state'] not in ALLOWED[action]:
                return 409, {'detail': f"Cannot {action} while {item['state']}"}
            item['state'] = {'start': 'RUNNING', 'restart': 'RUNNING', 'stop': 'STOPPED', 'kill': 'STOPPED', 'undeploy': 'UNDEPLOYED'}[action]
        elif action == 'configuration':
            item['desiredInstances'] = body.get('instances', item['desiredInstances'])
        elif action == 'revert':
            item['packageId'] = f"orders:1.{body['revision']}.0"
        elif action == 'move':
            item.update(dataPlaneId=body['dataPlaneId'], namespace=body['namespace'])
        self.settle(item)
        return 200, item


class OperationsCase(unittest.TestCase):
    def setUp(self):
        self.plane = FakeControlPlane()
        self.addCleanup(self.plane.close)
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) if hasattr(self, 'enterContext') else Path(tempfile.mkdtemp())
        for target in ('dev', 'prod'):
            (self.folder / f'{target}.yaml').write_text('name: x\n', encoding='utf-8')
        self.start = mock.patch.object(ops, 'POLL_SECONDS', .02)
        self.start.start()
        self.addCleanup(self.start.stop)

    def run_ops(self, *args, env=None, team='orders', timeout='5'):
        """(exit code, everything printed, JSON result)"""
        clean = {key: value for key, value in os.environ.items() if not key.startswith(('MINA_', 'GITHUB_'))}
        values = {'MINA_CONTROL_PLANE_URL': self.plane.base, 'MINA_DEPLOY_USERNAME': 'deployer', 'MINA_DEPLOY_PASSWORD': TOKEN, **(env or {})}
        result, text = self.folder / 'result.json', io.StringIO()
        result.unlink(missing_ok=True)
        extra = ['--team', team] if team else []
        with mock.patch.dict(os.environ, {**clean, **{key: value for key, value in values.items() if value is not None}}, clear=True), \
                mock.patch.object(ops.time, 'sleep', lambda seconds, sleep=ops.time.sleep: sleep(min(seconds, .02))), \
                contextlib.redirect_stdout(text), contextlib.redirect_stderr(text):
            try:
                code = ops.main([args[0], '--environment', 'dev', '--profile', 'dev', '--timeout', timeout, '--environments-dir', str(self.folder),
                                 '--json', str(result), *extra, *args[1:]])
            except SystemExit as stop:
                code = stop.code
        self.assertNotIn(TOKEN, text.getvalue())
        return code, text.getvalue(), json.loads(result.read_text()) if result.exists() else None

    def paths(self):
        return [(method, path) for method, path, _ in self.plane.changes]


class Lifecycle(OperationsCase):
    def test_start_stop_and_restart(self):
        self.plane.add('d1')
        for operation, state, result in (('stop', 'STOPPED', 'stopped'), ('stop', 'STOPPED', 'already stopped'), ('start', 'RUNNING', 'running and healthy'),
                                         ('start', 'RUNNING', 'already running'), ('restart', 'RUNNING', 'running and healthy')):
            code, text, value = self.run_ops(operation, '--apps', 'orders')
            self.assertEqual((code, self.plane.items['d1']['state']), (0, state), text)
            self.assertIn(result, value['deployments'][0]['result'])
        self.assertEqual(self.paths(), [('POST', f'/api/deployments/d1/{name}') for name in ('stop', 'start', 'restart')])

    def test_names_match_the_artifact_or_the_application_and_commas_work(self):
        self.plane.add('d1')
        self.plane.add('d2', app='billing', application='Billing Service')
        code, text, value = self.run_ops('restart', '--apps', 'ORDERS,billing')
        self.assertEqual((code, len(value['deployments'])), (0, 2), text)

    def test_an_unknown_app_changes_nothing(self):
        self.plane.add('d1')
        code, text, _ = self.run_ops('stop', '--apps', 'orders ordres')
        self.assertEqual((code, self.plane.changes), (2, []))
        self.assertIn('not deployed in dev: ordres', text)
        self.assertIn('orders', text)

    def test_an_app_of_another_environment_is_not_touched(self):
        self.plane.add('d1', environment='prod')
        code, _, _ = self.run_ops('stop', '--apps', 'orders')
        self.assertEqual((code, self.plane.changes), (2, []))

    def test_an_unhealthy_application_fails_and_the_rest_is_left_alone(self):
        self.plane.add('d1')
        self.plane.add('d2', app='zebra')
        self.plane.unhealthy.add('d1')
        code, text, value = self.run_ops('restart', '--apps', 'all', timeout='5')
        self.assertEqual(code, 4, text)
        self.assertEqual([row['result'] == 'not attempted' for row in value['deployments']], [False, True])
        self.assertNotIn(('POST', '/api/deployments/d2/restart'), self.paths())

    def test_stop_goes_on_after_a_failure(self):
        self.plane.add('d1')
        self.plane.add('d2', app='zebra')
        self.plane.faults.append(('POST /api/deployments/d1/stop', 423, {'detail': 'Year end freeze'}, {}))
        code, text, _ = self.run_ops('stop', '--apps', 'all')
        self.assertEqual((code, self.plane.items['d2']['state']), (3, 'STOPPED'))
        self.assertIn('change freeze active: Year end freeze', text)

    def test_old_health_reports_do_not_count(self):
        """After a restart an agent's report of the old instances is still there for a moment."""
        item = self.plane.add('d1')
        settle = self.plane.settle

        def stale(value):
            old = value['health']
            settle(value)
            value['health'] = old
        self.plane.settle = stale
        code, text, _ = self.run_ops('restart', '--apps', 'orders')
        self.assertEqual(code, 4, text)
        self.assertEqual(item['health']['status'], 'HEALTHY')

    def test_start_with_several_stopped_versions_needs_a_choice(self):
        self.plane.add('old', state='STOPPED')
        self.plane.add('new', version='2.0.0', state='STOPPED')
        code, text, _ = self.run_ops('start', '--apps', 'orders')
        self.assertEqual((code, self.plane.changes), (2, []))
        self.assertIn('deployment=<ID>', text)
        code, text, _ = self.run_ops('start', '--apps', 'orders', '--options', 'deployment=new')
        self.assertEqual((code, self.plane.items['old']['state'], self.plane.items['new']['state']), (0, 'STOPPED', 'RUNNING'), text)
        self.plane.add('newest', version='3.0.0', state='STOPPED')
        code, text, _ = self.run_ops('start', '--apps', 'orders')  # one version runs: the older ones stay stopped
        self.assertEqual((code, self.plane.items['newest']['state']), (0, 'STOPPED'), text)

    def test_undeploy_stops_first_and_needs_the_environment_name(self):
        self.plane.add('d1')
        for confirm in ([], ['--confirm', 'prod']):
            code, text, _ = self.run_ops('undeploy', '--apps', 'orders', *confirm)
            self.assertEqual((code, self.plane.calls), (2, []), text)
        code, text, _ = self.run_ops('undeploy', '--apps', 'orders', '--confirm', 'dev')
        self.assertEqual(code, 0, text)
        self.assertEqual(self.paths(), [('POST', '/api/deployments/d1/stop'), ('POST', '/api/deployments/d1/undeploy')])
        code, text, _ = self.run_ops('undeploy', '--apps', 'orders', '--confirm', 'dev')
        self.assertEqual(code, 0, text)
        code, text, _ = self.run_ops('delete', '--apps', 'orders', '--confirm', 'dev')
        self.assertEqual((code, self.plane.items), (0, {}), text)

    def test_undeploy_without_waiting_leaves_the_application_running(self):
        self.plane.add('d1')
        code, _, _ = self.run_ops('undeploy', '--apps', 'orders', '--confirm', 'dev', '--no-wait')
        self.assertEqual((code, self.plane.changes), (2, []))

    def test_delete_refuses_a_deployed_application(self):
        self.plane.add('d1')
        code, _, _ = self.run_ops('delete', '--apps', 'orders', '--confirm', 'dev')
        self.assertEqual((code, self.plane.changes), (3, []))

    def test_kill_and_move(self):
        self.plane.add('d1')
        code, text, _ = self.run_ops('move', '--apps', 'orders', '--options', 'data_plane=linux-2', '--confirm', 'dev')
        self.assertEqual((code, self.plane.changes), (3, []), text)
        self.assertEqual(self.run_ops('kill', '--apps', 'orders', '--confirm', 'dev')[0], 0)
        code, text, _ = self.run_ops('move', '--apps', 'orders', '--options', 'data_plane=linux-2 namespace=blue', '--confirm', 'dev')
        self.assertEqual((code, self.plane.items['d1']['dataPlaneId'], self.plane.items['d1']['namespace']), (0, 'linux-2', 'blue'), text)

    def test_several_teams_need_a_choice_for_a_change_only(self):
        self.plane.add('d1')
        self.plane.add('d2', team='billing')
        self.assertEqual(self.run_ops('status', '--apps', 'orders', team='')[0], 0)
        code, text, _ = self.run_ops('stop', '--apps', 'orders', team='')
        self.assertEqual((code, self.plane.changes), (2, []))
        self.assertIn('billing, orders', text)

    def test_applications_with_a_label(self):
        self.plane.add('d1', labels=['Nightly'])
        self.plane.add('d2', app='billing')
        code, text, value = self.run_ops('stop', '--apps', 'all', '--options', 'label=nightly')
        self.assertEqual((code, self.plane.items['d1']['state'], self.plane.items['d2']['state']), (0, 'STOPPED', 'RUNNING'), text)
        self.assertEqual(self.run_ops('stop', '--apps', 'all', '--options', 'label=unknown')[0], 2)

    def test_restart_one_instance(self):
        self.plane.add('d1', instances=2)
        code, text, _ = self.run_ops('restart', '--apps', 'orders', '--options', 'instance=d1-1')
        self.assertEqual((code, self.paths()), (0, [('POST', '/api/deployments/d1/instances/d1-1/restart')]), text)


class Configuration(OperationsCase):
    def test_scale_and_configure(self):
        self.plane.add('d1')
        code, text, _ = self.run_ops('scale', '--apps', 'orders', '--options', 'instances=3')
        self.assertEqual((code, self.plane.items['d1']['desiredInstances']), (0, 3), text)
        self.assertEqual(self.plane.changes[-1][2], {'instances': 3, 'redeploy': True})
        self.run_ops('scale', '--apps', 'orders', '--options', 'instances=3')
        self.assertEqual(len(self.plane.changes), 1)
        code, text, _ = self.run_ops('configure', '--apps', 'orders', '--options', 'health_check=off restart-on-failure=true')
        self.assertEqual((code, self.plane.changes[-1][2]), (0, {'redeploy': True, 'healthCheckEnabled': False, 'restartOnFailure': True}), text)

    def test_scaling_a_stopped_application_does_not_start_it(self):
        self.plane.add('d1', state='STOPPED')
        code, text, _ = self.run_ops('scale', '--apps', 'orders', '--options', 'instances=2')
        self.assertEqual((code, self.plane.changes[-1][2]['redeploy']), (0, False), text)

    def test_wrong_options_are_refused_before_any_call(self):
        for operation, options, message in (
                ('scale', '', 'needs instances='), ('scale', 'instances=0', 'whole number'), ('scale', 'instances=2 instances=3', 'given twice'),
                ('scale', 'instances=٣', 'whole number'), ('scale', 'instance=2', "no option 'instance'"), ('scale', 'nonsense', 'unknown option'),
                ('stop', 'lines=3', 'takes: no options'), ('run-now', "task=a input='{'", 'JSON'), ('run-now', "task='a", 'cannot be read'),
                ('deploy', 'version=1.0 strategy=fast', 'canary, staged'), ('configure', '', 'at least one')):
            self.plane.calls.clear()
            code, text, _ = self.run_ops(operation, '--apps', 'orders', '--options', options)
            self.assertEqual(code, 2, (operation, options, text))
            if operation != 'configure':
                self.assertEqual(self.plane.calls, [], options)
                self.assertIn(message, text)

    def test_rollback_goes_to_the_version_before(self):
        self.plane.add('d1', version='1.3.0')
        self.plane.versions = [{'packageId': 'orders:1.3.0', 'revision': 3}, {'packageId': 'orders:1.2.0', 'revision': 2}]
        code, text, _ = self.run_ops('rollback', '--apps', 'orders')
        self.assertEqual((code, self.plane.changes[-1][2]), (0, {'revision': 2}), text)
        self.assertEqual(self.run_ops('rollback', '--apps', 'orders', '--options', 'revision=1')[0], 0)
        self.assertEqual(self.plane.changes[-1][2], {'revision': 1})
        self.assertEqual(self.run_ops('rollback', '--apps', 'orders', '--options', 'revision=99')[0], 2)

    def test_rollback_without_an_earlier_version(self):
        self.plane.add('d1')
        self.plane.versions = [{'packageId': 'orders:1.0.0', 'revision': 3}]
        code, text, _ = self.run_ops('rollback', '--apps', 'orders')
        self.assertEqual((code, self.plane.changes), (1, []))
        self.assertIn('no earlier version', text)

    def test_update_secrets_sends_only_what_is_needed_and_prints_no_value(self):
        self.plane.add('d1')
        values = json.dumps({'common': {'OTHER': 'unused-value'}, 'apps': {'orders': {'DB_PASSWORD': 'very-private'}}})
        code, text, _ = self.run_ops('update-secrets', '--apps', 'orders', env={'MINA_SECRETS_JSON': values})
        self.assertEqual(code, 0, text)
        self.assertEqual(self.plane.changes[0][2], {'values': {'DB_PASSWORD': 'very-private'}})
        self.assertNotIn('very-private', text)
        self.assertNotIn('unused-value', text)
        for broken in ('{"DB_PASSWORD": very-private', '[]', '', '{"OTHER": "x"}'):
            code, text, _ = self.run_ops('update-secrets', '--apps', 'orders', env={'MINA_SECRETS_JSON': broken})
            self.assertEqual(code, 2, text)
            self.assertNotIn('very-private', text)


class Work(OperationsCase):
    def test_pausing_keeps_the_other_limits_of_a_task(self):
        self.plane.add('d1')
        code, text, _ = self.run_ops('pause', '--apps', 'orders', '--options', "task='orders main'")
        self.assertEqual(code, 0, text)
        body = self.plane.changes[-1][2]
        self.assertEqual({key: body[key] for key in ('paused', 'maxConcurrent', 'breaker')}, {'paused': True, 'maxConcurrent': 7, 'breaker': {'failures': 3}})
        self.assertGreaterEqual(len(body['reason']), 3)
        self.run_ops('throttle', '--apps', 'orders', '--options', 'task=orders-main rate_per_minute=60')
        body = self.plane.changes[-1][2]
        self.assertEqual((body['paused'], body['maxConcurrent'], body['ratePerMinute']), (True, 7, 60))

    def test_pause_every_task_and_schedules(self):
        self.plane.add('d1')
        self.assertEqual(self.run_ops('pause', '--apps', 'orders')[0], 0)
        self.assertEqual(self.paths()[-1], ('POST', '/api/runtime-ops/intake/d1/pause-all'))
        for expected in ('paused orders-main', 'nothing to pause'):
            self.assertIn(expected, self.run_ops('pause-schedule', '--apps', 'orders')[2]['deployments'][0]['result'])

    def test_an_unknown_task_is_named(self):
        self.plane.add('d1')
        code, text, _ = self.run_ops('run-now', '--apps', 'orders', '--options', 'task=nope')
        self.assertEqual((code, self.plane.changes), (2, []))
        self.assertIn('it has: orders-main', text)

    def test_run_now_waits_for_the_result(self):
        self.plane.add('d1')
        code, text, _ = self.run_ops('run-now', '--apps', 'orders', '--options', "task=orders-main input='{\"id\": 1}'")
        self.assertEqual((code, self.plane.changes[-1][2]['input']), (0, {'id': 1}), text)
        self.plane.commands.clear()
        self.plane.job_status = 'FAILED'
        code, text, _ = self.run_ops('run-now', '--apps', 'orders', '--options', 'task=orders-main')
        self.assertEqual(code, 1)
        self.assertIn('ended FAILED: boom', text)

    def test_replay_failed_in_groups_of_a_hundred(self):
        self.plane.add('d1')
        self.assertIn('no failed job', self.run_ops('replay-failed', '--apps', 'orders')[1])
        self.plane.failed = [{'id': f'job-{index}', 'status': 'OPEN'} for index in range(250)]
        code, text, _ = self.run_ops('replay-failed', '--apps', 'orders')
        self.assertEqual((code, [len(body['jobIds']) for _, _, body in self.plane.changes]), (0, [100, 100, 50]), text)


class Releases(OperationsCase):
    def test_deploy_a_stored_version(self):
        self.plane.add('d1')
        code, text, _ = self.run_ops('deploy', '--apps', 'orders', '--options', 'version=2.0.0 strategy=staged batch_size=2 bake_seconds=5 auto_rollback=no')
        self.assertEqual(code, 0, text)
        body = self.plane.changes[-1][2]
        self.assertEqual({key: body[key] for key in ('packageId', 'environment', 'teamId', 'strategy', 'batchSize', 'bakeSeconds', 'autoRollback')},
                         {'packageId': 'orders:2.0.0', 'environment': 'dev', 'teamId': 'orders', 'strategy': 'staged', 'batchSize': 2,
                          'bakeSeconds': 5, 'autoRollback': False})

    def test_a_second_run_follows_the_open_release(self):
        self.plane.add('d1')
        self.plane.releases.append({'id': 'rel-9', 'status': 'IN_PROGRESS', 'mode': 'canary', 'packageId': 'orders:2.0.0', 'teamId': 'orders', 'ci': {'done': False}})
        code, text, _ = self.run_ops('deploy', '--apps', 'orders', '--options', 'version=2.0.0')
        self.assertEqual((code, self.plane.changes), (0, []), text)
        self.assertIn('release rel-9 SUCCEEDED', text)

    def test_a_release_that_went_back_fails(self):
        self.plane.add('d1')
        self.plane.releases.append({'id': 'rel-9', 'status': 'IN_PROGRESS', 'mode': 'canary', 'packageId': 'orders:2.0.0', 'teamId': 'orders', 'fails': True})
        code, text, _ = self.run_ops('deploy', '--apps', 'orders', '--options', 'version=2.0.0')
        self.assertEqual(code, 1)
        self.assertIn('ROLLED_BACK', text)

    def test_cancel(self):
        self.plane.add('d1')
        self.assertEqual(self.run_ops('cancel-release', '--apps', 'orders')[0], 1)
        self.plane.releases.append({'id': 'rel-1', 'status': 'PENDING_APPROVAL', 'mode': 'canary', 'packageId': 'orders:2.0.0', 'teamId': 'orders'})
        code, text, _ = self.run_ops('cancel-release', '--apps', 'orders')
        self.assertEqual((code, self.plane.releases[0]['status']), (0, 'CANCELLED'), text)


class ReadOnly(OperationsCase):
    def test_a_dry_run_changes_nothing(self):
        for name, state, app in (('d1', 'RUNNING', 'orders'), ('d2', 'STOPPED', 'idle'), ('d3', 'UNDEPLOYED', 'gone')):
            self.plane.add(name, app=app, state=state)
        self.plane.versions = [{'packageId': 'orders:0.9.0', 'revision': 1}]
        self.plane.failed = [{'id': 'job-1', 'status': 'OPEN'}]
        self.plane.releases.append({'id': 'rel-1', 'status': 'IN_PROGRESS', 'mode': 'canary', 'packageId': 'orders:2.0.0', 'teamId': 'orders'})
        options = {'scale': 'instances=5', 'configure': 'health_check=off', 'deploy': 'version=2.0.0', 'throttle': 'task=orders-main max_concurrent=2',
                   'run-now': 'task=orders-main', 'start-task': 'task=orders-main', 'stop-task': 'task=orders-main'}
        apps = {'start': 'idle', 'move': 'idle', 'delete': 'gone'}
        self.plane.add('p1', version='2.0.0', environment='prod')
        self.plane.packages['orders:2.0.0'] = {'sha256': 'a' * 64}
        options['promote'] = 'from=prod'
        options['move'] = 'data_plane=linux-2'
        for name, operation in ops.OPERATIONS.items():
            if operation.changes:
                code, text, value = self.run_ops(name, '--dry-run', '--apps', apps.get(name, 'orders'), '--options', options.get(name, ''),
                                                 env={'MINA_SECRETS_JSON': '{"DB_PASSWORD": "x"}'})
                self.assertEqual(code, 0, (name, text))
                self.assertTrue(value['dryRun'] and value['deployments'], name)
                self.assertRegex(value['deployments'][0]['result'], r'^(would |nothing to|orders-main is already)', name)
        self.assertEqual(self.plane.changes, [])

    def test_health_is_a_gate(self):
        self.plane.add('d1')
        self.plane.add('old', version='0.9.0', state='STOPPED')
        self.assertEqual(self.run_ops('health', '--apps', 'orders')[0], 0)
        self.plane.unhealthy.add('d1')
        self.plane.settle(self.plane.items['d1'])
        self.assertEqual(self.run_ops('health', '--apps', 'orders', '--no-wait')[0], 1)
        self.plane.items['d1']['state'] = 'STOPPED'
        self.assertEqual(self.run_ops('health', '--apps', 'orders', '--no-wait')[0], 1)

    def test_application_text_cannot_give_the_runner_commands(self):
        self.plane.add('d1')
        self.plane.unhealthy.add('d1')
        self.plane.settle(self.plane.items['d1'])
        for operation in ('logs', 'status', 'history'):
            code, text, _ = self.run_ops(operation, '--apps', 'orders')
            self.assertEqual(code, 0, text)
            self.assertNotIn('\x1b', text)
            for line in text.splitlines():
                self.assertFalse(line.lstrip().startswith('::') or '##[' in line, line)
        self.assertFalse(ops.plain('a\n::error::x').splitlines()[1:])

    def test_the_summary_is_a_table(self):
        self.plane.add('d1', application='a|b')
        summary = self.folder / 'summary.md'
        self.run_ops('status', '--apps', 'all', '--summary', str(summary))
        lines = summary.read_text(encoding='utf-8').splitlines()
        self.assertEqual({line.count('|') for line in lines if line.startswith('|')}, {7})


class SignIn(OperationsCase):
    def test_the_key_and_wrong_credentials(self):
        self.plane.add('d1')
        self.assertEqual(self.run_ops('status', '--apps', 'orders', env={'MINA_DEPLOY_USERNAME': None, 'MINA_DEPLOY_PASSWORD': None,
                                                                          'MINA_CONTROL_PLANE_KEY': TOKEN})[0], 0)
        self.assertEqual(self.run_ops('status', '--apps', 'orders', env={'MINA_DEPLOY_USERNAME': 'other'})[0], 3)
        self.plane.calls.clear()
        for change, message in (({'MINA_DEPLOY_PASSWORD': 'my-own-password'}, 'service account'), ({'MINA_DEPLOY_USERNAME': None}, 'MINA_DEPLOY_USERNAME'),
                                ({'MINA_CONTROL_PLANE_URL': 'http://control.example'}, 'https://'), ({'MINA_CONTROL_PLANE_URL': None}, 'MINA_CONTROL_PLANE_URL'),
                                ({'MINA_CONTROL_PLANE_URL': 'https://user:pw@control.example'}, 'must not contain')):
            code, text, _ = self.run_ops('status', '--apps', 'orders', env=change)
            self.assertEqual(code, 2, text)
            self.assertIn(message, text)
            self.assertNotIn('my-own-password', text)
        self.assertEqual(self.plane.calls, [])

    def test_the_password_is_not_sent_to_a_redirect_target(self):
        other = FakeControlPlane()
        self.addCleanup(other.close)
        self.plane.faults.append(('GET /api/deployments', 302, {}, {'Location': other.base + '/api/deployments'}))
        code, text, _ = self.run_ops('status', '--apps', 'orders')
        self.assertEqual((code, other.calls), (1, []))
        self.assertIn('redirects', text)

    def test_reads_are_repeated_and_changes_are_not(self):
        self.plane.add('d1')
        self.plane.faults += [('GET /api/deployments', 503, {}, {}), ('GET /api/deployments', 502, {}, {})]
        self.assertEqual(self.run_ops('status', '--apps', 'orders')[0], 0)
        self.plane.faults.append(('POST /api/deployments/d1/restart', 503, {'detail': 'busy'}, {}))
        code, _, _ = self.run_ops('restart', '--apps', 'orders')
        self.assertEqual((code, sum(1 for call in self.plane.calls if call[0] == 'POST')), (1, 1))

    def test_too_many_requests_are_tried_again(self):
        self.plane.add('d1')
        self.plane.faults.append(('POST /api/deployments/d1/stop', 429, {}, {'Retry-After': '1'}))
        self.assertEqual(self.run_ops('stop', '--apps', 'orders')[0], 0)

    def test_a_page_that_is_not_the_control_plane(self):
        self.plane.faults.append(('GET', 200, b'<html>login</html>', {}))
        code, text, _ = self.run_ops('status', '--apps', 'orders')
        self.assertEqual(code, 1)
        self.assertIn('not JSON', text)

    def test_a_stopped_control_plane(self):
        self.plane.close()
        code, text, _ = self.run_ops('status', '--apps', 'orders')
        self.assertEqual(code, 1)
        self.assertIn('cannot reach the Control Plane', text)


@unittest.skipUnless(yaml, 'PyYAML is required')
class EnvironmentFile(OperationsCase):
    def write(self, text):
        (self.folder / 'dev.yaml').write_text(text, encoding='utf-8')

    def test_profile_and_team_come_from_the_file(self):
        self.write('profile: development\ndeploy: {target: control-plane, control_plane: {delivery_team: shared}}\napps: {orders: {delivery_team: orders}}\n')
        with mock.patch.dict(os.environ):
            os.environ.pop('MINA_TEAM_ID', None)
            for apps, team in (('orders', 'orders'), ('billing', 'shared')):
                args, _ = ops.prepared(['status', '--environment', 'dev', '--apps', apps, '--environments-dir', str(self.folder)])
                self.assertEqual((args.profile, args.team), ('development', team))
            with self.assertRaisesRegex(ops.UsageProblem, 'several delivery teams'):
                ops.prepared(['status', '--environment', 'dev', '--apps', 'orders billing', '--environments-dir', str(self.folder)])
            os.environ['MINA_TEAM_ID'] = 'from-variable'
            args, _ = ops.prepared(['status', '--environment', 'dev', '--apps', 'billing', '--environments-dir', str(self.folder)])
            self.assertEqual(args.team, 'from-variable')

    def test_settings_for_the_other_targets(self):
        self.write('deploy: {target: kubernetes, kubernetes: {namespace: mina-dev, replicas: 2}}\napps: {orders: {replicas: 3, health_url: "http://x/h"}}\n')
        args, _ = ops.prepared(['settings', '--environment', 'dev', '--apps', 'orders,9_lives', '--environments-dir', str(self.folder)])
        self.assertEqual(ops.settings_lines(args), ['target=kubernetes', 'app\torders\torders\tmina-dev\t3\thttp://x/h',
                                                    'app\t9_lives\tapp-9-lives\tmina-dev\t2\t-'])

    def test_the_kubernetes_name_is_the_exporters(self):
        import sys
        sys.path.insert(0, str(ROOT / 'backend'))
        from app import cicd_export
        for name in ('orders', '9lives', 'A_B.c', 'x' * 60, '---', 'Common Logging'):
            self.assertEqual(ops.cluster_name(name), cicd_export._kubernetes_name(name))


@unittest.skipUnless(yaml, 'PyYAML is required')
class Workflows(unittest.TestCase):
    def load(self, name, folder='.github/workflows'):
        return yaml.safe_load((ROOT / folder / name).read_text(encoding='utf-8'))

    def test_the_templates_are_the_live_workflows(self):
        live, copy = ROOT / '.github' / 'workflows', ROOT / 'CICD' / 'github-workflows'
        names = sorted(path.name for path in live.glob('mina-apps-*.yml'))
        self.assertIn('mina-apps-operate.yml', names)
        self.assertEqual(names, sorted(path.name for path in copy.glob('*.yml')))
        for name in names:
            self.assertEqual((live / name).read_bytes(), (copy / name).read_bytes(), name)
            self.assertNotIn(b'\r', (live / name).read_bytes(), name)

    def test_the_operate_workflow_offers_every_operation(self):
        document = self.load('mina-apps-operate.yml')
        inputs = document[True]['workflow_dispatch']['inputs']
        self.assertEqual(set(inputs['operation']['options']), set(ops.OPERATIONS))
        self.assertEqual(set(inputs), set(document[True]['workflow_call']['inputs']))
        for name in ('mina-apps-operate.yml', 'mina-apps-deploy.yml'):
            self.assertLessEqual(len(self.load(name)[True]['workflow_dispatch']['inputs']), 10, 'GitHub allows ten inputs')
        job = document['jobs']['operate']
        self.assertEqual(job['environment'], {'name': '${{ inputs.environment }}'})
        self.assertEqual(document['permissions'], {'contents': 'read'})
        free = set(json.loads(re.search(r"fromJSON\('(\[.*?\])'\)", job['concurrency']['group'])[1]))
        self.assertLessEqual({name for name, value in ops.OPERATIONS.items() if not value.changes}, free)
        self.assertFalse(free & {'deploy', 'start', 'restart', 'rollback', 'undeploy', 'delete', 'scale'})

    def test_inputs_never_become_shell_text(self):
        for path in (ROOT / '.github' / 'workflows').glob('mina-apps-*.yml'):
            for job in yaml.safe_load(path.read_text(encoding='utf-8'))['jobs'].values():
                for step in job.get('steps') or []:
                    self.assertNotIn('${{ inputs.', step.get('run') or '', (path.name, step.get('name')))

    def test_the_deploy_inputs_reach_every_environment(self):
        jobs = self.load('mina-apps-deploy.yml')['jobs']
        accepted = set(self.load('mina-apps-deploy-environment.yml')[True]['workflow_call']['inputs'])
        for name in ('dev', 'qa', 'pre', 'prod'):
            given = set(jobs[f'deploy-{name}']['with'])
            self.assertLessEqual({'strategy', 'bake_seconds', 'wait_minutes', 'comment'}, given)
            self.assertLessEqual(given, accepted)


if __name__ == '__main__':
    unittest.main()
