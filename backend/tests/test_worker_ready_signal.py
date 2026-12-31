"""A managed worker reports ready only when its HTTP port answers (packaged runtime and exported engine)."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app.models import Activity, Project, SharedResource, TaskDefinition, Transition
from app.raw_python import engine_python_files
from app.runtime_heartbeat import mark_ready, with_runtime_heartbeat

BACKEND = Path(__file__).resolve().parents[1]


def project(port):
    task = TaskDefinition(id='main', name='Main', kind='starter', activities=[
        Activity(id='receive', type='rest', name='Receive', config={'operation': 'receiver', 'resourceId': 'web', 'method': 'GET', 'path': '/ping'}),
        Activity(id='reply', type='http_response', name='Reply', config={'statusCode': 200, 'body': 'pong'})],
        transitions=[Transition(id='t', source='receive', target='reply')])
    return Project(id='ready', name='Ready', tasks=[task], properties={'local': []}, active_environment='local', resources=[
        SharedResource(id='web', type='http', name='Web', config={'connectorMode': 'server', 'host': '127.0.0.1', 'port': port,
                                                                  'tlsEnabled': False, 'authentication': 'None'})])


class WorkerReadySignal(unittest.TestCase):
    def test_phase_text_and_heartbeat_time(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / 'worker.heartbeat'

            async def work():
                self.assertEqual(marker.read_text(), 'starting')
                mark_ready()
                self.assertEqual(marker.read_text(), 'ready')
            with patch.dict(os.environ, {'MINA_WORKER_HEARTBEAT_FILE': str(marker)}):
                asyncio.run(with_runtime_heartbeat(work()))
            self.assertEqual([path.name for path in Path(folder).iterdir()], ['worker.heartbeat'])
        with patch.dict(os.environ):
            os.environ.pop('MINA_WORKER_HEARTBEAT_FILE', None)
            mark_ready()  # no supervisor: nothing to do

    def watch(self, command, folder, port):
        """Phases seen until ready; the port must accept a connection at that moment."""
        marker = Path(folder) / 'worker.heartbeat'
        env = {key: value for key, value in os.environ.items() if not key.startswith(('MINA_', 'PYTHON'))}
        env.update(MINA_WORKER_HEARTBEAT_FILE=str(marker), MINA_DATA_DIR=str(Path(folder) / 'data'), PYTHONPATH=str(BACKEND))
        phases = []
        with open(Path(folder) / 'worker.log', 'wb') as log:
            process = subprocess.Popen(command, cwd=folder, env=env, stdout=log, stderr=log, stdin=subprocess.DEVNULL)
            try:
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        phase = marker.read_text()
                    except OSError:
                        time.sleep(.01)
                        continue
                    if not phases or phases[-1] != phase:
                        phases.append(phase)
                    if phase == 'ready':
                        socket.create_connection(('127.0.0.1', port), timeout=5).close()
                        break
                    time.sleep(.01)
            finally:
                process.kill()
                process.wait(20)
        self.assertEqual(phases, ['starting', 'ready'], (Path(folder) / 'worker.log').read_text(errors='replace')[-1500:])

    @staticmethod
    def free_port():
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            return probe.getsockname()[1]

    def test_packaged_runtime(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            port = self.free_port()
            (Path(folder) / 'project.json').write_text(json.dumps(project(port).model_dump(mode='json')), encoding='utf-8')
            self.watch([sys.executable, str(BACKEND / 'run_deployment.py'), '--application', folder, '--environment', 'local'], folder, port)

    def test_exported_engine(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            port = self.free_port()
            for name, content in engine_python_files(project(port).model_dump(mode='json'), {'local': []}).items():
                path = Path(folder) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content if isinstance(content, bytes) else content.encode())
            self.watch([sys.executable, '-m', 'application.main', '--environment', 'local'], folder, port)


if __name__ == '__main__':
    unittest.main()
