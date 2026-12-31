"""Every deployment path installs the versions an archive was built with (its constraints.txt)."""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_r26_cicd_exporter as exporter  # noqa: E402  (as modules: their tests are not collected again)
import test_r26_cicd_linux as linux  # noqa: E402

cicd_export = exporter.cicd_export


class VerifyInstall(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix='mina-pins-'))
        self.addCleanup(shutil.rmtree, self.work, True)

    def installed(self, *archives):
        """The pip calls for archives given as (requirements, constraints or None), with the files they name."""
        releases = []
        for number, (requirements, constraints) in enumerate(archives):
            folder = self.work / f'app{number}'
            folder.mkdir(exist_ok=True)
            with zipfile.ZipFile(folder / 'a.pympkg', 'w') as bundle:
                bundle.writestr('requirements.txt', requirements)
                if constraints is not None:
                    bundle.writestr('constraints.txt', constraints)
            releases.append({'app': f'app{number}', 'archive': 'a.pympkg'})
        calls = []

        def run(command, what, timeout, **options):
            if 'pip' in command:
                calls.append({option: Path(command[command.index(option) + 1]).read_text() for option in ('-r', '-c') if option in command})
            return subprocess.CompletedProcess(command, 0, '', '')
        with mock.patch.object(cicd_export, '_run', run), mock.patch.object(cicd_export, 'verify_checksums', return_value=releases):
            cicd_export.prepare_venv(self.work, self.work / 'venv')
        return calls

    def test_the_exact_versions_are_used(self):
        self.assertEqual(self.installed(('lxml>=5', 'lxml==5.4.0')), [{'-r': 'lxml>=5', '-c': 'lxml==5.4.0'}])

    def test_an_archive_of_an_older_version_still_installs(self):
        self.assertEqual(self.installed(('lxml>=5', None)), [{'-r': 'lxml>=5'}])

    def test_other_versions_are_another_installation(self):
        self.assertEqual(len(self.installed(('# one\nlxml>=5', 'lxml==5.4.0'), ('# two\nlxml>=5', '# x\nlxml==5.4.0'), ('lxml>=5', 'lxml==5.4.1'))), 2)


class ExportedArchive(exporter.ExporterCase):
    def test_every_required_package_has_an_exact_version(self):
        self.assertEqual(self.export(self.project(packaging={'artifact_name': 'orders', 'version': '1.0.0'}))[0], 0)
        with zipfile.ZipFile(next(self.dist.glob('orders/*.pympkg'))) as bundle:
            pins = bundle.read('constraints.txt').decode().splitlines()
            needed = bundle.read('requirements.txt').decode().splitlines()
        pinned = {line.split('==')[0] for line in pins if '==' in line and not line.startswith('#')}
        names = {re.match(r'[A-Za-z0-9._-]+', line)[0].lower().replace('_', '-') for line in needed if line.strip() and not line.startswith('#')}
        self.assertTrue(names)
        self.assertEqual(names - pinned, set())


class LinuxInstaller(linux.Installer):
    """The installer as test_r26 runs it, with a pip that records its arguments."""

    def setUp(self):
        super().setUp()
        python = self.work / 'bin' / 'fakepython'
        python.write_text(python.read_text().replace('if [[ "$1 $2" == "-m pip" ]]; then exit 0; fi',
                                                     'if [[ "$1 $2" == "-m pip" ]]; then echo "$@" >> "$FAKE/pip.log"; exit "$(cat "$FAKE/pip.code" 2>/dev/null || echo 0)"; fi'))

    def with_pins(self, version):
        args = list(self.install_args(version))
        with zipfile.ZipFile(args[3], 'a') as bundle:
            bundle.writestr('constraints.txt', 'lxml==5.4.0\n')
        args[5] = hashlib.sha256(Path(args[3]).read_bytes()).hexdigest()
        return args

    def test_the_exact_versions_are_used(self):
        code, output = self.call('install', *self.with_pins('1'))
        self.assertEqual(code, 0, output)
        release = f'{self.work}/opt/orders/releases/1'
        self.assertIn(f'-r {release}/requirements.txt -c {release}/constraints.txt', (self.work / 'pip.log').read_text())
        self.assertEqual(self.install('2')[0], 0)  # an archive of an older version, without the file
        self.assertNotIn('-c ', (self.work / 'pip.log').read_text().splitlines()[1])

    def test_packages_that_cannot_be_installed_are_explained(self):
        self.assertEqual(self.install('1')[0], 0)
        (self.work / 'pip.code').write_text('1')
        code, output = self.call('install', *self.with_pins('2'))
        self.assertEqual((code, self.status()[0]), (1, '1'), output)
        self.assertIn('the packages of orders 2 could not be installed; the running release was not changed', output)
        (self.work / 'pip.code').unlink()
        self.assertEqual(self.call('install', *self.with_pins('2'))[0], 0)  # the half-made release is not reused


for _name in dir(linux.Installer):  # only the new tests run here
    if _name.startswith('test_'):
        setattr(LinuxInstaller, _name, None)


class KubernetesImage(unittest.TestCase):
    TEXT = (linux.CICD / 'kubernetes/Dockerfile').read_text(encoding='utf-8')

    @unittest.skipUnless(linux.LINUX, 'a Linux shell is required')
    def test_the_exact_versions_are_used(self):
        step = re.search(r'if \[ -f .*?requirements\.txt "\$@"', self.TEXT, re.S)[0].replace('/opt/venv/bin/python', 'echo')
        with tempfile.TemporaryDirectory() as folder:
            step = step.replace('/opt/mina-app', folder)
            command = f'-m pip install --no-cache-dir -r {folder}/requirements.txt'
            for pins in ('', f' -c {folder}/constraints.txt'):
                if pins:
                    (Path(folder) / 'constraints.txt').write_text('')
                result = subprocess.run(['sh', '-c', step], capture_output=True, text=True, timeout=30)
                self.assertEqual((result.returncode, result.stdout.strip()), (0, command + pins))

    def test_the_file_is_named(self):
        self.assertIn('-c /opt/mina-app/constraints.txt', self.TEXT)
        self.assertNotIn('\r', self.TEXT)


if __name__ == '__main__':
    unittest.main()
