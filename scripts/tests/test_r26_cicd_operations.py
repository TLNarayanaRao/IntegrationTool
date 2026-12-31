"""mina_ops.py: preview, compare and promote, wrong addresses, interruptions and symbols. Runs on every platform."""
from __future__ import annotations

import json
import os
import sys
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_r24_cicd_operations as base  # noqa: E402  (as a module: its tests are not collected again)

ops = base.ops
SHA = {'1.0.0': 'a' * 64, '2.0.0': 'b' * 64}


class Case(base.OperationsCase):
    def setUp(self):
        super().setUp()
        (self.folder / 'qa.yaml').write_text('name: qa\n', encoding='utf-8')

    def package(self, version, tasks=('main',), secrets=('DB_PASSWORD',), app='orders', step='log'):
        self.plane.packages[f'{app}:{version}'] = {
            'sha256': SHA.get(version, 'c' * 64), 'environments': ['dev', 'qa'], 'tasks': [{'id': name, 'activities': [{'id': 'a', 'type': step, 'name': 'A'}]} for name in tasks],
            'secretKeysByEnvironment': {'dev': list(secrets), 'qa': list(secrets)}}


class Preview(Case):
    def test_names_what_changes(self):
        self.plane.add('d1')
        self.package('1.0.0', tasks=('main', 'old'), secrets=('DB_PASSWORD', 'OLD_KEY'))
        self.package('2.0.0', tasks=('main', 'extra'), step='http')
        code, text, value = self.run_ops('preview', '--apps', 'orders', '--options', 'version=2.0.0')
        self.assertEqual((code, self.plane.changes), (0, []), text)
        for part in ('1.0.0 -> 2.0.0', 'new tasks: extra', 'removed tasks: old', 'tasks with other activities: main', 'secrets no longer used: OLD_KEY'):
            self.assertIn(part, value['deployments'][0]['result'])
        self.package('2.0.0', tasks=('main', 'old'), secrets=('DB_PASSWORD', 'OLD_KEY'))
        self.assertIn('settings or properties may differ', self.run_ops('preview', '--apps', 'orders', '--options', 'version=2.0.0')[1])

    def test_a_new_secret_is_a_warning_before_the_release(self):
        self.plane.add('d1')
        self.package('1.0.0')
        self.package('2.0.0', secrets=('DB_PASSWORD', 'API_KEY'))
        code, text, value = self.run_ops('preview', '--apps', 'orders', '--options', 'version=2.0.0')
        self.assertEqual((code, value['deployments'][0]['missingSecrets']), (1, ['API_KEY']), text)
        self.assertIn('new secrets that this deployment does not have: API_KEY', text)

    def test_first_same_and_stopped(self):
        self.package('1.0.0')
        self.package('2.0.0')
        code, text, value = self.run_ops('preview', '--apps', 'orders', '--options', 'version=2.0.0')
        self.assertEqual((code, value['deployments'][0]['mode']), (0, 'create'), text)
        self.assertIn('needs the secrets DB_PASSWORD', text)
        self.plane.add('d1', state='STOPPED')
        code, text, value = self.run_ops('preview', '--apps', 'orders', '--options', 'version=2.0.0')
        self.assertEqual((code, value['deployments'][0]['mode']), (1, 'blocked'), text)
        self.plane.items['d1']['state'] = 'RUNNING'
        code, text, value = self.run_ops('preview', '--apps', 'orders', '--options', 'version=1.0.0')
        self.assertEqual((code, value['deployments'][0]['mode']), (0, 'noop'), text)

    def test_a_build_folder(self):
        folder = self.folder / 'dist' / 'orders'
        folder.mkdir(parents=True)
        with zipfile.ZipFile(folder / 'o.pympkg', 'w') as bundle:
            bundle.writestr('manifest.json', json.dumps({'environments': ['dev'], 'taskInventory': [{'id': 'main'}, {'id': '\U0001F339'}]}))
        (folder / 'release.json').write_text(json.dumps({'version': '2.0.0', 'archive': 'o.pympkg', 'requiredSecrets': {'dev': ['DB_PASSWORD']}}))
        self.plane.add('d1')
        self.package('1.0.0')
        code, text, _ = self.run_ops('preview', '--apps', 'orders', '--dist', str(folder.parent))
        self.assertEqual(code, 0, text)
        self.assertIn('new tasks: \U0001F339', text)
        for args in ((), ('--options', 'version=1.0.0', '--dist', str(folder.parent))):
            self.assertEqual(self.run_ops('preview', '--apps', 'orders', *args)[0], 2)
        (folder / 'o.pympkg').write_bytes(b'not a zip')
        code, text, _ = self.run_ops('preview', '--apps', 'orders', '--dist', str(folder.parent))
        self.assertEqual(code, 2, text)
        self.assertIn('cannot be read from the build', text)


