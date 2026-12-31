"""The pipeline's shell scripts with stand-ins for kubectl, docker, ssh, scp and systemctl.

Every stand-in writes its call to a log and fails when the test asks for it, so these tests
show what happens when a step goes wrong. They need bash and sha256sum (Linux).
"""
from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CICD = ROOT / 'CICD'
sys.path.insert(0, str(ROOT / 'backend'))

from app import cicd_export  # noqa: E402

LINUX = os.name == 'posix' and all(map(shutil.which, ('bash', 'sha256sum', 'python3')))
STUB = '''#!/usr/bin/env python3
import os, pathlib, sys
name, args = pathlib.Path(sys.argv[0]).name, sys.argv[1:]
text = " ".join([name, *args])
folder = pathlib.Path(os.environ["STUB_DIR"])
with open(folder / "calls.log", "a") as log:
    log.write(text.replace("\\n", " ") + "\\n")
for line in (folder / "rules").read_text().splitlines():
    part, code, output = line.split("\\t")
    if part in text:
        if output:
            print(output.replace("\\\\n", "\\n"))
        sys.exit(int(code))
'''


@unittest.skipUnless(LINUX, 'bash and sha256sum on Linux are required')
class ScriptCase(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix='mina-scripts-'))
        self.addCleanup(shutil.rmtree, self.work, True)
        self.bin, self.temp = self.work / 'bin', self.work / 'tmp'
        for folder in (self.bin, self.temp):
            folder.mkdir()
        for name in ('kubectl', 'docker', 'ssh', 'scp', 'sudo'):
            (self.bin / name).write_text(STUB)
            (self.bin / name).chmod(0o755)
        (self.work / 'key').write_text('x')
        self.rules()
        self.dist = self.work / 'dist'
        for app in ('orders', 'billing'):
            self.release(app)
        (self.dist / 'releases.json').write_text('{"releases": []}')

    def release(self, app):
        folder = self.dist / app
        folder.mkdir(parents=True)
        archive = f'{app}-1.0.0.pympkg'
        (folder / archive).write_bytes(app.encode())
        digest = hashlib.sha256(app.encode()).hexdigest()
        (folder / f'{archive}.sha256').write_text(f'{digest}  {archive}\n')
        record = {'app': app, 'k8sName': app, 'version': '1.0.0', 'archive': archive, 'sha256': digest}
        (folder / 'release.json').write_text(json.dumps(record))
        (folder / 'runtime-dev.env').write_text('MINA_ENVIRONMENT=dev\n')
        config = {'name': 'dev', 'profile': 'dev', 'deploy': {'target': 'kubernetes', 'kubernetes': {'namespace': 'mina-dev', 'overlay': 'dev'}}}
        (folder / 'deploy-dev.env').write_text(cicd_export.deploy_env(config, {}, record))
        return f'1.0.0-{digest[:12]}'

    def rules(self, *rows):
        """(part of the command, exit code, output); the first match wins, everything else succeeds silently."""
        (self.work / 'rules').write_text(''.join(f'{part}\t{code}\t{output}\n' for part, code, output in rows))
        (self.work / 'calls.log').write_text('')

    def calls(self, word=''):
        return [line for line in (self.work / 'calls.log').read_text().splitlines() if word in line]

    def run_script(self, script, *args, **changes):
        clean = {key: value for key, value in os.environ.items() if not key.startswith(('MINA_', 'GITHUB_'))}
        env = {**clean, 'PATH': f'{self.bin}:{os.environ["PATH"]}', 'STUB_DIR': str(self.work), 'TMPDIR': str(self.temp),
               'MINA_IMAGE_REPOSITORY': 'registry.example/mina', 'MINA_LINUX_HOSTS': 'app01, app02', 'MINA_SSH_KEY_FILE': str(self.work / 'key'),
               'MINA_SSH_KNOWN_HOSTS_FILE': str(self.work / 'key'), 'MINA_PYTHON': sys.executable, **changes}
        result = subprocess.run(['bash', str(CICD / script), *map(str, args)], capture_output=True, text=True, timeout=60, env=env, stdin=subprocess.DEVNULL)
        return result.returncode, result.stdout + result.stderr


