"""Starter Tasks run side by side: one failure must not stop the others, and preflight reads the same overrides as the engine."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from app.raw_python import engine_python_files

BACKEND = Path(__file__).resolve().parents[1]


def starter(task_id, activities):
    steps = [{'id': 's', 'type': 'start', 'name': 'Start', 'config': {}}, *activities, {'id': 'e', 'type': 'end', 'name': 'End', 'config': {}}]
    return {'id': task_id, 'name': task_id.title(), 'kind': 'starter', 'groups': [], 'activities': steps,
            'transitions': [{'id': f'{a["id"]}-{b["id"]}', 'source': a['id'], 'target': b['id']} for a, b in zip(steps, steps[1:])]}


FAIL = {'id': 'f', 'type': 'throw', 'name': 'Reject', 'config': {'message': 'no rows', 'code': 'EMPTY'}}
SLOW = {'id': 'w', 'type': 'basic', 'name': 'Wait', 'config': {'operation': 'sleep', 'duration': 600}}
SAY = {'id': 'l', 'type': 'log', 'name': 'Say', 'config': {'message': 'slow task finished'}}


class StarterIsolation(unittest.TestCase):
    def environment(self, folder, **extra):
        clean = {k: v for k, v in os.environ.items() if not k.upper().startswith(('MINA', 'PYTHON'))}
        return {**clean, 'MINA_DATA_DIR': str(Path(folder) / 'state'), 'PYTHONUTF8': '1', **extra}

    def write(self, folder, project, profiles=None):
        for name, body in engine_python_files(project, profiles or {'local': []}).items():
            path = Path(folder) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)

    def project(self, *tasks):
        return {'id': 'p', 'name': 'P', 'resources': [], 'schemas': [], 'tasks': list(tasks)}

    def test_engine_lets_the_other_starter_finish_and_records_the_failed_job(self):
        with tempfile.TemporaryDirectory() as folder:
            self.write(folder, self.project(starter('bad', [FAIL]), starter('slow', [SLOW, SAY])))
            failed = Path(folder) / 'failed'
            result = subprocess.run([sys.executable, 'run.py'], cwd=folder, capture_output=True, text=True, timeout=40, encoding='utf-8',
                                    env=self.environment(folder, MINA_FAILED_JOBS_DIR=str(failed)))
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn('slow task finished', result.stderr)
            jobs = [json.loads(path.read_text(encoding='utf-8')) for path in failed.glob('*.json')]
            self.assertEqual([(job['taskId'], job['mode'], job['fault']['message']) for job in jobs], [('bad', 'task', 'no rows')])

    def worker(self, folder, project, **extra):
        application = Path(folder) / 'application'
        application.mkdir()
        (application / 'project.json').write_text(json.dumps({**project, 'properties': {'local': []}, 'active_environment': 'local'}), encoding='utf-8')
        return subprocess.Popen([sys.executable, str(BACKEND / 'run_deployment.py'), '--application', str(application), '--environment', 'local'],
                                cwd=BACKEND, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8',
                                env=self.environment(folder, MINA_DEPLOYMENT_ID='d1', **extra))

    def test_managed_worker_lets_the_other_starter_finish(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            process = self.worker(folder, self.project(starter('bad', [FAIL]), starter('slow', [SLOW, SAY])))
            output, _ = process.communicate(timeout=60)
            self.assertNotEqual(process.returncode, 0)
            self.assertIn('slow task finished', output)
            self.assertIn('the other Starter Tasks are not affected', output)

    def test_managed_worker_stays_idle_when_every_starter_is_stopped(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            process = self.worker(folder, self.project(starter('slow', [SAY])), MINA_ENABLED_STARTERS='[]')
            try:
                line, deadline = '', time.monotonic() + 40
                while 'remains idle' not in line and time.monotonic() < deadline:
                    line = process.stdout.readline()
                    if not line:
                        break
                self.assertIn('remains idle', line)
                self.assertIsNone(process.poll())
            finally:
                process.kill()
                process.communicate()

    def test_preflight_reads_environment_overrides_like_the_engine(self):
        # Windows upper-cases environment names: --check ignored these overrides while the engine applied them.
        project = self.project(starter('slow', [{**SAY, 'config': {'message': '${properties.demo.limit}'}}]))
        with tempfile.TemporaryDirectory() as folder:
            self.write(folder, project, {'local': [{'key': 'demo.limit', 'value': 5, 'data_type': 'integer'}]})
            for value, code in (('7', 0), ('many', 2)):
                result = subprocess.run([sys.executable, 'run.py', '--check'], cwd=folder, capture_output=True, text=True, timeout=30,
                                        encoding='utf-8', env=self.environment(folder, **{'MINA_PROP_demo.limit': value}))
                self.assertEqual(result.returncode, code, result.stdout)


if __name__ == '__main__':
    unittest.main()