class Compare(Case):
    def test_the_same_different_and_missing(self):
        self.plane.add('d1')
        self.plane.add('q1', environment='qa')
        code, text, value = self.run_ops('compare', '--apps', 'all', '--options', 'with=qa')
        self.assertEqual((code, len(value['deployments'])), (0, 1), text)
        self.plane.add('q2', app='billing', environment='qa')
        self.plane.items['q1']['packageId'] = 'orders:0.9.0'
        code, text, value = self.run_ops('compare', '--apps', 'all', '--options', 'with=qa')
        self.assertEqual((code, self.plane.changes), (1, []), text)
        self.assertIn('different: dev has 1.0.0, qa has 0.9.0', text)
        self.assertIn('only in qa: 1.0.0', text)

    def test_a_stopped_application_is_a_difference(self):
        self.plane.add('d1')
        self.plane.add('q1', environment='qa', state='STOPPED')
        code, text, _ = self.run_ops('compare', '--apps', 'orders', '--options', 'with=qa')
        self.assertEqual(code, 1, text)
        self.assertIn('STOPPED', text)

    def test_wrong_names(self):
        self.plane.add('d1')
        for args, message in ((('--apps', 'ordres', '--options', 'with=qa'), 'ordres'), (('--apps', 'orders', '--options', 'with=dev'), 'name another one'),
                              (('--apps', 'orders'), 'with=')):
            code, text, _ = self.run_ops('compare', *args)
            self.assertEqual(code, 2, text)
            self.assertIn(message, text)


class Promote(Case):
    def setUp(self):
        super().setUp()
        self.plane.add('d1')
        self.plane.add('q1', version='2.0.0', environment='qa')
        self.package('2.0.0')

    def test_releases_the_version_of_the_other_environment(self):
        code, text, _ = self.run_ops('promote', '--apps', 'orders', '--options', f"from=qa sha256={SHA['2.0.0'].upper()}")
        self.assertEqual(code, 0, text)
        self.assertEqual([(path, body['packageId'], body['environment']) for _, path, body in self.plane.changes], [('/api/releases', 'orders:2.0.0', 'dev')])
        self.assertIn(SHA['2.0.0'], text)

    def test_refuses_another_checksum_and_an_unhealthy_or_absent_source(self):
        code, text, _ = self.run_ops('promote', '--apps', 'orders', '--options', f"from=qa sha256={'d' * 64}")
        self.assertEqual(code, 3, text)
        self.assertIn('not ' + 'd' * 64, text)
        self.plane.unhealthy.add('q1')
        self.plane.settle(self.plane.items['q1'])
        code, text, _ = self.run_ops('promote', '--apps', 'orders', '--options', 'from=qa')
        self.assertEqual(code, 3, text)
        self.assertIn('not healthy in qa', text)
        self.plane.items['q1']['state'] = 'STOPPED'
        code, text, _ = self.run_ops('promote', '--apps', 'orders', '--options', 'from=qa')
        self.assertEqual((code, self.plane.changes), (3, []), text)
        self.assertIn('nothing to promote', text)

    def test_another_teams_application_of_the_same_name_does_not_count(self):
        self.plane.items['q1']['teamId'] = 'billing'
        code, text, _ = self.run_ops('promote', '--apps', 'orders', '--options', 'from=qa')
        self.assertEqual((code, self.plane.changes), (3, []), text)

    def test_wrong_options(self):
        for options in ('', 'from=dev', 'from=uat', 'from=qa sha256=abc'):
            code, text, _ = self.run_ops('promote', '--apps', 'orders', '--options', options)
            self.assertEqual((code, self.plane.changes), (2, []), (options, text))
        self.assertIn('no environment uat', self.run_ops('promote', '--apps', 'orders', '--options', 'from=uat')[1])


