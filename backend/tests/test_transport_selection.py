"""Studio setup can leave out transport client libraries; the runtime must still start and run flows."""
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
# What frontend/build/installer-groups.nsh removes when no transport needs it.
REMOVABLE = ['confluent_kafka', 'oracledb', 'ibm_db', 'snowflake', 'boto3', 'botocore', 's3transfer']


class TransportSelection(unittest.TestCase):
    def test_runtime_starts_and_runs_without_optional_transport_libraries(self):
        script = textwrap.dedent(f"""
            import asyncio, importlib.abc, os, sys, tempfile
            blocked = {REMOVABLE!r}
            class Block(importlib.abc.MetaPathFinder):
                def find_spec(self, name, path, target=None):
                    if name.split('.')[0] in blocked:
                        raise ModuleNotFoundError(f"No module named {{name!r}}", name=name)
            sys.meta_path.insert(0, Block())
            os.environ['MINA_DATA_DIR'] = tempfile.mkdtemp()
            sys.path.insert(0, {str(BACKEND)!r})
            from fastapi.testclient import TestClient
            from app.main import app
            from app.models import Activity, Project, TaskDefinition, Transition
            from app.runtime import WorkflowRuntime
            with TestClient(app) as client:
                assert client.get('/api/health').status_code == 200
            acts = [Activity(id='s', type='start', name='s', config={{}}),
                    Activity(id='m', type='mapper', name='m', config={{'mappings': [{{'target': 'x', 'source': '${{input.a}}'}}]}}),
                    Activity(id='e', type='end', name='e', config={{'inputMappings': {{'x': '${{activities.m.output.x}}'}}}})]
            task = TaskDefinition(id='t', name='t', kind='starter', activities=acts,
                                  transitions=[Transition(id='1', source='s', target='m'), Transition(id='2', source='m', target='e')])
            project = Project(id='p', name='p', tasks=[task])
            result = asyncio.run(WorkflowRuntime().run(task, {{'a': 5}}, resources={{}}, project=project))
            assert result.status == 'completed', (result.status, result.error)
            assert not [name for name in sys.modules if name.split('.')[0] in blocked]
            print('ok')
        """)
        result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, timeout=180, cwd=str(BACKEND))
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        self.assertIn('ok', result.stdout)


if __name__ == '__main__':
    unittest.main()
