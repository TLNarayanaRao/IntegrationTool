"""One-step Control Plane setup: option resolution, generated files and run_admin settings."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[2]
LINUX = ROOT / 'scripts' / 'linux'
sys.path.insert(0, str(LINUX))
import control_plane_install as cpi  # noqa: E402

spec = importlib.util.spec_from_file_location('run_admin_under_test', ROOT / 'administrator' / 'run_admin.py')
run_admin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_admin)


def parse(*argv):
    return cpi.build_parser().parse_args(list(argv))


class ResolveTests(unittest.TestCase):
    def test_defaults_use_https_on_all_interfaces_and_dirs_outside_the_install_tree(self):
        plan = cpi.resolve(parse(), {}, {})
        self.assertEqual((plan['bind'], plan['port'], plan['tls_mode']), ('0.0.0.0', 9443, 'self-signed'))
        self.assertEqual(plan['home'], '/opt/mina/control-plane')
        self.assertEqual(plan['data_dir'], '/var/lib/mina-control-plane')
        self.assertEqual(plan['config_dir'], '/etc/mina-control-plane')
        self.assertFalse(plan['insecure_remote'])

    def test_plain_http_binds_loopback_unless_an_address_is_given(self):
        plan = cpi.resolve(parse('--no-tls'), {}, {})
        self.assertEqual((plan['bind'], plan['port'], plan['tls_mode']), ('127.0.0.1', 9080, 'off'))
        plan = cpi.resolve(parse('--no-tls', '--bind', '10.0.0.5', '--port', '8080'), {}, {})
        self.assertEqual((plan['bind'], plan['port']), ('10.0.0.5', 8080))
        self.assertTrue(plan['insecure_remote'])

    def test_data_inside_the_installation_root_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'outside the installation root'):
            cpi.resolve(parse('--prefix', '/opt/mina', '--data-dir', '/opt/mina/data'), {}, {})
        with self.assertRaisesRegex(ValueError, 'absolute'):
            cpi.resolve(parse('--log-dir', 'logs'), {}, {})
        with self.assertRaisesRegex(ValueError, 'non-root'):
            cpi.resolve(parse('--user', 'root'), {}, {})

    def test_rerun_remembers_listener_but_not_release_or_archive(self):
        state = {'bind': '10.1.1.1', 'port': 9555, 'tls_mode': 'self-signed', 'release': '1.0.1',
                 'administrator_archive': '/tmp/old.tar.gz', 'local_runtime': True}
        plan = cpi.resolve(parse(), {}, state)
        self.assertEqual((plan['bind'], plan['port'], plan['local_runtime']), ('10.1.1.1', 9555, True))
        self.assertEqual((plan['release'], plan['administrator_archive']), ('', ''))
        # Switching TLS off does not keep the remote HTTPS bind.
        self.assertEqual(cpi.resolve(parse('--no-tls'), {}, state)['bind'], '127.0.0.1')

    def test_supplied_certificate_needs_both_files(self):
        with self.assertRaisesRegex(ValueError, 'together'):
            cpi.resolve(parse('--tls-cert', '/tmp/c.pem'), {}, {})
        plan = cpi.resolve(parse('--tls-cert', '/tmp/c.pem', '--tls-key', '/tmp/k.pem'), {}, {})
        self.assertEqual(plan['tls_mode'], 'supplied')

    def test_answer_file_reuses_the_control_plane_ini_and_ignores_placeholders(self):
        with tempfile.TemporaryDirectory() as folder:
            answer = Path(folder) / 'answers.ini'
            template = (LINUX / 'mina-control-plane.ini').read_text(encoding='utf-8')
            answer.write_text(template.replace('[control-plane]\n', '[control-plane]\ntls=false\nfirewall=off\n'), encoding='utf-8')
            values = cpi.answer_values(answer)
        self.assertNotIn('api_key', values)
        self.assertNotIn('secret_key', values)
        self.assertEqual((values['prefix'], values['bind'], values['port']), ('/opt/mina', '127.0.0.1', '19080'))
        self.assertTrue(values['no_tls'])
        self.assertEqual(values['firewall'], 'off')
        plan = cpi.resolve(parse(), values, {})
        self.assertEqual((plan['tls_mode'], plan['bind'], plan['port'], plan['firewall']), ('off', '127.0.0.1', 19080, 'off'))
        # Command-line flags win over the answer file.
        self.assertEqual(cpi.resolve(parse('--port', '9999'), values, {})['port'], 9999)


class KeyAndFileTests(unittest.TestCase):
    def test_keys_are_generated_once_and_the_encryption_key_never_changes(self):
        api, secret, generated = cpi.ensure_keys({}, environ={})
        self.assertTrue(generated)
        self.assertTrue(api.startswith('mina-owner_'))
        self.assertGreaterEqual(len(secret), 48)
        existing = {'MINA_ADMIN_API_KEY': api, 'MINA_ADMIN_SECRET_KEY': secret}
        self.assertEqual(cpi.ensure_keys(existing, environ={}), (api, secret, False))
        with self.assertRaisesRegex(ValueError, 'different encryption key'):
            cpi.ensure_keys(existing, supplied_secret='another-secret-value-123', environ={})
        self.assertEqual(cpi.ensure_keys({}, 'operator-key-1234567', 'operator-secret-123456', environ={})[2], False)
        with self.assertRaisesRegex(ValueError, 'at least 16'):
            cpi.ensure_keys({}, 'short', environ={})

    def test_environment_file_round_trips_special_characters(self):
        values = {'MINA_ADMIN_API_KEY': 'a"b\\c$d #e', 'MINA_ADMIN_PORT': 9443,
                  'MINA_ADMIN_RUNTIME_COMMAND': '/opt/mina/runtime/mina-runtime --application "{application}"'}
        text = cpi.env_file_text(values)
        self.assertEqual(cpi.parse_env_file(text), {key: str(value) for key, value in values.items()})
        with self.assertRaisesRegex(ValueError, 'line breaks'):
            cpi.env_file_text({'X': 'a\nb'})

    def test_service_environment_and_unit(self):
        plan = cpi.resolve(parse('--name', 'mina-cp-qa', '--port', '19443'), {}, {})
        env = cpi.service_environment(plan, 'k' * 20, 's' * 20, ('/etc/x/tls/c.crt', '/etc/x/tls/c.key'))
        self.assertEqual(env['MINA_ADMIN_SSL_CERTFILE'], '/etc/x/tls/c.crt')
        self.assertEqual(env['MINA_ADMIN_DATA_DIR'], '/var/lib/mina-cp-qa')
        unit = cpi.service_unit(plan)
        for line in ('User=mina', 'Restart=on-failure', 'KillMode=process', 'WantedBy=multi-user.target',
                     'EnvironmentFile=/etc/mina-cp-qa/control-plane.env', 'NoNewPrivileges=yes',
                     'StandardOutput=append:/var/log/mina-cp-qa/administrator.log'):
            self.assertIn(line, unit)
        self.assertIn('StandardOutput=journal', cpi.service_unit(plan, append_output=False))
        self.assertNotIn('k' * 20, unit)
        runtime = cpi.runtime_environment(plan, '/opt/mina/software')
        self.assertIn('{application}', runtime['MINA_ADMIN_RUNTIME_COMMAND'])

    def test_certificate_names_and_openssl_command(self):
        plan = cpi.resolve(parse('--bind', '10.2.3.4', '--tls-hostname', 'cp.example.com', '--tls-hostname', '192.0.2.10'), {}, {})
        dns, ips = cpi.certificate_names(plan, hostname='host1', fqdn='host1.corp.example', addresses=['10.2.3.4'])
        self.assertEqual(dns, ['host1.corp.example', 'host1', 'localhost', 'cp.example.com'])
        self.assertEqual(ips, ['127.0.0.1', '::1', '192.0.2.10', '10.2.3.4'])
        command = cpi.openssl_command('/c.crt', '/k.key', dns, ips)
        san = command[command.index('-addext') + 1]
        self.assertTrue(san.startswith('subjectAltName=DNS:host1.corp.example'))
        self.assertIn('IP:10.2.3.4', san)
        self.assertIn('extendedKeyUsage=serverAuth', command)

    def test_firewall_commands(self):
        self.assertEqual(cpi.firewall_commands('ufw', 9443), [['ufw', 'allow', '9443/tcp', 'comment', 'MINA Control Plane']])
        self.assertEqual(cpi.firewall_commands('ufw', 9443, remove=True), [['ufw', 'delete', 'allow', '9443/tcp']])
        self.assertEqual(cpi.firewall_commands('firewalld', 9443)[0], ['firewall-cmd', '--permanent', '--add-port', '9443/tcp'])
        self.assertEqual(cpi.firewall_commands(None, 9443), [])

    def test_public_url_and_probe_host(self):
        plan = cpi.resolve(parse(), {}, {})
        self.assertEqual(cpi.public_url(plan, ['cp.example.com']), 'https://cp.example.com:9443/')
        self.assertEqual(cpi.probe_host('0.0.0.0'), '127.0.0.1')
        self.assertEqual(cpi.probe_host('::'), '::1')
        self.assertTrue(cpi.is_loopback('127.0.0.1') and not cpi.is_loopback('0.0.0.0'))

    def test_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            runner = cpi.Runner(dry_run=True)
            target = Path(folder) / 'sub' / 'file.env'
            runner.write(target, 'SECRET=x', 0o600, secret=True)
            runner.directory(Path(folder) / 'dir', 0o750)
            result = runner.run(['definitely-not-a-command'])
            self.assertEqual(result.returncode, 0)
            self.assertFalse(target.exists())
            self.assertFalse((Path(folder) / 'dir').exists())

    def test_bundle_version_is_read_from_the_transfer_zip(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / 'bundle.zip'
            with zipfile.ZipFile(archive, 'w') as output:
                output.writestr('software/VERSION', '1.2.3\n')
            self.assertEqual(cpi.bundle_version({'from_bundle': True, 'entry': archive}), '1.2.3')
            self.assertEqual(cpi.bundle_version({'from_bundle': False, 'entry': archive}), '')


class BundleTests(unittest.TestCase):
    @unittest.skipIf(sys.version_info < (3, 12), 'The setup bundle requires Python 3.12 or newer')
    def test_bundle_carries_the_installer_version_and_wrapper(self):
        setup_spec = importlib.util.spec_from_file_location('mina_setup_bundle', LINUX / 'mina-setup.py')
        setup = importlib.util.module_from_spec(setup_spec)
        setup_spec.loader.exec_module(setup)
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / 'MinaLinuxSetup.zip'
            setup.bundle(archive)
            with zipfile.ZipFile(archive) as bundle:
                names = set(bundle.namelist())
                self.assertIn('control_plane_install.py', names)
                self.assertIn('software/scripts/linux/mina-cp-setup.sh', names)
                if 'software/VERSION' in names:
                    self.assertRegex(bundle.read('software/VERSION').decode().strip(), cpi.SEMVER)
            wrapper = (Path(folder) / 'mina-cp-setup.sh').read_bytes()
            self.assertTrue(wrapper.startswith(b'#!/usr/bin/env bash\n'))
            self.assertNotIn(b'\r\n', wrapper)


class RunAdminSettingsTests(unittest.TestCase):
    def test_json_configuration_fills_missing_environment_only(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / 'control-plane.json'
            cert, key = Path(folder) / 'c.crt', Path(folder) / 'c.key'
            cert.write_text('x'); key.write_text('y')
            config.write_text(json.dumps({'host': '0.0.0.0', 'port': 9443, 'apiKey': 'from-file-key-123',
                                          'dataDir': str(Path(folder) / 'data'), 'tlsCertFile': str(cert),
                                          'tlsKeyFile': str(key), 'logDir': str(folder)}), encoding='utf-8')
            environ = {'MINA_ADMIN_CONFIG_FILE': str(config), 'MINA_ADMIN_PORT': '9555'}
            options = run_admin.prepare_environment([], environ)
        self.assertEqual(options, {'host': '0.0.0.0', 'port': 9555, 'ssl_certfile': str(cert), 'ssl_keyfile': str(key)})
        self.assertEqual(environ['MINA_ADMIN_API_KEY'], 'from-file-key-123')
        self.assertEqual(environ['MINA_ADMIN_DATA_DIR'], str(Path(folder) / 'data'))

    def test_environment_file_configuration_and_validation(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / 'control-plane.env'
            config.write_text(cpi.env_file_text({'MINA_ADMIN_HOST': '127.0.0.1', 'MINA_ADMIN_PORT': 9080,
                                                 'MINA_ADMIN_API_KEY': 'a"quoted\\key'}), encoding='utf-8')
            environ = {}
            options = run_admin.prepare_environment(['--config', str(config)], environ)
            self.assertEqual(options, {'host': '127.0.0.1', 'port': 9080})
            self.assertEqual(environ['MINA_ADMIN_API_KEY'], 'a"quoted\\key')
            with self.assertRaisesRegex(SystemExit, 'both'):
                run_admin.prepare_environment([], {'MINA_ADMIN_SSL_CERTFILE': str(config)})
            with self.assertRaisesRegex(SystemExit, 'not found'):
                run_admin.prepare_environment([], {'MINA_ADMIN_SSL_CERTFILE': str(config), 'MINA_ADMIN_SSL_KEYFILE': str(Path(folder) / 'no.key')})
            with self.assertRaisesRegex(SystemExit, '1..65535'):
                run_admin.prepare_environment([], {'MINA_ADMIN_PORT': '70000'})

    def test_packaged_build_keeps_data_outside_the_program_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            program = Path(folder) / 'program' / '_internal'
            program.mkdir(parents=True)
            environ = {}
            run_admin.prepare_environment([], environ, frozen=True, frozen_root=program)
            data = Path(environ['MINA_ADMIN_DATA_DIR'])
            self.assertNotIn(Path(folder) / 'program', data.parents)
            # An existing in-tree data folder keeps working (earlier releases).
            (program / 'data').mkdir(); (program / 'data' / 'teams.json').write_text('[]')
            environ = {}
            run_admin.prepare_environment([], environ, frozen=True, frozen_root=program)
            self.assertEqual(Path(environ['MINA_ADMIN_DATA_DIR']), program / 'data')
            environ = {'MINA_ADMIN_DATA_DIR': '/srv/mina'}
            run_admin.prepare_environment([], environ, frozen=True, frozen_root=program)
            self.assertEqual(environ['MINA_ADMIN_DATA_DIR'], '/srv/mina')


if __name__ == '__main__':
    unittest.main()
