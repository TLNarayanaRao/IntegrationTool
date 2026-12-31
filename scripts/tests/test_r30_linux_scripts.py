"""Linux scripts without root: full disk, closed terminal and stop signals (round 30)."""
import errno
import io
import os
from pathlib import Path
import runpy
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
import zipfile

LINUX = Path(__file__).resolve().parents[1] / 'linux'
sys.path.insert(0, str(LINUX))
import user_run  # noqa: E402

POSIX = os.name == 'posix'


class BrokenOutput(io.StringIO):
    def write(self, _text):
        raise OSError(errno.ENOSPC, 'No space left on device')


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.log = self.root / 'app.log'

    def test_a_full_disk_keeps_the_older_log_copies_and_the_supervisor(self):
        self.log.write_bytes(b'x' * 20)
        for number in range(1, 6):
            self.log.with_name(f'app.log.{number}').write_text(str(number))
        with mock.patch.object(user_run, 'LOG_LIMIT_BYTES', 10), mock.patch('sys.stdout', BrokenOutput()), \
                mock.patch.object(user_run.shutil, 'copyfile', side_effect=OSError(errno.ENOSPC, 'full')):
            for _ in range(3):
                user_run.rotate(self.log)
        self.assertEqual([self.log.with_name(f'app.log.{number}').read_text() for number in range(1, 6)], list('12345'))
        self.assertEqual(self.log.stat().st_size, 20)

    def test_rotation_keeps_five_copies_and_no_temporary_file(self):
        with mock.patch.object(user_run, 'LOG_LIMIT_BYTES', 1):
            for number in range(8):
                self.log.write_text(f'run {number}')
                user_run.rotate(self.log)
        self.assertEqual([self.log.with_name(f'app.log.{number}').read_text() for number in range(1, 6)],
                         [f'run {number}' for number in (7, 6, 5, 4, 3)])
        self.assertEqual(len(list(self.root.iterdir())), 6)

    def test_an_unwritable_pid_file_is_reported_not_raised(self):
        self.assertFalse(user_run.write_pid(self.root / 'missing/app.pid', 5))
        self.assertTrue(user_run.write_pid(self.root / 'app.pid', 5))

    def test_upgrade_refuses_while_a_program_without_supervisor_runs(self):
        home = user_run.Home(self.root / 'mina')
        for folder in (home.software, home.run, home.root / 'agent/one'):
            folder.mkdir(parents=True)
        home.receipt.write_text('old')
        bundle = self.root / 'MinaLinuxSetup.zip'
        bundle.write_bytes(b'new')
        context = {'entry': bundle, 'from_bundle': True, 'extract': mock.Mock(), 'normalize': mock.Mock()}
        for name in ('control-plane.pid', 'agent.pid'):
            with mock.patch.object(user_run, 'alive', side_effect=lambda path, *_: 77 if Path(path).name == name else None):
                (home.root / 'agent/one/agent.pid').write_text('77')
                with self.assertRaisesRegex(ValueError, 'PID 77'):
                    user_run.install_software(home, context, upgrade=True)
        context['extract'].assert_not_called()
        self.assertTrue(home.receipt.is_file())


class StandaloneAgentTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        ini = self.root / 'agent.ini'
        ini.write_text('[control-plane]\n[data-plane]\nid=qa\nagent_key=mina-agent_x\n', encoding='utf-8')
        with mock.patch.dict(os.environ, {'MINA_CONFIG_FILE': str(ini), 'MINA_INSTALL_ROOT': str(self.root), 'MINA_AGENT_ROOT': str(self.root / 'state')}):
            self.ns = runpy.run_path(str(LINUX / 'remote-data-plane-agent.py'))['reconcile'].__globals__
        self.ns['json_call'] = mock.Mock()
        self.stopped = []
        self.item = {'id': 'dep-1', 'desiredInstances': 1, 'environment': 'qa', 'packageRevision': 'r2'}

    def package(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as archive:
            archive.writestr('application/main.py', 'print(1)')
        return data.getvalue()

    def start(self, blob, **patches):
        self.ns.update(package_update=lambda _item: blob, stop=lambda *_: self.stopped.append(1), _start_instances=mock.Mock(), **patches)
        self.ns['start'](self.item)

    def test_a_full_disk_while_unpacking_keeps_the_running_version(self):
        with self.assertRaises(OSError):
            self.start(b'x', safe_zip_extract=mock.Mock(side_effect=OSError(errno.ENOSPC, 'full')))
        self.assertEqual(self.stopped, [])

    def test_a_damaged_package_still_stops_and_fails(self):
        with self.assertRaises(zipfile.BadZipFile):
            self.start(b'not a zip')
        self.assertEqual(self.stopped, [1])

    def test_a_good_package_replaces_the_old_one(self):
        old = self.ns['APP_ROOT'] / 'dep-1'
        old.mkdir(parents=True)
        (old / 'old.txt').write_text('old')
        self.start(self.package())
        self.assertTrue((old / 'application/main.py').is_file())
        self.assertFalse((old / 'old.txt').exists())
        self.assertEqual((self.ns['APP_ROOT'] / '.dep-1.package-revision').read_text(), 'r2')

    @unittest.skipUnless(POSIX, 'process groups')
    def test_a_stopping_worker_keeps_its_helper_until_it_has_finished(self):
        out = self.root / 'result'
        script = ("import signal,subprocess,sys,time\n"
                  "helper=subprocess.Popen(['sleep','1.5'])\n"
                  "left=subprocess.Popen(['sleep','60'])\n"
                  "stop=[]\nsignal.signal(signal.SIGTERM,lambda *_:stop.append(1))\n"
                  "open(sys.argv[1]+'.ready','w').write(str(left.pid))\n"
                  "code=helper.wait()\n"
                  "open(sys.argv[1],'w').write(f'{code} {len(stop)}')\n")
        worker = subprocess.Popen([sys.executable, '-c', script, str(out)], start_new_session=True)
        ready = Path(str(out) + '.ready')
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not (ready.exists() and ready.read_text()):
            time.sleep(.05)
        self.ns['workers']['dep-1'] = {'processes': [worker], 'grace': 10}
        self.ns['stop_many']({'dep-1': False})
        self.assertEqual(out.read_text(), '0 1')  # the helper ended normally, after the stop request
        with self.assertRaises(OSError):
            for _ in range(40):
                os.killpg(worker.pid, 0)
                time.sleep(.1)

    @unittest.skipUnless(POSIX, 'signals')
    def test_a_stop_signal_during_a_start_waits_until_the_worker_is_listed(self):
        self.assertEqual(self.ns['launch'], {'active': False, 'signal': None})
        seen = []
        previous = signal.signal(signal.SIGTERM, lambda *_: seen.append(len(self.ns['workers']['dep-1']['processes'])))
        self.addCleanup(signal.signal, signal.SIGTERM, previous)
        self.ns['launch']['signal'] = signal.SIGTERM  # what the agent's handler records during the start
        with mock.patch('subprocess.Popen', return_value=mock.Mock(pid=2 ** 22 + 5)):
            self.ns['_start_instances']({**self.item, 'packageRevision': None})
        self.assertEqual(seen, [1])


if __name__ == '__main__':
    unittest.main()
