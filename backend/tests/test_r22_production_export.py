"""What an exported Python application needs on a production host: version checks, only the
secrets it uses, exact versions to install, a service script and errors that name the server."""
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
import zipfile
from pathlib import Path

import httpx

from app.engine_handoff import constraints_txt, dockerfile, requirements_txt
from app.excel_activity import read_excel
from app.http_transport import _connection_detail
from app.main import build_deployment_archive
from app.models import Project
from app import raw_python
from app.raw_python import referenced_secret_keys
from backend.tests.test_cp_engine_hooks import archive, clean_environment, task

SUPPORT = Path(raw_python.__file__).with_name('raw_python_support')
CHECKS = [{'name': 'Engine', 'modules': ['pydantic', 'httpx'], 'install': 'python -m pip install "pydantic>=2.12,<3" "httpx==0.28.1"', 'any': False},
          {'name': 'JWT', 'modules': ['jwt'], 'install': 'python -m pip install "PyJWT[crypto]>=2.15,<3"', 'any': False}]


def load_diagnostics(checks):
    """The preflight module as an exported application loads it."""
    from importlib import util
    import types
    support = SUPPORT
    package = types.ModuleType('_r22_app')
    package.__path__ = [str(support)]
    requirements = types.ModuleType('_r22_app.requirements')
    requirements.__dict__.update(CHECKS=checks, EXTERNAL_FILES=[], PATH_PROPERTIES={'local': {}}, PATH_PROPERTY_KEYS={'local': ()},
                                 TYPED_OVERRIDES={'local': {}}, REQUIRED_SECRETS={'local': []})
    with unittest.mock.patch.dict(sys.modules, {'_r22_app': package, '_r22_app.requirements': requirements}):
        spec = util.spec_from_file_location('_r22_app.diagnostics', support / 'diagnostics.py')
        module = util.module_from_spec(spec)
        sys.modules['_r22_app.diagnostics'] = module
        spec.loader.exec_module(module)
    return module


class PreflightVersionTests(unittest.TestCase):
    def report(self, **versions):
        module = load_diagnostics(CHECKS)

        def version(name):
            if name not in versions:
                raise module.metadata.PackageNotFoundError(name)
            return versions[name]
        with unittest.mock.patch.object(module.metadata, 'version', version):
            return module.check_runtime('local')

    def test_an_old_package_fails_and_a_newer_one_only_warns(self):
        good = self.report(pydantic='2.12', httpx='0.28.1', PyJWT='2.15.0')
        self.assertEqual((good['ready'], good['warnings']), (True, []))
        old = self.report(pydantic='2.9.2', httpx='0.28.1', PyJWT='2.14.9')
        self.assertFalse(old['ready'])
        self.assertEqual([(row['name'], row['found']) for row in old['failures']], [('pydantic', '2.9.2'), ('PyJWT', '2.14.9')])
        self.assertEqual(old['failures'][1]['install'], 'python -m pip install "PyJWT[crypto]>=2.15,<3"')
        new = self.report(pydantic='3.0rc1', httpx='0.29.0', PyJWT='2.15.dev1')
        self.assertTrue(new['ready'])
        self.assertEqual([row['name'] for row in new['warnings']], ['pydantic', 'httpx'])

    def test_unreadable_versions_and_old_python(self):
        self.assertTrue(self.report(pydantic='unknown', httpx='')['ready'])
        module = load_diagnostics([])
        with unittest.mock.patch.object(module.sys, 'version_info', (3, 9, 1)):
            report = module.check_runtime('local')
        self.assertEqual((report['ready'], report['failures'][0]['found']), (False, '3.9.1'))


