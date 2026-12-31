"""The Linux installer run for real in a temporary folder, the SSH deployment, and the workflow files.

The installer runs unchanged except for its check for root; systemctl, runuser, chown and install are
stand-ins that work without rights. Needs bash and flock (Linux); the workflow checks run everywhere.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CICD = ROOT / 'CICD'
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_r24_cicd_scripts as scripts  # noqa: E402  (as a module: its tests are not collected again)

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

LINUX = scripts.LINUX and shutil.which('flock')
SYSTEMCTL = '''#!/usr/bin/env bash
# Active unless the current release is listed in $FAKE/bad.
current="$(basename "$(readlink "$FAKE/opt/orders/current" 2>/dev/null)")"
case "$1" in
  is-active) [[ -n "$current" && ! -f "$FAKE/stopped" ]] && ! grep -qx "$current" "$FAKE/bad" ;;
  is-failed) grep -qx "$current" "$FAKE/bad" ;;
  show) echo 0 ;;
  restart) sleep "$(cat "$FAKE/delay" 2>/dev/null || echo 0)" ;;
esac
'''
INSTALL = '''#!/usr/bin/env bash
args=()
while (($#)); do case "$1" in -o|-g) shift 2 ;; *) args+=("$1"); shift ;; esac; done
exec /usr/bin/install "${args[@]}"
'''
RUNUSER = '#!/usr/bin/env bash\nshift 3\nexec "$@"\n'


@unittest.skipUnless(LINUX, 'bash, sha256sum and flock on Linux are required')
class Installer(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix='mina-installer-'))
        self.addCleanup(shutil.rmtree, self.work, True)
        self.staging = self.work / 'incoming'
        for name in ('bin', 'opt', 'etc', 'var', 'incoming'):
            (self.work / name).mkdir()
        for name, text in (('systemctl', SYSTEMCTL), ('install', INSTALL), ('runuser', RUNUSER), ('chown', '#!/bin/sh\n'), ('journalctl', '#!/bin/sh\n')):
            (self.work / 'bin' / name).write_text(text)
            (self.work / 'bin' / name).chmod(0o755)
        # A Python that makes its "virtual environment" from a link and installs nothing.
        python = self.work / 'bin' / 'fakepython'
        python.write_text(f'''#!/usr/bin/env bash
if [[ "$1 $2" == "-m venv" ]]; then mkdir -p "$3/bin"; cp "$0" "$3/bin/python"; exit 0; fi
if [[ "$1 $2" == "-m pip" ]]; then exit 0; fi
exec {sys.executable} "$@"
''')
        python.chmod(0o755)
        (self.work / 'bad').write_text('')
        (self.work / 'installer.conf').write_text(
            f'INSTALL_ROOT={self.work}/opt\nCONFIG_ROOT={self.work}/etc\nSTATE_ROOT={self.work}/var\nSTAGING_ROOT={self.staging}\n'
            f'PYTHON_BIN={python}\nSTABLE_SECONDS=0\nLOCK_WAIT_SECONDS=1\n')
        text = (CICD / 'linux/mina-app-install.sh').read_text(encoding='utf-8')
        self.assertEqual(text.count('[[ $EUID -eq 0 ]]'), 1)
        self.script = self.work / 'mina-app-install'
        self.script.write_text(text.replace('[[ $EUID -eq 0 ]]', 'true'), encoding='utf-8')
        self.env = {**os.environ, 'PATH': f"{self.work / 'bin'}:{os.environ['PATH']}", 'FAKE': str(self.work),
                    'MINA_INSTALLER_CONF': str(self.work / 'installer.conf')}

    def command(self, action, *args):
        return ['bash', str(self.script), action, '--app', 'orders', '--health-timeout', '3', *map(str, args)]

    def call(self, action, *args):
        result = subprocess.run(self.command(action, *args), capture_output=True, text=True, env=self.env, timeout=60)
        return result.returncode, result.stdout + result.stderr

    def install_args(self, version):
        archive = self.staging / f'{version}.pympkg'
        with zipfile.ZipFile(archive, 'w') as bundle:
            bundle.writestr('run.py', '')
            bundle.writestr('requirements.txt', '')
            bundle.writestr('application/main.py', f'# {version} \U0001F339')
        (self.staging / 'runtime.env').write_text("GREETING='\U0001F339 ❤️'\n", encoding='utf-8')
        return ('--release-id', version, '--archive', archive, '--sha256', hashlib.sha256(archive.read_bytes()).hexdigest(),
                '--runtime-env', self.staging / 'runtime.env', '--profile', 'dev')

    def install(self, version, good=True):
        with (self.work / 'bad').open('a') as stream:
            stream.write('' if good else version + '\n')
        return self.call('install', *self.install_args(version))

    def status(self):
        return re.search(r'current=(\S*) previous=(\S*)', self.call('status')[1]).groups()

    def test_install_upgrade_and_rollback(self):
        for version in ('1', '2'):
            code, output = self.install(version)
            self.assertEqual(code, 0, output)
        self.assertEqual(self.status(), ('2', '1'))
        self.assertIn("GREETING='\U0001F339 ❤️'", (self.work / 'etc/orders/current/runtime.env').read_text(encoding='utf-8'))
        code, output = self.call('rollback')
        self.assertEqual((code, self.status()), (0, ('1', '2')), output)

    def test_a_failed_deployment_keeps_the_way_back(self):
        """Afterwards a rollback used to "return" to the release that was running already, and end green."""
        self.install('1')
        self.install('2')
        code, output = self.install('3', good=False)
        self.assertEqual((code, self.status()), (3, ('2', '1')), output)
        code, output = self.call('rollback')
        self.assertEqual((code, self.status()), (0, ('1', '2')), output)

    def test_a_failed_upgrade_of_the_first_release_leaves_nothing_to_return_to(self):
        self.install('1')
        code, output = self.install('2', good=False)
        self.assertEqual((code, self.status()), (3, ('1', '')), output)
        code, output = self.call('rollback')
        self.assertEqual(code, 4, output)
        self.assertIn('no previous release', output)

    def test_two_changes_at_once_do_not_mix(self):
        self.install('1')
        (self.work / 'delay').write_text('5')
        first = subprocess.Popen(self.command('restart'), env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            time.sleep(1)
            code, output = self.install('2')
            self.assertEqual(code, 6, output)
            self.assertIn('nothing was changed', output)
            self.assertEqual(self.status()[0], '1')
        finally:
            first.wait(timeout=30)
        (self.work / 'delay').unlink()
        self.assertEqual(self.install('2')[0], 0)


class DeployOverSsh(scripts.ScriptCase):
    STATUS = ('status --app', 0, 'current=0.9.0-abc previous= service=active')

    def deploy(self, *rules, **changes):
        self.rules(*rules)
        return self.run_script('linux/deploy-linux.sh', self.dist, 'dev', **{'MINA_APPS': 'orders', **changes})

    def test_a_host_that_cannot_be_read_is_not_a_new_host(self):
        for rule in (('app02 sudo /usr/local/sbin/mina-app-install status', 255, ''), ('app02 sudo /usr/local/sbin/mina-app-install status', 0, 'sudo: no such command')):
            code, output = self.deploy(rule, self.STATUS)
            self.assertNotEqual(code, 0, output)
            self.assertIn('could not read what runs on app02', output)
            self.assertFalse(self.calls('app02:'), 'nothing may be copied')
            self.assertEqual(len(self.calls('app01 sudo /usr/local/sbin/mina-app-install rollback --app orders --to 0.9.0-abc')), 1)

    def test_names_that_the_host_refuses_are_known_before_copying(self):
        file = self.dist / 'orders' / 'deploy-dev.env'
        before = file.read_text()
        for name, value, message in (('MINA_APP', 'a' * 65, 'at most 64'), ('MINA_VERSION', '1' * 90, 'at most 80')):
            file.write_text(before + f'{name}={value}\n')
            code, output = self.deploy(self.STATUS, MINA_APPS='')
            self.assertNotEqual(code, 0, output)
            self.assertIn(message, output)
            self.assertFalse(self.calls('/orders/'), 'nothing of this application may be copied')
            file.write_text(before)

    def test_a_build_without_applications_is_not_green(self):
        for app in ('orders', 'billing'):
            shutil.rmtree(self.dist / app)
        code, output = self.deploy(self.STATUS, MINA_APPS='')
        self.assertNotEqual(code, 0, output)
        self.assertIn('no application to deploy', output)
        code, output = self.run_script('control-plane/deploy-control-plane.sh', self.dist, 'dev', MINA_CONTROL_PLANE_URL='http://127.0.0.1:9',
                                       MINA_CONTROL_PLANE_KEY='x')
        self.assertNotEqual(code, 0, output)
        self.assertIn('no application to deploy', output)

    def test_rollback_gives_up_on_a_dead_host_in_time(self):
        self.rules()
        self.run_script('linux/rollback-linux.sh', 'orders')
        self.assertEqual(len(self.calls('ConnectTimeout=15')), 2)


@unittest.skipUnless(yaml, 'PyYAML is required')
class Workflows(unittest.TestCase):
    def steps(self, name):
        document = yaml.safe_load((CICD / 'github-workflows' / name).read_text(encoding='utf-8'))
        return [step for job in document['jobs'].values() for step in job.get('steps') or []]

    def test_both_copies_are_the_same(self):
        for path in (CICD / 'github-workflows').glob('*.yml'):
            self.assertEqual(path.read_bytes(), (ROOT / '.github/workflows' / path.name).read_bytes(), path.name)
            self.assertNotIn(b'\r', path.read_bytes())

    def test_the_summaries_tell_the_result(self):
        for name in ('mina-apps-deploy-environment.yml', 'mina-apps-undeploy.yml'):
            step = next(step for step in self.steps(name) if step.get('name') == 'Summary')
            self.assertEqual((step['if'], step['env']['RESULT']), ('always()', '${{ job.status }}'), name)
            self.assertIn('$RESULT', step['run'])

    @unittest.skipUnless(LINUX, 'bash on Linux is required')
    def test_undeploy_takes_commas_and_no_wildcards(self):
        step = next(step for step in self.steps('mina-apps-undeploy.yml') if step.get('name') == 'Check the request')
        for apps, code in (('orders, billing', 0), ('orders billing', 0), ('*', 1), (' , ', 1), ('orders \U0001F339', 1), ('$(id)', 1)):
            result = subprocess.run(['bash', '-e', '-c', step['run']], cwd=ROOT, capture_output=True, text=True, env={
                **os.environ, 'CONFIRM': 'dev', 'MINA_ENV': 'dev', 'OVERRIDE': 'linux', 'MINA_UNDEPLOY_APPS': apps})
            self.assertEqual(result.returncode, code, (apps, result.stdout + result.stderr))
            self.assertNotIn('README', result.stdout)

    @unittest.skipUnless(LINUX, 'bash on Linux is required')
    def test_the_deploy_summary_names_the_source(self):
        step = next(step for step in self.steps('mina-apps-deploy-environment.yml') if step.get('name') == 'Summary')
        with tempfile.TemporaryDirectory() as folder:
            for run, expected in (('123', 'earlier run [123](https://github.example/a/b/actions/runs/123)'), ('', 'commit `0123456789ab`')):
                summary = Path(folder) / 'summary.md'
                summary.unlink(missing_ok=True)
                subprocess.run(['bash', '-e', '-c', step['run']], cwd=folder, capture_output=True, env={
                    **os.environ, 'MINA_ENV': 'qa', 'TARGET': 'linux', 'TEAM': '', 'RESULT': 'failure', 'FROM_RUN': run, 'MINA_DRY_RUN': 'false', 'MINA_APPS': '',
                    'GITHUB_SHA': '0123456789abcdef', 'GITHUB_SERVER_URL': 'https://github.example', 'GITHUB_REPOSITORY': 'a/b', 'GITHUB_STEP_SUMMARY': str(summary)})
                text = summary.read_text(encoding='utf-8')
                self.assertIn(expected, text)
                self.assertIn('qa (linux) - failure', text)


if __name__ == '__main__':
    unittest.main()