class DeployToKubernetes(ScriptCase):
    GOOD = (('docker manifest', 1, ''), ('docker inspect', 0, 'registry.example/mina/orders@sha256:' + 'a' * 64))

    def deploy(self, *rules, **changes):
        self.rules(*rules, *self.GOOD)
        return self.run_script('kubernetes/deploy-k8s.sh', self.dist, 'dev', **{'MINA_APPS': 'orders', **changes})

    def test_a_good_deployment(self):
        code, output = self.deploy()
        self.assertEqual(code, 0, output)
        self.assertIn('OK orders', output)
        self.assertEqual(len(self.calls('kubectl apply -k')), 1)
        self.assertFalse(self.calls('billing'))

    def test_a_failed_image_never_reaches_the_cluster(self):
        for rule in (('docker build', 1, ''), ('docker push', 1, 'denied'), ('docker inspect', 0, '')):
            code, output = self.deploy(rule)
            self.assertNotEqual(code, 0, (rule, output))
            self.assertIn('nothing was applied', output)
            self.assertFalse(self.calls('kubectl apply'), rule)

    def test_refused_manifests_are_not_a_success(self):
        """The old rollout is still healthy, so waiting for it used to end green."""
        code, output = self.deploy(('kubectl apply', 1, 'forbidden'))
        self.assertNotEqual(code, 0, output)
        self.assertIn('the cluster refused', output)
        self.assertNotIn('OK orders', output)
        self.assertFalse(self.calls('rollout'))

    def test_a_failed_rollout_goes_back(self):
        for revision, expected in (('4', 'rollout undo'), ('1', '--replicas 0'), ('', '--replicas 0')):
            code, output = self.deploy(('rollout status', 1, ''), ('jsonpath=', 0, revision))
            self.assertNotEqual(code, 0, output)
            self.assertEqual(len(self.calls(expected)), 1, (revision, output))

    def test_no_secret_stays_in_the_temporary_folder(self):
        secrets = self.work / 'secrets'
        secrets.mkdir()
        (secrets / 'orders.json').write_text('{"A": "b"}')
        for rule in (('none', 0, ''), ('kubectl apply', 1, ''), ('get namespace', 1, '')):
            self.deploy(rule, MINA_SECRETS_DIR=str(secrets))
            self.assertEqual(list(self.temp.iterdir()), [], rule)

    def test_a_misspelled_app_is_an_error(self):
        for script in ('kubernetes/deploy-k8s.sh', 'linux/deploy-linux.sh', 'control-plane/deploy-control-plane.sh'):
            code, output = self.run_script(script, self.dist, 'dev', MINA_APPS='ordres', MINA_CONTROL_PLANE_URL='http://127.0.0.1:9',
                                           MINA_CONTROL_PLANE_KEY='x' * 20)
            self.assertNotEqual(code, 0, (script, output))
            self.assertIn("'ordres' in MINA_APPS is not an application of this build; it has: billing orders", output)
        code, output = self.deploy(MINA_APPS='orders,\nbilling')
        self.assertEqual((code, len(self.calls('kubectl apply'))), (0, 2), output)


class DeployToLinux(ScriptCase):
    def deploy(self, *rules, **changes):
        self.rules(*rules)
        return self.run_script('linux/deploy-linux.sh', self.dist, 'dev', **{'MINA_APPS': 'orders', **changes})

    def rules(self, *rows):  # the installer always answers status; a silent host counts as one that cannot be read
        super().rules(*rows, ('status --app', 0, 'current= previous= service=inactive'))

    def test_both_hosts_get_the_release(self):
        code, output = self.deploy()
        self.assertEqual(code, 0, output)
        self.assertEqual((len(self.calls('mina-app-install install')), len(self.calls('scp '))), (2, 4))

    def test_a_failed_copy_says_so_and_installs_nothing(self):
        code, output = self.deploy(('scp ', 1, ''))
        self.assertNotEqual(code, 0)
        self.assertIn('could not copy orders to app01', output)
        self.assertFalse(self.calls('mina-app-install install'))

    def test_a_failure_returns_the_first_host_to_what_it_ran(self):
        code, output = self.deploy(('app02 sudo /usr/local/sbin/mina-app-install install', 3, ''), ('status --app', 0, 'current=0.9.0-abc previous=0.8.0-def service=active'))
        self.assertNotEqual(code, 0, output)
        rollback = self.calls('rollback')
        self.assertEqual(len(rollback), 1, output)
        self.assertIn('app01', rollback[0])
        self.assertIn('--to 0.9.0-abc', rollback[0])

    def test_a_host_that_already_ran_the_release_is_left_alone(self):
        """It used to be rolled back to an older release although this run had not changed it."""
        release = f'1.0.0-{hashlib.sha256(b"orders").hexdigest()[:12]}'
        code, output = self.deploy(('app02 sudo /usr/local/sbin/mina-app-install install', 3, ''), ('status --app', 0, f'current={release} previous=0.8.0-def'))
        self.assertNotEqual(code, 0, output)
        self.assertEqual(self.calls('rollback'), [])

    def test_a_new_host_has_nothing_to_go_back_to(self):
        code, output = self.deploy(('app02 sudo /usr/local/sbin/mina-app-install install', 3, ''), ('status --app', 0, 'current= previous='))
        self.assertNotEqual(code, 0)
        self.assertEqual(self.calls('rollback'), [])
        self.assertIn('was new on app01', output)