class SecretSelectionTests(unittest.TestCase):
    def project(self, expression, **extra):
        return {'tasks': [{'id': 't', 'activities': [{'id': 'a', 'config': {'value': expression}}]}], 'resources': [],
                'properties': {'local': [{'key': 'alias', 'value': '${properties.db.password}'}, {'key': 'db.password', 'value': ''},
                                         {'key': 'unused.password', 'value': ''}]}, **extra}

    def test_only_secrets_the_application_reads_are_required(self):
        keys = ['db.password', 'resources.r.config.password', 'unused.password']
        self.assertEqual(referenced_secret_keys(self.project('${properties.alias}'), keys), keys[:2])
        self.assertEqual(referenced_secret_keys(self.project("tib:getMinaProperty('unused.password')"), keys), keys)
        for computed in ('${properties}', 'properties[input.key]', 'bw:getMinaProperty($name)', "properties.get('x' + name)"):
            self.assertEqual(referenced_secret_keys(self.project(computed), keys), keys, computed)

    def test_the_archive_asks_for_no_unused_secret(self):
        flow = task('main', [('start', 'start', {}), ('log', 'log', {'message': '${properties.used.password}'}), ('end', 'end', {})], 'starter')
        item = Project.model_validate({'id': 'p', 'name': 'P', 'tasks': [flow], 'properties': {'local': [
            {'key': 'used.password', 'value': 'secret-one', 'data_type': 'password'}, {'key': 'other.password', 'value': 'secret-two', 'data_type': 'password'}]}})
        content, _name, _media, manifest = build_deployment_archive(item, 'on-prem', ['local'], None, 'python-engine', None)
        self.assertEqual(manifest['secretKeys'], ['used.password'])
        with zipfile.ZipFile(io.BytesIO(content)) as bundle:
            files = {name: bundle.read(name) for name in bundle.namelist()}
        self.assertFalse([name for name, body in files.items() if b'secret-one' in body or b'secret-two' in body])
        self.assertNotIn(b'other.password', files['application/requirements.py'].split(b'REQUIRED_SECRETS')[1])
        self.assertIn(b'other.password', files['README.md'], 'it stays a documented property')
        self.assertTrue(files['service.sh'].startswith(b'#!/bin/sh\n'))
        self.assertNotIn(b'\r', files['service.sh'])


class HandoffFileTests(unittest.TestCase):
    def test_constraints_pin_installed_packages_and_their_dependencies(self):
        lines = [line for line in constraints_txt(CHECKS).decode().splitlines() if line and not line.startswith('#')]
        pins = dict(line.split('==') for line in lines)
        self.assertTrue({'pydantic', 'pydantic-core', 'httpx', 'httpcore', 'pyjwt', 'cryptography'} <= set(pins), pins)
        self.assertEqual(list(pins), sorted(pins))
        self.assertTrue(all(re.fullmatch(r'[a-z0-9-]+==[A-Za-z0-9.!_-]+', line) for line in lines))
        self.assertNotIn('email-validator', pins, 'an extra nobody asked for')
        try:
            from packaging.requirements import Requirement
        except ImportError:
            return
        for line in requirements_txt(CHECKS, 'x').decode().splitlines():
            if line and not line.startswith('#'):
                wanted = Requirement(line)
                self.assertTrue(wanted.specifier.contains(pins[wanted.name.lower()]), line)

    def test_the_image_runs_as_an_ordinary_user_and_names_what_is_missing(self):
        text = dockerfile([*CHECKS, {'name': 'Java bridge', 'java': True, 'install': 'Install Java 17'}]).decode()
        self.assertRegex(text, r'(?m)^FROM python:3\.\d+-slim$')
        self.assertIn('COPY --chown=10001 . .', text)
        self.assertLess(text.index('COPY --chown'), text.index('USER 10001'))
        self.assertIn('#   Java bridge: Install Java 17', text)
        self.assertNotIn('Java', dockerfile(CHECKS).decode())


