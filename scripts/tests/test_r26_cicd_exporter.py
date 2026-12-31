"""mina_export.py with awkward names, symbols of every kind, and wrong input. Runs on every platform."""
from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
os.environ.setdefault('MINA_DATA_DIR', tempfile.mkdtemp(prefix='mina-r26-'))

from app import cicd_export  # noqa: E402

SYMBOLS = {
    'rose': '\U0001F339', 'smile': '\U0001F600', 'crying face': '\U0001F62D', 'heart': '❤️', 'heart as text': '♥',
    'broken heart': '\U0001F494', 'mending heart': '❤️‍\U0001FA79', 'family': '\U0001F468‍\U0001F469‍\U0001F467‍\U0001F466',
    'skin tone': '\U0001F44D\U0001F3FE', 'flag': '\U0001F1EE\U0001F1F3', 'flag of a region': '\U0001F3F4\U000E0067\U000E0062\U000E0073\U000E0063\U000E0074\U000E007F',
    'rainbow flag': '\U0001F3F3️‍\U0001F308', 'keycap': '1️⃣', 'new face': '\U0001FAE8', 'accents': 'éäü', 'combined accent': 'é',
    'telugu': 'నమస్తే', 'arabic': 'سلام', 'chinese': '玫瑰', 'math': '\U0001D54F', 'quotes': '"\'`$(x)\\',
}


class ExporterCase(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix='mina-exporter-'))
        self.addCleanup(shutil.rmtree, self.work, True)
        self.dist = self.work / 'build' / 'dist'
        self.source = json.loads((ROOT / 'frontend/public/samples/rest-service.json').read_text(encoding='utf-8'))

    def project(self, file='p.json', **changes):
        path = self.work / file
        path.write_text(json.dumps({**self.source, **changes}, ensure_ascii=False), encoding='utf-8')
        return path

    def run_tool(self, *args, **env):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cicd_export.main([str(value) for value in args])
        return code, out.getvalue() + err.getvalue()

    def export(self, *projects, **env):
        args = [value for project in projects for value in ('--project', project)]
        return self.run_tool('export', *args, '--output-dir', self.dist, **env)

    def releases(self):
        return json.loads((self.dist / 'releases.json').read_text(encoding='utf-8'))['releases']


class Names(ExporterCase):
    def test_a_name_that_is_a_folder_or_nothing_deletes_nothing(self):
        """'..' used to delete the folder above the output, and a name of symbols only the output itself."""
        self.dist.mkdir(parents=True)
        keep = [self.dist / 'keep.txt', self.dist.parent / 'keep.txt']
        for file in keep:
            file.write_text('x')
        for name in ('..', '.', '../..', '/', '\U0001F339', '❤️ \U0001F600', ' ', '---', '.hidden'):
            code, output = self.export(self.project(packaging={'artifact_name': name, 'version': '1.0.0'}))
            self.assertEqual(code, 1, (name, output))
            self.assertIn('Packaging artifact name', output)
            self.assertIn("for example 'orders-api'", output)
            self.assertTrue(all(file.exists() for file in keep), name)

    def test_a_name_with_symbols_is_written_plainly_and_said_so(self):
        for symbol in SYMBOLS.values():
            code, output = self.export(self.project(packaging={'artifact_name': f'Orders {symbol} API', 'version': '1.0.0'}))
            self.assertEqual(code, 0, output)
            app = self.releases()[0]['app']
            self.assertRegex(app, r'^Orders-.*API$')
            self.assertRegex(app, r'^[A-Za-z0-9_.-]+$')
            self.assertTrue((self.dist / app / 'release.json').is_file())
            self.assertIn('is written', ' '.join(self.releases()[0]['notes']))

    def test_the_version_is_the_same_everywhere(self):
        code, output = self.export(self.project(packaging={'artifact_name': 'orders', 'version': '1.0 \U0001F339'}))
        self.assertEqual(code, 0, output)
        release = self.releases()[0]
        self.assertEqual(release['version'], '1.0')
        with zipfile.ZipFile(self.dist / 'orders' / release['archive']) as bundle:
            self.assertEqual(json.loads(bundle.read('manifest.json'))['version'], '1.0')
        self.assertIn('MINA_VERSION=1.0\n', (self.dist / 'orders' / 'deploy-dev.env').read_text(encoding='utf-8'))
        for version in ('\U0001F339', '1' * 65, '.1'):
            code, output = self.export(self.project(packaging={'artifact_name': 'orders', 'version': version}))
            self.assertEqual(code, 1, version)
            self.assertIn('Packaging version', output)

    def test_settings_of_a_renamed_app_still_apply(self):
        folder = self.work / 'environments'
        folder.mkdir()
        (folder / 'dev.yaml').write_text('name: dev\ndeploy:\n  target: linux\napps:\n  "Orders \U0001F339":\n    enabled: false\n', encoding='utf-8')
        code, output = self.run_tool('export', '--project', self.project(packaging={'artifact_name': 'Orders \U0001F339'}),
                                     '--output-dir', self.dist, '--environments-dir', folder)
        self.assertEqual(code, 0, output)
        self.assertIn('MINA_APP_ENABLED=false', (self.dist / 'Orders' / 'deploy-dev.env').read_text(encoding='utf-8'))

    def test_an_app_that_left_the_build_is_not_deployed_again(self):
        first, second = (self.project(f'{name}.json', packaging={'artifact_name': name, 'version': '1.0.0'}) for name in ('orders', 'billing'))
        self.assertEqual(self.export(first, second)[0], 0)
        (self.dist / 'notes').mkdir()
        self.assertEqual(self.export(first)[0], 0)
        self.assertEqual(sorted(path.name for path in self.dist.iterdir() if path.is_dir()), ['notes', 'orders'])
        self.assertEqual(self.run_tool('checksum', '--dist', self.dist)[0], 0)


