"""r30: what the Linux installer does when something goes wrong in the middle of a change.

A full disk, a lost SSH connection, a killed installer, packages that cannot be installed, a service that
refuses to start. Uses the stand-ins of test_r26_cicd_linux (no rights needed).
"""
from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_r24_cicd_scripts as scripts  # noqa: E402  (as modules: their tests are not collected again)
import test_r26_cicd_linux as base  # noqa: E402

SYSTEMCTL = base.SYSTEMCTL.replace('  restart) ', '''  restart) echo "$current" >> "$FAKE/restarts"
    if grep -qx "$current" "$FAKE/refuse" 2>/dev/null; then exit 1; fi
    ''')


@unittest.skipUnless(base.LINUX, 'bash, sha256sum and flock on Linux are required')
class InstallerInterrupted(unittest.TestCase):
    command = base.Installer.command
    call = base.Installer.call
    install_args = base.Installer.install_args
    install = base.Installer.install
    status = base.Installer.status

    def setUp(self):
        base.Installer.setUp(self)
        self.shim('systemctl', SYSTEMCTL)

    def shim(self, name, text):
        path = self.work / 'bin' / name
        path.write_text(text)
        path.chmod(0o755)

    def config(self, text):
        (self.staging / 'runtime.env').write_text(text, encoding='utf-8')

    def reinstall(self, version, environment):
        args = self.install_args(version)
        self.config(environment)
        return args

    def test_a_short_health_timeout_does_not_condemn_a_healthy_release(self):
        conf = self.work / 'installer.conf'
        conf.write_text(conf.read_text().replace('STABLE_SECONDS=0', 'STABLE_SECONDS=4'))
        code, output = self.install('1')  # --health-timeout 3
        self.assertEqual((code, self.status()[0]), (0, '1'), output)

    def test_a_full_disk_at_the_switch_is_not_a_successful_deployment(self):
        self.install('1')
        self.shim('ln', '#!/bin/sh\necho "ln: No space left on device" >&2\nexit 1\n')
        code, output = self.install('2')
        self.assertNotEqual(code, 0, output)
        self.assertNotIn('healthy on release 2', output)
        self.assertEqual(self.status()[0], '1')
        self.assertEqual(os.readlink(self.work / 'etc/orders/current'), '1')
        self.assertIn('rolled back to 1', output)

    @unittest.skipUnless(os.path.exists('/dev/full'), '/dev/full is required')
    def test_a_full_disk_does_not_prevent_the_rollback(self):
        self.install('1')
        history = self.work / 'opt/orders/history.log'
        history.unlink()
        history.symlink_to('/dev/full')
        code, output = self.install('2', good=False)
        self.assertEqual((code, self.status()[0]), (3, '1'), output)

    @unittest.skipUnless(os.path.exists('/dev/full'), '/dev/full is required')
    def test_a_full_disk_does_not_empty_the_way_back(self):
        self.install('1')
        self.install('2')
        (self.work / 'opt/orders/previous.new').symlink_to('/dev/full')
        code, output = self.install('3')
        self.assertEqual((code, self.status()), (1, ('2', '1')), output)
        self.assertIn('was not changed', output)

    def test_a_lost_connection_does_not_stop_the_change_halfway(self):
        self.shim('runuser', '#!/usr/bin/env bash\nsleep 2\nshift 3\nexec "$@"\n')
        self.install('1')
        process = subprocess.Popen(self.command('install', *self.install_args('2')), env=self.env, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for line in process.stdout:
            if 'preflight' in line:
                break
        process.stdout.close()  # nobody reads any more
        process.wait(timeout=60)
        self.assertEqual(self.status(), ('2', '1'))
        self.assertIn('deploy 2', (self.work / 'opt/orders/history.log').read_text())

    def test_a_configuration_that_was_never_activated_is_not_reported_as_running(self):
        self.install('1')
        (self.work / 'delay').write_text('30')
        process = subprocess.Popen(self.command('install', *self.reinstall('1', 'A=new\n')), env=self.env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        for _ in range(100):
            if (self.work / 'restarts').read_text().split() == ['1', '1']:
                break
            time.sleep(0.1)
        os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=10)
        (self.work / 'delay').unlink()
        code, output = self.call('install', *self.reinstall('1', 'A=new\n'))
        self.assertEqual(code, 0, output)
        self.assertNotIn('nothing to do', output)
        self.assertEqual((self.work / 'restarts').read_text().split(), ['1', '1', '1'])
        self.assertFalse((self.work / 'etc/orders/1.bak').exists())
        self.assertIn('nothing to do', self.call('install', *self.reinstall('1', 'A=new\n'))[1])

    def test_a_failed_new_configuration_of_an_earlier_release_is_undone(self):
        """The rejected configuration stayed (a later rollback to that release used it), and so did a copy of its secrets."""
        self.call('install', *self.reinstall('1', 'A=1\n'))
        self.call('install', *self.reinstall('2', 'A=2\n'))
        with (self.work / 'bad').open('a') as stream:
            stream.write('1\n')
        code, output = self.call('install', *self.reinstall('1', 'A=broken\n'))
        self.assertEqual((code, self.status()[0]), (3, '2'), output)
        self.assertIn('A=1\n', (self.work / 'etc/orders/1/runtime.env').read_text())
        self.assertEqual(sorted(path.name for path in (self.work / 'etc/orders').iterdir()), ['1', '2', 'current'])

    def test_a_release_that_could_not_be_unpacked_is_removed(self):
        self.install('1')
        python = self.work / 'bin/fakepython'
        text = python.read_text()
        python.write_text(text.replace('"-m pip" ]]; then exit 0', '"-m pip" ]]; then exit 1'))
        code, output = self.install('2')
        self.assertEqual(code, 1, output)
        python.write_text(text)
        self.assertEqual(self.call('list')[1].split(), ['1'])
        self.assertEqual(self.install('2')[0], 0)

    def test_a_failed_preflight_leaves_no_secrets(self):
        self.install('1')
        self.shim('runuser', '#!/bin/sh\nexit 1\n')
        (self.staging / 'secrets.json').write_text('{}')
        code, output = self.call('install', *self.install_args('2'), '--secrets', self.staging / 'secrets.json')
        self.assertEqual(code, 2, output)
        self.assertFalse((self.work / 'etc/orders/2.new').exists())
        self.assertFalse((self.staging / 'secrets.json').exists())

    def test_the_way_back_survives_a_rollback_that_does_not_start(self):
        for version in ('1', '2', '3'):
            self.install(version)
        (self.work / 'refuse').write_text('1\n')
        code, output = self.call('rollback', '--to', '1')
        self.assertEqual((code, self.status()), (4, ('1', '3')), output)
        code, output = self.call('rollback')
        self.assertEqual((code, self.status()[0]), (0, '3'), output)


class ServiceUnit(unittest.TestCase):
    def test_a_stop_reaches_only_the_engine_and_outlasts_its_grace_period(self):
        """A Java bridge got the signal too and ended at once: the jobs using it failed."""
        data = (base.CICD / 'linux/mina-app@.service').read_bytes()
        self.assertNotIn(b'\r', data)
        settings = dict(re.findall(r'^(\w+)=(.*)$', data.decode(), re.MULTILINE))
        self.assertEqual(settings['KillMode'], 'mixed')
        self.assertGreater(int(settings['TimeoutStopSec']), 300)


class DeployConnectionLost(scripts.ScriptCase):
    def test_a_lost_connection_does_not_claim_a_restored_release(self):
        self.rules(('mina-app-install install', 255, ''), ('status --app', 0, 'current=0.9.0-abc previous= service=active'))
        code, output = self.run_script('linux/deploy-linux.sh', self.dist, 'dev', MINA_APPS='orders')
        self.assertNotEqual(code, 0, output)
        self.assertIn('the connection to app01 was lost', output)
        self.assertNotIn('kept or restored', output)


if __name__ == '__main__':
    unittest.main()