class Connection(Case):
    def test_wrong_addresses_are_explained(self):
        for url in ('http://127.0.0.1:abc', 'http://127.0.0.1:99999', 'https://\U0001F339.example', 'http://127.0.0.1:1/x y', 'https://'):
            code, text, _ = self.run_ops('status', '--apps', 'orders', env={'MINA_CONTROL_PLANE_URL': url})
            self.assertEqual(code, 2, (url, text))
            self.assertIn('MINA_CONTROL_PLANE_URL', text)

    def test_pasted_line_ends_do_not_matter(self):
        self.plane.add('d1')
        code, text, _ = self.run_ops('status', '--apps', 'orders', env={'MINA_CONTROL_PLANE_URL': self.plane.base + '\n', 'MINA_DEPLOY_USERNAME': 'deployer ',
                                                                       'MINA_DEPLOY_PASSWORD': base.TOKEN + '\r\n'})
        self.assertEqual(code, 0, text)

    def test_a_restart_of_the_control_plane_does_not_end_the_waiting(self):
        self.plane.add('d1')
        self.package('2.0.0')
        answer, broken = self.plane.answer, []

        def flaky(method, path, *rest):
            if self.plane.changes and method == 'GET' and len(broken) < 14:
                broken.append(path)
                return 503, {'detail': 'starting'}, {}
            return answer(method, path, *rest)
        for operation, options in (('restart', ''), ('deploy', 'version=2.0.0')):
            broken.clear()
            self.plane.changes.clear()
            with mock.patch.object(self.plane, 'answer', flaky):
                code, text, _ = self.run_ops(operation, '--apps', 'orders', '--options', options, timeout='20')
            self.assertEqual((code, len(self.plane.changes)), (0, 1), text)
            self.assertIn('still', text)

    def test_a_dead_address_says_what_to_check(self):
        code, text, _ = self.run_ops('status', '--apps', 'orders', env={'MINA_CONTROL_PLANE_URL': 'http://127.0.0.1:9'})
        self.assertEqual(code, 1, text)
        self.assertIn('Check MINA_CONTROL_PLANE_URL, that the Control Plane runs', text)

    def test_an_answer_that_is_not_http_is_tried_again(self):
        self.plane.add('d1')
        real, used = ops.urllib.request.OpenerDirector.open, []

        def open_once(opener, request, *args, **kwargs):
            if not used:
                used.append(1)
                raise ops.http.client.BadStatusLine('SSH-2.0')
            return real(opener, request, *args, **kwargs)
        with mock.patch.object(ops.urllib.request.OpenerDirector, 'open', open_once):
            code, text, _ = self.run_ops('status', '--apps', 'orders')
        self.assertEqual((code, len(used)), (0, 1), text)

    def test_an_answer_that_ends_early_is_read_again(self):
        class Reply:
            headers = {'Content-Length': '50'}

            def __init__(self, data):
                self.data = data

            def read(self, limit):
                return self.data

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False
        self.plane.add('d1')
        real, used = ops.urllib.request.OpenerDirector.open, []

        def open_once(opener, request, *args, **kwargs):
            if not used:
                used.append(1)
                return Reply(b'[{"id"')
            return real(opener, request, *args, **kwargs)
        with mock.patch.object(ops.urllib.request.OpenerDirector, 'open', open_once):
            code, text, _ = self.run_ops('status', '--apps', 'orders')
        self.assertEqual((code, len(used)), (0, 1), text)


class Symbols(Case):
    KEPT = ('\U0001F339', '\U0001F600', '❤️', '\U0001F468‍\U0001F469‍\U0001F467', '\U0001F44D\U0001F3FE', '\U0001F1EE\U0001F1F3',
            '\U0001F3F4\U000E0067\U000E0062\U000E0073\U000E0063\U000E0074\U000E007F', '1️⃣', 'నమస్తే', '玫瑰')

    def test_symbols_stay_whole_in_logs_and_nothing_can_turn_a_line_around(self):
        for symbol in self.KEPT:
            self.assertEqual(ops.plain(f'a {symbol} b'), f'a {symbol} b')
        for char in ('\u202e', '\u2066', '\x1b', '\x07'):
            self.assertNotIn(char, ops.plain(f'a{char}b'))

    def test_symbols_in_names_reasons_and_secrets_reach_the_control_plane(self):
        self.plane.add('d1', application='Orders \U0001F339')
        for symbol in self.KEPT:
            code, text, _ = self.run_ops('restart', '--apps', 'orders', '--reason', f'why {symbol}')
            self.assertEqual(code, 0, text)
            code, text, _ = self.run_ops('update-secrets', '--apps', 'orders', '--options', 'apply=off',
                                         env={'MINA_SECRETS_JSON': '\ufeff' + json.dumps({'DB_PASSWORD': f'x{symbol}'}, ensure_ascii=False)})
            self.assertEqual((code, self.plane.changes[-1][2]), (0, {'values': {'DB_PASSWORD': f'x{symbol}'}}), text)
            self.assertNotIn(symbol, text.replace('Orders \U0001F339', ''))
        code, text, _ = self.run_ops('restart', '--apps', 'ORDERS \U0001F339'.split()[0], '--dry-run')
        self.assertEqual(code, 0, text)


class UpdateSecretsForAVersion(Case):
    def test_sends_only_what_the_deployment_does_not_have(self):
        self.plane.add('d1')
        self.package('2.0.0', secrets=('DB_PASSWORD', 'API_KEY'))
        env = {'MINA_SECRETS_JSON': json.dumps({'DB_PASSWORD': 'other', 'API_KEY': 'new'})}
        code, text, _ = self.run_ops('update-secrets', '--apps', 'orders', '--options', 'version=2.0.0', env=env)
        self.assertEqual((code, [body for _, _, body in self.plane.changes]), (0, [{'values': {'API_KEY': 'new'}}]), text)


if __name__ == '__main__':
    unittest.main()