class Symbols(ExporterCase):
    def test_every_symbol_reaches_the_archive_unchanged(self):
        rows = [{'key': f'greeting.{index}', 'value': value, 'data_type': 'string'} for index, value in enumerate(SYMBOLS.values())]
        self.source['tasks'][0]['activities'][2]['config']['message'] = ' '.join(f"${{properties.{row['key']}}}" for row in rows)
        code, output = self.export(self.project('projet \U0001F339.json', name=f"Orders {''.join(SYMBOLS.values())}", properties={'dev': rows},
                                                active_environment='dev', packaging={'artifact_name': 'orders', 'version': '1.0.0'}))
        self.assertEqual(code, 0, output)
        release = self.releases()[0]
        self.assertEqual(release['applicationName'], f"Orders {''.join(SYMBOLS.values())}")
        with zipfile.ZipFile(self.dist / 'orders' / release['archive']) as bundle:
            tree = ast.parse(bundle.read('application/project.py').decode('utf-8'))
        project = next(node for node in ast.walk(tree) if isinstance(node, ast.Call) and getattr(node.func, 'id', '') == 'Project')
        profiles = next(item.value for item in project.keywords if item.arg == 'properties')
        dev = next(value for key, value in zip(profiles.keys, profiles.values) if ast.literal_eval(key) == 'dev')
        found = [{item.arg: ast.literal_eval(item.value) for item in row.keywords} for row in dev.elts]
        stored = {row['key']: row['value'] for row in found}
        for row in rows:
            self.assertEqual(stored.get(row['key']), row['value'], ascii(row['value']))

    def test_every_symbol_in_a_secret_value(self):
        source = json.loads((ROOT / 'frontend/public/samples/secure-partner-api.json').read_text(encoding='utf-8'))
        self.source = {**source, 'packaging': {'artifact_name': 'partner', 'version': '1.0.0'}}
        self.assertEqual(self.export(self.project())[0], 0)
        names = self.releases()[0]['requiredSecrets']['dev']
        self.assertTrue(names)
        for symbol in SYMBOLS.values():
            values = {name: f'x{symbol}y' for name in names}
            code, output = self.run_tool('secrets', '--dist', self.dist, '--environment', 'dev', '--out-dir', self.work / 'out',
                                         MINA_SECRETS_JSON='\ufeff' + json.dumps({'apps': {'partner': values}}, ensure_ascii=False))
            self.assertEqual(code, 0, output)
            self.assertEqual(json.loads((self.work / 'out' / 'partner.json').read_text(encoding='utf-8')), values)
            self.assertNotIn(symbol, output)
        code, output = self.run_tool('secrets', '--dist', self.dist, '--environment', 'dev', '--out-dir', self.work / 'out',
                                     MINA_SECRETS_JSON=json.dumps({name: 12345 for name in names}))
        self.assertEqual(code, 1)
        self.assertIn('in quotes', output)
        self.assertNotIn('12345', output)

    def test_a_console_without_symbols_is_no_error(self):
        """Windows consoles and redirected output often use a code page."""
        project = self.project('p \U0001F339.json', packaging={'artifact_name': 'Orders \U0001F339', 'version': '1.0.0'})
        for args, code in ((['export', '--project', str(project), '--output-dir', str(self.dist)], 0),
                           (['export', '--project', str(self.work / '\U0001F339.json'), '--output-dir', str(self.dist)], 1)):
            result = subprocess.run([sys.executable, str(ROOT / 'CICD/scripts/mina_export.py'), *args], capture_output=True, cwd=ROOT,
                                    env={**os.environ, 'PYTHONIOENCODING': 'cp1252', 'PYTHONUTF8': '0', 'MINA_DATA_DIR': str(self.work / 'data')})
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertNotIn(b'Traceback', result.stderr)