class ErrorTextTests(unittest.TestCase):
    def test_a_failed_connection_names_the_server_but_no_credentials(self):
        error = httpx.ConnectError('[Errno 111] Connection refused')
        self.assertEqual(_connection_detail('https://user:pass@api.test/v1?token=x', error), ': api.test:443 ([Errno 111] Connection refused)')
        self.assertEqual(_connection_detail('http://[::1]:81/', httpx.ConnectTimeout('')), ': [::1]:81 (timed out)')
        self.assertEqual(_connection_detail('http://host:bad/', error), '')

    def test_a_broker_failure_names_the_broker(self):
        try:
            import pika
        except ImportError:
            self.skipTest('pika is not installed')
        from app.amqp import _rabbit_connection
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        with self.assertRaises(pika.exceptions.AMQPConnectionError) as raised:
            _rabbit_connection({'hostPort': f'127.0.0.1:{port}', 'connectionTimeoutMsec': 1000, 'password': 'hidden'})
        self.assertRegex(str(raised.exception), rf'^Could not connect to 127\.0\.0\.1:{port}: .+')
        self.assertNotIn('hidden', str(raised.exception))

    def test_an_empty_workbook_path_is_explained(self):
        with self.assertRaisesRegex(ValueError, 'path is empty'):
            read_excel({'filePath': ''})

    def test_a_bad_http_port_is_named(self):
        flow = task('main', [('in', 'http_listener', {'path': '/x', 'method': 'GET', 'port': 8099}), ('end', 'end', {})], 'starter')
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            package = archive(folder, Project.model_validate({'id': 'web', 'name': 'Web', 'tasks': [flow]}))
            for bad in ('abc', '70000', '0'):
                result = subprocess.run([sys.executable, str(package)], cwd=folder, capture_output=True, text=True, timeout=60,
                                        env=clean_environment(MINA_HTTP_PORT=bad))
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn('MINA_HTTP_PORT must be a port number', result.stderr)


@unittest.skipUnless(sys.platform.startswith('linux'), 'service.sh needs a POSIX shell')
class ServiceScriptTests(unittest.TestCase):
    def test_start_status_stop_and_settings_that_are_not_evaluated(self):
        with tempfile.TemporaryDirectory(prefix='my app ') as folder:
            root = Path(folder)
            shutil.copy(SUPPORT / 'service.sh', root / 'service.sh')
            (root / '.venv' / 'bin').mkdir(parents=True)
            (root / '.venv' / 'bin' / 'python').symlink_to(sys.executable)
            (root / 'run.py').write_text('import json, os, signal, time\n'
                                         'json.dump(dict(os.environ), open("seen.json", "w"))\n'
                                         'if os.environ.get("CODE"): raise SystemExit(int(os.environ["CODE"]))\n'
                                         'signal.signal(signal.SIGTERM, lambda *_: exit(0))\ntime.sleep(60)\n')
            (root / 'app.env').write_bytes(b'# note\r\nMINA_PROP_a.b=$(touch hacked) `x` "q"\r\n\nLAST=1')

            def call(command):
                return subprocess.run(['sh', str(root / 'service.sh'), command], capture_output=True, text=True, timeout=30, cwd='/',
                                      env={'PATH': os.environ['PATH']})
            self.assertEqual(call('status').returncode, 3)
            started = call('start')
            self.assertEqual(started.returncode, 0, started.stderr)
            self.assertIn('Already running', call('start').stdout)
            self.assertEqual(call('status').returncode, 0)
            seen = json.loads((root / 'seen.json').read_text())
            self.assertEqual((seen['MINA_PROP_a.b'], seen['LAST']), ('$(touch hacked) `x` "q"', '1'))
            self.assertFalse((root / 'hacked').exists())
            begun = time.monotonic()
            self.assertIn('Stopped', call('stop').stdout)
            self.assertLess(time.monotonic() - begun, 10)
            self.assertIn('Not running', call('stop').stdout)
            (root / 'app.env').write_text('CODE=2\n')
            failed = call('start')
            self.assertEqual(failed.returncode, 1)
            self.assertIn('exit code 2', failed.stderr)
            (root / 'app.env').write_text('CODE=0\n')
            self.assertIn('finished its work', call('start').stdout)
            (root / 'service.pid').write_text(str(os.getpid()))  # a number another program uses
            self.assertEqual(call('status').returncode, 3)
            # After a reboot the number can belong to another exported application.
            other = root / 'other'
            shutil.copytree(root / '.venv', other / '.venv', symlinks=True)
            for name in ('service.sh', 'run.py'):
                shutil.copy(root / name, other / name)
            self.assertEqual(subprocess.run(['sh', str(other / 'service.sh'), 'start'], capture_output=True, timeout=30).returncode, 0)
            number = (other / 'service.pid').read_text()
            (root / 'service.pid').write_text(number)
            self.assertIn('Not running', call('stop').stdout)
            os.kill(int(number), 0)
            self.assertIn('Stopped', subprocess.run(['sh', str(other / 'service.sh'), 'stop'], capture_output=True, text=True, timeout=30).stdout)


if __name__ == '__main__':
    unittest.main()