class OperateOnLinuxHosts(ScriptCase):
    def operate(self, *args, rules=(), **changes):
        self.rules(*rules)
        return self.run_script('linux/app-linux.sh', *args, **changes)

    def test_each_operation_reaches_every_host(self):
        for operation, wanted in (('status', 'status --app orders'), ('start', 'start --app orders --health-timeout 60'), ('stop', 'stop --app orders'),
                                  ('restart', 'restart --app orders'), ('logs', 'logs --app orders --lines 200'), ('list', 'list --app orders'),
                                  ('rollback', 'rollback --app orders'), ('undeploy', 'remove --app orders')):
            code, output = self.operate(operation, 'orders')
            self.assertEqual((code, len(self.calls(wanted))), (0, 2), (operation, output))

    def test_a_failed_restart_does_not_reach_the_next_host_and_a_stop_does(self):
        code, output = self.operate('restart', 'orders', rules=[('app01', 3, '')])
        self.assertEqual((code, len(self.calls())), (1, 1), output)
        self.assertIn('app02: not attempted', output)
        code, output = self.operate('stop', 'orders', rules=[('app01', 5, '')])
        self.assertEqual((code, len(self.calls())), (1, 2), output)

    def test_values_are_quoted_for_the_remote_shell(self):
        self.operate('restart', 'orders', MINA_HEALTH_URL='http://127.0.0.1/a;reboot')
        remote = shlex.split(self.calls()[0].split('app01 ', 1)[1])
        self.assertEqual(remote[-1], 'http://127.0.0.1/a;reboot')
        for args, changes in ((('stop', 'a;b'), {}), (('rollback', 'orders'), {'MINA_RELEASE_ID': '$(x)'}), (('logs', 'orders'), {'MINA_LOG_LINES': '1;x'}),
                              (('format', 'orders'), {}), (('stop', 'orders'), {'MINA_LINUX_HOSTS': ' , '})):
            code, output = self.operate(*args, **changes)
            self.assertEqual((code, self.calls()), (1, []), output)

    def test_logs_cannot_give_the_runner_commands(self):
        code, output = self.operate('logs', 'orders', rules=[('logs', 0, '::error::x\\n##[group]y')])
        self.assertEqual(code, 0, output)
        self.assertNotIn('\n::', output)
        self.assertNotIn('##[', output)

    def test_a_dry_run_changes_nothing(self):
        for operation in ('start', 'stop', 'restart', 'rollback', 'undeploy'):
            self.assertEqual(self.operate(operation, 'orders', MINA_DRY_RUN='true')[0], 0)
            self.assertEqual(self.calls(), [], operation)


class OperateOnKubernetes(ScriptCase):
    def operate(self, operation, rules=(), **changes):
        self.rules(*rules)
        return self.run_script('kubernetes/app-k8s.sh', operation, 'mina-dev', 'orders', **changes)

    def test_stop_remembers_the_number_of_pods_for_start(self):
        code, output = self.operate('stop', [('jsonpath={.spec.replicas}', 0, '3')])
        self.assertEqual((code, len(self.calls('replicas-before-stop=3')), len(self.calls('--replicas 0'))), (0, 1, 1), output)
        code, output = self.operate('start', [('jsonpath={.spec.replicas}', 0, '0'), ('jsonpath={.metadata', 0, '3')])
        self.assertEqual((code, len(self.calls('--replicas 3'))), (0, 1), output)
        code, output = self.operate('start', [('jsonpath={.spec.replicas}', 0, '0')], MINA_DEFAULT_REPLICAS='2')
        self.assertEqual((code, len(self.calls('--replicas 2'))), (0, 1), output)
        code, output = self.operate('start', [('jsonpath={.spec.replicas}', 0, '2')])
        self.assertEqual((code, self.calls(' scale ')), (0, []), output)

    def test_scale_restart_and_rollback(self):
        running = [('jsonpath={.spec.replicas}', 0, '1')]
        self.assertEqual(self.operate('scale', running, MINA_INSTANCES='4')[0], 0)
        self.assertEqual(len(self.calls('--replicas 4')), 1)
        for value in ('', '0', 'x', '4;x'):
            code, _ = self.operate('scale', running, MINA_INSTANCES=value)
            self.assertEqual((code, self.calls(' scale ')), (1, []), value)
        self.assertEqual((self.operate('restart', running)[0], len(self.calls('rollout restart'))), (0, 1))
        self.assertEqual((self.operate('rollback', running, MINA_REVISION='7')[0], len(self.calls('--to-revision 7'))), (0, 1))
        code, output = self.operate('restart', [('jsonpath={.spec.replicas}', 0, '0')])
        self.assertEqual((code, self.calls('rollout restart')), (1, []), output)

    def test_a_restart_that_does_not_become_ready_fails(self):
        self.assertNotEqual(self.operate('restart', [('jsonpath={.spec.replicas}', 0, '1'), ('rollout status', 1, '')])[0], 0)

    def test_undeploy_is_limited_to_the_application(self):
        code, output = self.operate('undeploy')
        self.assertEqual(code, 0, output)
        self.assertIn('-l mina.io/app=orders', self.calls(' delete ')[0])

    def test_an_app_that_is_not_there(self):
        code, output = self.operate('stop', [('get deployment/orders-mina -o name', 1, '')])
        self.assertEqual((code, self.calls(' scale ')), (1, []))
        self.assertIn('not deployed in mina-dev', output)