class Checks(ExporterCase):
    def test_an_empty_password_that_is_used_is_reported(self):
        self.source['tasks'][0]['activities'][2]['config']['message'] = '${properties.partner.key}'
        rows = [{'key': key, 'value': value, 'data_type': 'password'} for key, value in (('partner.key', ''), ('partner.key2', ''), ('other', ''))]
        code, output = self.export(self.project(properties={'dev': rows}, active_environment='dev'))
        self.assertEqual(code, 0, output)
        self.assertIn('password properties partner.key are used but empty', output)
        rows[0]['value'] = 'placeholder-text'
        code, output = self.export(self.project(properties={'dev': rows}, active_environment='dev'))
        self.assertNotIn('used but empty', output)
        release = self.releases()[0]
        self.assertEqual(release['requiredSecrets']['dev'], ['partner.key'])
        with zipfile.ZipFile(self.dist / release['app'] / release['archive']) as bundle:
            self.assertFalse([name for name in bundle.namelist() if b'placeholder-text' in bundle.read(name)])

    def exported(self):
        code, output = self.export(self.project(packaging={'artifact_name': 'orders', 'version': '1.0.0'}))
        self.assertEqual(code, 0, output)

    def test_an_environment_that_was_not_exported_is_an_error(self):
        self.exported()
        code, output = self.run_tool('verify', '--dist', self.dist, '--environment', 'uat')
        self.assertEqual(code, 1, output)
        self.assertIn("not exported for environment 'uat'; it has: dev", output)

    def test_every_profile_is_checked_and_reported_in_order(self):
        self.exported()
        seen = []

        def preflight(archive, profile, python, secrets_file=None, **options):
            seen.append(profile)
            return {'ready': profile != 'qa', 'exitCode': 0, 'failures': [] if profile != 'qa' else
                    [{'kind': 'python-package', 'name': 'lxml', 'install': 'pip install lxml'}]}
        with mock.patch.object(cicd_export, 'preflight', preflight):
            code, output = self.run_tool('verify', '--dist', self.dist)
        self.assertEqual((code, sorted(seen)), (1, ['dev', 'pre', 'prod', 'qa']), output)
        places = [output.index(f'orders [{name}/{name}]') for name in ('dev', 'qa', 'pre', 'prod')]
        self.assertEqual(places, sorted(places), output)
        self.assertIn('lxml', output)

    def test_the_same_requirements_are_installed_once(self):
        projects = [self.project(f'{name}.json', packaging={'artifact_name': name, 'version': '1.0.0'}) for name in ('orders', 'billing')]
        self.assertEqual(self.export(*projects)[0], 0)
        calls = []

        def run(command, what, timeout, **options):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, '{"ok": true}', '')
        with mock.patch.object(cicd_export, '_run', run):
            self.run_tool('verify', '--dist', self.dist, '--install-requirements', self.work / 'venv')
        self.assertEqual(len([command for command in calls if 'pip' in command]), 1)

    def test_a_tool_that_hangs_or_is_missing_is_explained(self):
        with self.assertRaisesRegex(cicd_export.CicdError, 'pip install did not end within 1 seconds'):
            cicd_export._run([sys.executable, '-c', 'import time; time.sleep(20)'], 'pip install', 1)
        with self.assertRaisesRegex(cicd_export.CicdError, 'cannot start'):
            cicd_export._run([str(self.work / 'nothing')], 'pip install', 1)

    def test_a_place_that_cannot_be_written_is_no_traceback(self):
        self.dist.parent.mkdir(parents=True)
        self.dist.write_text('a file, not a folder')
        code, output = self.export(self.project(packaging={'artifact_name': 'orders', 'version': '1.0.0'}))
        self.assertEqual(code, 1)
        self.assertIn('ERROR: ', output)

    def test_the_verify_address_is_checked_and_handed_to_the_deployment(self):
        folder = self.work / 'environments'
        folder.mkdir()

        def load(text):
            (folder / 'dev.yaml').write_text(f'name: dev\ndeploy:\n  target: control-plane\napps:\n  orders:\n    {text}\n', encoding='utf-8')
            return cicd_export.load_environment(folder / 'dev.yaml')
        for text in ('verify_url: ftp://x/', 'verify_url: https://user:pw@x/', 'verify_url: "https://x/a b"', 'verify_seconds: 0',
                     'verify_seconds: soon', 'verify_seconds: true'):
            with self.assertRaisesRegex(cicd_export.CicdError, 'verify_', msg=text):
                load(text)
        config = load('verify_url: https://orders.example/health?full=1&x=2')
        release = {key: 'x' for key in ('app', 'k8sName', 'version', 'archive', 'sha256')}
        text = cicd_export.deploy_env(config, config['apps']['orders'], release)
        self.assertIn("MINA_VERIFY_URL='https://orders.example/health?full=1&x=2'\n", text)
        self.assertIn('MINA_VERIFY_SECONDS=60\n', text)


if __name__ == '__main__':
    unittest.main()
