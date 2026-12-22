"""Setup and lifecycle with an ordinary Linux account (scripts/linux/user_run.py)."""
import importlib.util
import io
import os
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

LINUX = Path(__file__).resolve().parents[1] / 'linux'
sys.path.insert(0, str(LINUX))
import control_plane_install as cpi  # noqa: E402
import user_run  # noqa: E402

spec = importlib.util.spec_from_file_location('mina_setup_user_run', LINUX / 'mina-setup.py')
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)
POSIX = os.name == 'posix'


class UserRunTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.home = user_run.Home(self.root / 'mina')

    def plan(self, *arguments, state=None):
        return user_run.control_plan(user_run.build_parser().parse_args(['control-plane', *arguments]), self.home, state or {})

    def software(self, digest='old'):
        (self.home.software / 'scripts/linux').mkdir(parents=True)
        self.home.receipt.write_text(digest, encoding='ascii')

    def test_bundle_carries_both_scripts_with_linux_line_endings(self):
        with redirect_stdout(io.StringIO()):
            setup.bundle(self.root / 'MinaLinuxSetup.zip')
        for name in user_run.WRAPPERS:
            text = (self.root / name).read_bytes()
            self.assertTrue(text.startswith(b'#!/usr/bin/env bash\n'))
            self.assertNotIn(b'\r', text)
        with zipfile.ZipFile(self.root / 'MinaLinuxSetup.zip') as archive:
            self.assertLessEqual({'user_run.py', 'software/scripts/linux/user_run.py', 'software/scripts/linux/mina-user-run.sh',
                                  'software/docs/LINUX_NO_SUDO.md'}, set(archive.namelist()))

    def test_nothing_uses_root_commands(self):
        for name in ('user_run.py', 'mina-user-run.sh'):
            code = '\n'.join(line for line in (LINUX / name).read_text(encoding='utf-8').splitlines() if not line.lstrip().startswith('#'))
            for word in ("'systemctl'", "'sudo'", 'useradd', '/etc/', '/opt/', '/var/'):
                self.assertNotIn(word, code)

    def test_defaults_stay_in_the_home_folder(self):
        plan = self.plan()
        self.assertEqual((plan['port'], plan['bind'], plan['tls_mode'], plan['user']), (9443, '0.0.0.0', 'self-signed', None))
        for key in ('data_dir', 'log_dir', 'config_dir'):
            self.assertIn(self.home.root, Path(plan[key]).parents)

    def test_options_are_remembered_and_checked(self):
        self.assertEqual(self.plan(state={'port': 9555, 'bind': '127.0.0.1', 'tls_mode': 'self-signed'})['port'], 9555)
        plain = self.plan('--no-tls', state={'port': 9555, 'bind': '0.0.0.0', 'tls_mode': 'self-signed'})
        self.assertEqual((plain['port'], plain['bind']), (9080, '127.0.0.1'))
        with self.assertRaisesRegex(ValueError, 'need root'):
            self.plan('--port', '443')
        with self.assertRaisesRegex(ValueError, 'together'):
            self.plan('--tls-cert', 'x.pem')

    def test_home_folder_itself_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'folder of its own'):
            user_run.Home(Path.home())

    def test_certificate_files_are_not_given_to_root(self):
        tls = self.home.config / 'tls'
        tls.mkdir(parents=True)
        for name in ('control-plane.crt', 'control-plane.key'):
            (tls / name).write_text('x')
        with mock.patch.object(cpi.shutil, 'chown') as chown, redirect_stdout(io.StringIO()):
            cpi.prepare_tls(self.plan(), {'tls_mode': 'self-signed'}, cpi.Runner())
        chown.assert_not_called()

    def test_a_different_bundle_waits_for_upgrade(self):
        self.software()
        bundle = self.root / 'MinaLinuxSetup.zip'
        bundle.write_bytes(b'new')
        context = {'from_bundle': True, 'entry': bundle, 'extract': mock.Mock(), 'normalize': mock.Mock()}
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertFalse(user_run.install_software(self.home, context))
        self.assertIn('upgrade', output.getvalue())
        context['extract'].assert_not_called()

    def test_failed_upgrade_restores_the_previous_software(self):
        self.software()
        self.home.run.mkdir(parents=True)
        bundle = self.root / 'MinaLinuxSetup.zip'
        bundle.write_bytes(b'new')
        context = {'from_bundle': True, 'entry': bundle, 'extract': mock.Mock(side_effect=ValueError('damaged')), 'normalize': mock.Mock()}
        with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, 'damaged'):
            user_run.install_software(self.home, context, upgrade=True)
        self.assertEqual(self.home.digest(), 'old')

    def test_data_plane_ini_lists_only_what_the_user_must_fill_in(self):
        self.software()
        (self.home.software / 'scripts/linux/mina-data-plane.ini').write_bytes((LINUX / 'mina-data-plane.ini').read_bytes())
        path = self.root / 'data-plane.ini'
        path.write_text(user_run.data_plane_template(self.home), encoding='utf-8')
        config = setup.read_config(path)
        self.assertEqual(setup.get(config, 'setup', 'install_root'), str(self.home.root))
        self.assertEqual(user_run.missing_values(setup, config), ['[control-plane] control_plane_url', '[data-plane] id',
                                                                  '[data-plane] namespace', '[data-plane] agent_key'])

    @unittest.skipUnless(POSIX, 'signals and process groups')
    def test_supervisor_restarts_after_a_crash_and_stops_on_request(self):
        marker, log = self.root / 'runs', self.root / 'logs/app.log'
        program = f"import time,pathlib; p=pathlib.Path({str(marker)!r}); n=len(p.read_text()) if p.exists() else 0; p.write_text('x'*(n+1)); time.sleep(1); raise SystemExit(3) if n == 0 else time.sleep(60)"
        script = (f"import sys,os,pathlib; sys.path.insert(0,{str(LINUX)!r}); import user_run; "
                  f"raise SystemExit(user_run.supervise([sys.executable,'-c',{program!r}],dict(os.environ),pathlib.Path({str(log)!r}),"
                  f"pathlib.Path({str(self.root / 'pid')!r}),lambda child:'ready',10))")
        process = subprocess.Popen([sys.executable, '-c', script], stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.kill)
        self.assertEqual(process.stdout.readline().strip(), 'ready')
        for _ in range(100):
            if marker.exists() and marker.read_text() == 'xx':
                break
            user_run.time.sleep(.1)
        self.assertEqual(marker.read_text(), 'xx')
        process.terminate()
        self.assertEqual(process.wait(15), 0)
        self.assertIn('restarting', log.read_text())
        process.stdout.close()

    @unittest.skipUnless(POSIX, 'signals and process groups')
    def test_a_program_that_fails_at_start_is_not_restarted(self):
        errors = io.StringIO()
        with redirect_stderr(errors), redirect_stdout(io.StringIO()):
            code = user_run.supervise([sys.executable, '-c', "print('bad setting'); raise SystemExit(2)"], dict(os.environ),
                                      self.root / 'app.log', self.root / 'pid', lambda child: child.wait() and 'x', 5)
        self.assertEqual(code, 1)
        self.assertIn('bad setting', errors.getvalue())


if __name__ == '__main__':
    unittest.main()