class OperateScript(ScriptCase):
    """CICD/scripts/operate.sh, the entry of the workflow."""

    def operate(self, target, operation, **changes):
        self.rules(('jsonpath={.spec.replicas}', 0, '1'))
        return self.run_script('scripts/operate.sh', **{'MINA_ENV': 'dev', 'MINA_OPERATION': operation, 'MINA_OPERATE_APPS': 'orders, billing',
                                                       'MINA_DEPLOY_TARGET': target, **changes})

    def test_linux_and_kubernetes(self):
        summary = self.work / 'summary.md'
        code, output = self.operate('linux', 'restart', GITHUB_STEP_SUMMARY=str(summary))
        self.assertEqual((code, len(self.calls('mina-app-install restart'))), (0, 4), output)
        self.assertIn('| orders | ok |\n| billing | ok |', summary.read_text())
        code, output = self.operate('kubernetes', 'scale', MINA_OPERATE_OPTIONS='instances=2')
        self.assertEqual((code, len(self.calls('--replicas 2'))), (0, 2), output)

    def test_wrong_requests_change_nothing(self):
        for target, operation, changes, message in (
                ('linux', 'scale', {}, 'not available on Linux'), ('kubernetes', 'pause', {}, 'control-plane target only'),
                ('linux', 'undeploy', {}, "confirm must be 'dev'"), ('kubernetes', 'undeploy', {'MINA_OPERATE_CONFIRM': 'prod'}, "confirm must be 'dev'"),
                ('linux', 'stop', {'MINA_OPERATE_APPS': 'all'}, 'name the applications'), ('linux', 'stop', {'MINA_OPERATE_APPS': ''}, 'at least one'),
                ('linux', 'stop', {'MINA_OPERATE_OPTIONS': 'instances=2'}, "no option 'instances'"), ('nowhere', 'stop', {}, 'unknown deploy target'),
                ('linux', 'stop', {'MINA_ENV': 'moon'}, 'moon')):
            code, output = self.operate(target, operation, **changes)
            self.assertNotEqual(code, 0, (operation, output))
            self.assertIn(message, output)
            self.assertEqual(self.calls(), [], operation)

    def test_one_failed_app_makes_the_job_red(self):
        self.rules(('mina-app-install stop --app orders', 5, ''))
        code, _ = self.run_script('scripts/operate.sh', MINA_ENV='dev', MINA_OPERATION='stop', MINA_OPERATE_APPS='orders billing', MINA_DEPLOY_TARGET='linux')
        self.assertEqual((code, len(self.calls('--app billing'))), (1, 2))


class ExporterOptions(unittest.TestCase):
    def test_a_build_suffix_gives_every_build_its_own_version(self):
        document = {'packaging': {'version': '1.4.0'}}
        self.assertEqual(cicd_export.suffixed_version(document, None, 'build.57'), '1.4.0-build.57')
        self.assertEqual(cicd_export.suffixed_version(document, '2.0', 'build.57'), '2.0-build.57')
        self.assertEqual(cicd_export.suffixed_version({}, None, 'build.1'), '1.0.0-build.1')
        self.assertIsNone(cicd_export.suffixed_version(document, None, None))

    def test_selected_apps(self):
        releases = [{'app': 'orders'}, {'app': 'billing'}]
        self.assertEqual(cicd_export.select_releases(releases, ' billing,orders '), releases)
        self.assertEqual(cicd_export.select_releases(releases, 'billing'), releases[1:])
        for empty in (None, '', ' , '):
            self.assertEqual(cicd_export.select_releases(releases, empty), releases)
        with self.assertRaisesRegex(cicd_export.CicdError, 'Not in this build: ordres. It has: billing, orders'):
            cicd_export.select_releases(releases, 'orders ordres')


if __name__ == '__main__':
    unittest.main()
