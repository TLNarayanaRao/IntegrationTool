"""``MINA_LOG_LEVEL`` in the documented lower case starts the exported engine
(final review round 11).

docs/ENVIRONMENT_VARIABLES.md documents ``MINA_LOG_LEVEL`` as ``info``,
``warning`` ... (the Studio runtime passes it to Uvicorn). The exported engine
passed the value straight to ``logging.basicConfig``, which accepts only
upper-case names, so ``MINA_LOG_LEVEL=info`` stopped the engine at start with
``ValueError: Unknown level: 'info'``.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app.models import Activity, Project, TaskDefinition, Transition
from backend.tests.test_execution_parity_matrix import clean_environment, export_files, write_files

ENGINE_PYTHON = os.environ.get('MINA_TEST_ENGINE_PYTHON') or sys.executable


def tiny_project() -> Project:
    activities = [Activity(id='start', type='start', name='start', config={}),
                  Activity(id='end', type='end', name='end', config={'inputMappings': {'ok': 'true'}})]
    task = TaskDefinition(id='tiny', name='tiny', kind='starter', activities=activities,
                          transitions=[Transition(id='t', source='start', target='end')])
    return Project(id='tiny-app', name='Tiny', tasks=[task], active_environment='local')


class EngineLogLevel(unittest.TestCase):
    def test_lower_case_and_unknown_levels_start_the_engine(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            write_files(folder, export_files(tiny_project()))
            for level in ('info', 'warning', 'verbose'):
                with self.subTest(level=level):
                    completed = subprocess.run([ENGINE_PYTHON, '-E', 'run.py', '--task', 'tiny'], cwd=folder,
                                               env=clean_environment(folder, MINA_LOG_LEVEL=level),
                                               capture_output=True, text=True, encoding='utf-8', timeout=300)
                    self.assertEqual(completed.returncode, 0, completed.stderr[-3000:])
                    self.assertEqual(json.loads(completed.stdout.strip().splitlines()[-1]), {'ok': True},
                                     completed.stdout[-2000:])


if __name__ == '__main__':
    unittest.main()
