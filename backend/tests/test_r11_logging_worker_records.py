"""Deployment worker lifecycle and fatal records are traceable (final review round 11).

The worker's own records (lifecycle, configuration warnings and the fatal
error written when it exits) had no timestamp and no deployment or worker
identity, and the fatal record dropped the stack. The Control Plane writes
the worker's output into one instance log per worker slot, so such a record
could not be placed in time or tied to a deployment.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


class WorkerRecords(unittest.TestCase):
    def test_fatal_record_has_time_zone_identity_and_stack(self):
        with tempfile.TemporaryDirectory() as folder:
            environment = {key: value for key, value in os.environ.items() if not key.startswith('MINA_')}
            environment.update(MINA_DATA_DIR=str(Path(folder, 'data')), MINA_DEPLOYMENT_ID='dep-123',
                               MINA_INSTANCE_ID='dep-123-1', PYTHONPATH=str(BACKEND), OPENAI_API_KEY='')
            completed = subprocess.run([sys.executable, str(BACKEND / 'run_deployment.py'), '--application',
                                        str(Path(folder, 'missing-application')), '--environment', 'local'],
                                       cwd=folder, env=environment, capture_output=True, text=True, timeout=120)
        self.assertEqual(completed.returncode, 1, completed.stderr[-2000:])
        record = json.loads(completed.stderr.strip().splitlines()[-1])
        self.assertEqual(record['level'], 'ERROR')
        self.assertEqual((record['deploymentId'], record['instanceId']), ('dep-123', 'dep-123-1'))
        self.assertIsNotNone(datetime.fromisoformat(record['time']).tzinfo)
        self.assertTrue(record['message'])
        self.assertIn('Traceback', record['stackTrace'])
        self.assertTrue(record['errorType'])

    def test_worker_output_is_utf8_whatever_the_locale(self):
        """On Windows the pipe used the ANSI code page: text outside it raised
        UnicodeEncodeError while logging and the record was lost."""
        from app.models import Activity, Project, TaskDefinition, Transition
        start, end = Activity(id='start', type='start', name='Start', config={}), Activity(id='end', type='end', name='End', config={})
        task = TaskDefinition(id='main', name='Main', kind='starter', activities=[start, end],
                              transitions=[Transition(id='t', source='start', target='end')])
        project = Project(id='p', name='東京 Orders Ω', tasks=[task], properties={'local': []}, active_environment='local')
        with tempfile.TemporaryDirectory() as folder:
            application = Path(folder, 'package', 'application')
            application.mkdir(parents=True)
            (application / 'project.json').write_text(json.dumps(project.model_dump(mode='json')), encoding='utf-8')
            environment = {key: value for key, value in os.environ.items()
                           if not key.startswith(('MINA_', 'PYTHONIOENCODING', 'PYTHONUTF8'))}
            environment.update(MINA_DATA_DIR=str(Path(folder, 'data')), PYTHONPATH=str(BACKEND), OPENAI_API_KEY='')
            process = subprocess.Popen([sys.executable, str(BACKEND / 'run_deployment.py'), '--application', str(application),
                                        '--environment', 'local'], cwd=folder, env=environment,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            started = None
            try:
                for raw in iter(process.stdout.readline, b''):
                    if b'Deployment worker started' in raw:
                        started = json.loads(raw.decode('utf-8'))
                        break
            finally:
                process.kill()
                _out, err = process.communicate(timeout=60)
        self.assertIsNotNone(started, err.decode('utf-8', 'replace')[-2000:])
        self.assertEqual(started['message'], 'Deployment worker started: 東京 Orders Ω')


if __name__ == '__main__':
    unittest.main()
