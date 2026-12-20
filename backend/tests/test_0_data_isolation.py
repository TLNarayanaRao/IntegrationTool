"""Keep test logs out of the developer's real ``backend/data`` folder.

Many runtime and API tests run real projects, and the runtime writes each
project's log under ``<DATA_DIR>/logs``. Without this guard a full test run
appended hundreds of megabytes to the developer's own ``backend/data/logs``.

``unittest discover`` imports test modules in file-name order before running
any test, so this module (``test_0_…``) redirects the project log root to a
temporary folder first. Tests that patch ``project_logging.DATA_DIR`` or set
``MINA_RUNTIME_LOG_DIR`` themselves still take precedence.
"""
import atexit
import shutil
import tempfile
import unittest
from pathlib import Path

from app import project_logging, store

REAL_DATA_DIR = Path(store.DATA_DIR).resolve()
TEST_DATA_DIR = Path(tempfile.mkdtemp(prefix='mina-test-data-')).resolve()
project_logging.DATA_DIR = TEST_DATA_DIR
atexit.register(shutil.rmtree, TEST_DATA_DIR, True)


class TestDataIsolation(unittest.TestCase):
    def test_project_logs_are_written_outside_the_real_data_folder(self):
        base = project_logging._base_path('isolation-check', 'Isolation Check')
        self.assertNotIn(REAL_DATA_DIR, Path(base).resolve().parents)
        self.assertIn(TEST_DATA_DIR, Path(base).resolve().parents)


if __name__ == '__main__':
    unittest.main()
