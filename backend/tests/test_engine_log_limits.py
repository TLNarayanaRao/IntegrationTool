"""Exported engine: log file limits set by the Control Plane (MINA_LOG_MAX_FILES, MINA_LOG_CONSOLE).

The Control Plane gives each worker ``MINA_LOG_FILE`` (the instance log it shows
in the console), ``MINA_LOG_MAX_BYTES``, ``MINA_LOG_MAX_FILES`` (files kept, the
active one included) and ``MINA_LOG_CONSOLE=0`` so records are not also copied to
the stdout capture. Without the new variables the engine behaves as before
(covered by test_r12_export_corpus.EngineCommandLine).
"""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from backend.tests.test_r12_export_corpus import WINDOWS, run_archive, small_project, write_archive


class EngineLogLimits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix='mina log limits \u00fc '))
        cls.folder = write_archive(cls.root / 'app', small_project(
            dict(id='log', type='log', name='Log', config={'message': 'y' * 400})))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, True)

    def run_task(self, log_file: Path, **environment):
        result = run_archive(self.folder, self.root / 'work', '--task', 'main', MINA_LOG_FORMAT='json',
                             MINA_LOG_FILE=str(log_file), MINA_LOG_MAX_BYTES='2048', **environment)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        return result

    def test_max_files_counts_the_active_file_and_console_zero_keeps_records_out_of_stderr(self):
        log_file = self.root / 'files' / 'instance.log'
        for _ in range(4):
            result = self.run_task(log_file, MINA_LOG_MAX_FILES='3', MINA_LOG_BACKUP_COUNT='9', MINA_LOG_CONSOLE='0')
            self.assertNotIn('"kind"', result.stderr, 'records were copied to the console')
        self.assertTrue(log_file.is_file())
        self.assertTrue(log_file.with_name('instance.log.1').is_file())
        self.assertTrue(log_file.with_name('instance.log.2').is_file())
        self.assertFalse(log_file.with_name('instance.log.3').exists(), 'MINA_LOG_MAX_FILES=3 keeps three files in all')
        self.assertFalse(log_file.with_name('instance.log.rotating').exists())
        records = [json.loads(line) for path in (log_file, log_file.with_name('instance.log.1'))
                   for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
        self.assertTrue(any(record.get('kind') == 'lifecycle' for record in records))
        for path in (log_file, log_file.with_name('instance.log.1'), log_file.with_name('instance.log.2')):
            self.assertLess(path.stat().st_size, 2048 + 4096, f'{path.name} grew past the limit')

    def test_one_file_starts_again_instead_of_growing(self):
        log_file = self.root / 'single' / 'instance.log'
        for _ in range(4):
            self.run_task(log_file, MINA_LOG_MAX_FILES='1', MINA_LOG_CONSOLE='0')
        self.assertLess(log_file.stat().st_size, 2048 + 4096)
        self.assertEqual([path.name for path in log_file.parent.iterdir()], ['instance.log'])

    def test_console_stays_on_without_the_new_variables_and_bad_values_are_reported(self):
        log_file = self.root / 'default' / 'instance.log'
        result = self.run_task(log_file)
        self.assertIn('"kind"', result.stderr, 'without MINA_LOG_CONSOLE records still reach the console')
        result = self.run_task(log_file, MINA_LOG_CONSOLE='sometimes', MINA_LOG_MAX_FILES='many')
        self.assertIn("MINA_LOG_CONSOLE='sometimes' is not 0 or 1", result.stderr)
        self.assertIn("MINA_LOG_MAX_FILES='many' is not a whole number", result.stderr)
        result = run_archive(self.folder, self.root / 'work', '--task', 'main', MINA_LOG_CONSOLE='0')
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertIn('MINA_LOG_CONSOLE=0 needs MINA_LOG_FILE', result.stderr)
        self.assertIn('lifecycle', result.stderr, 'without a log file the console keeps the log')

    @unittest.skipUnless(WINDOWS, 'a reader blocks renames only on Windows')
    def test_a_reader_holding_the_file_delays_rotation_without_losing_records(self):
        log_file = self.root / 'busy' / 'instance.log'
        self.run_task(log_file, MINA_LOG_MAX_FILES='3', MINA_LOG_CONSOLE='0')
        for name in ('instance.log.1', 'instance.log.2'):
            log_file.with_name(name).unlink(missing_ok=True)
        before = log_file.stat().st_size
        with open(log_file, 'rb'):  # Python opens without FILE_SHARE_DELETE: renames fail meanwhile
            result = self.run_task(log_file, MINA_LOG_MAX_FILES='3', MINA_LOG_CONSOLE='0')
        self.assertIn('MINA_LOG_FILE rotation delayed', result.stderr)
        self.assertFalse(log_file.with_name('instance.log.1').exists())
        self.assertGreater(log_file.stat().st_size, before, 'records written while the file was busy were lost')
        self.run_task(log_file, MINA_LOG_MAX_FILES='3', MINA_LOG_CONSOLE='0')
        self.assertTrue(log_file.with_name('instance.log.1').is_file(), 'rotation did not resume once the reader closed')


if __name__ == '__main__':
    unittest.main()
