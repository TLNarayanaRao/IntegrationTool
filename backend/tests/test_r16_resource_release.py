"""Threads, processes and registries are released after Stop / Undeploy (round 16).

Each test reproduces a resource that outlived the application that owned it
before the fix, or guards a lifecycle that was already clean (Studio listener
Run/Debug/Stop cycles) so it stays clean. Local fakes only: no broker, SAP
system or JVM is started.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient

from app import java_bridge
from app.java_bridge import SapJcoListener, SapJcoWorker
from app.models import Project
from app.runtime import WorkflowRuntime
from app.sap import SapAdapter
from leak_check import FakeProcess, free_port, new_threads, port_is_free, wait_until

BACKEND = Path(__file__).resolve().parents[1]


def finished_thread():
    thread = threading.Thread(target=lambda: None)
    thread.start()
    thread.join()
    return thread


def bare_worker(process, folder):
    """A SapJcoWorker around ``process`` without the JVM start-up handshake."""
    worker = object.__new__(SapJcoWorker)
    worker.process, worker.loaded_jars, worker.connector_name = process, [], 'SAP JCo'
    worker.descriptor = Path(folder) / f'{process.pid}.properties'
    worker.descriptor.write_text('secret=1')
    worker._lock, worker._closed = threading.Lock(), threading.Event()
    worker._stdout_thread = worker._stderr_thread = finished_thread()
    return worker


class JavaBridgeProcessRelease(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def test_worker_close_kills_a_jvm_that_ignores_stop_and_terminate(self):
        # Before: one terminate() and nothing else; the JVM (and its SAP/JDBC
        # session) kept running after the pool or session was closed.
        process = FakeProcess(ignores='terminate')
        worker = bare_worker(process, self.folder)
        with patch.object(java_bridge, '_PROCESS_STOP_SECONDS', 0.01):
            worker.close()
        self.assertFalse(process.alive, process.calls)
        self.assertIn('kill', process.calls)
        self.assertFalse(worker.descriptor.exists())

    def test_worker_close_with_a_closed_stdin_still_stops_the_jvm(self):
        process = FakeProcess()  # stdin is None: "stop" cannot be written
        worker = bare_worker(process, self.folder)
        worker.close()
        self.assertFalse(process.alive)

    def test_listener_close_reaps_the_jvm_after_kill(self):
        process = FakeProcess(ignores='terminate')
        listener = object.__new__(SapJcoListener)
        listener.process, listener.descriptor = process, Path(self.folder) / 'listener.properties'
        listener._closed, listener._event_waiters_lock, listener._event_waiters = threading.Event(), threading.Lock(), set()
        listener._reader = listener._stderr_reader = finished_thread()
        with patch.object(java_bridge, '_PROCESS_STOP_SECONDS', 0.01):
            listener.close()
        self.assertFalse(process.alive)
        self.assertEqual(process.calls[-2:], ['kill', 'wait'], 'the killed JVM must be reaped')

    def test_bridge_reader_threads_are_named_and_end_with_the_listener(self):
        import io
        process = FakeProcess()
        process.stdin, process.stdout, process.stderr = io.StringIO(), io.StringIO(''), io.StringIO('')
        before = set(threading.enumerate())
        listener = SapJcoListener(process, Path(self.folder) / 'listener.properties')
        names = {listener._reader.name, listener._stderr_reader.name}
        self.assertEqual(names, {f'mina-java-listener-stdout-{process.pid}', f'mina-java-listener-stderr-{process.pid}'})
        listener.close()
        self.assertEqual(new_threads(before, 'mina-java-', 3), [])


class FakeSender:
    """A persistent JMS sender JVM double."""
    def __init__(self, *_args):
        self.process = FakeProcess()
        self.closed = False

    def request(self, operation, values, timeout=None):
        return {'ok': True, 'operation': operation}

    def close(self):
        self.closed = True
        self.process.returncode = 0


class JmsSenderCleanupThread(unittest.TestCase):
    def tearDown(self):
        java_bridge.close_jms_senders(force=True)

    def reaper_threads(self):
        return [thread for thread in threading.enumerate() if thread.name == 'mina-jms-idle-cleanup' and thread.is_alive()]

    def test_cleanup_thread_ends_when_no_sender_is_left_and_restarts_on_demand(self):
        # Before: the thread slept/reaped every 30 s for the rest of the process
        # once any persistent JMS sender had existed.
        java_bridge.close_jms_senders(force=True)  # wakes a cleanup thread left by an earlier test
        self.assertTrue(wait_until(lambda: not self.reaper_threads(), 3), 'closing every sender ends the cleanup thread')
        config = {'serverUrl': 'tcp://fake:61616', '_executionScope': 'r16-scope'}
        with patch.object(java_bridge, '_JMS_REAP_INTERVAL_SECONDS', 0.05), \
                patch.object(java_bridge, '_start_jms_sender', FakeSender):
            java_bridge._send_jms_reused(config, {'destination': 'q', 'body': 'x'}, 5)
            self.assertEqual(len(self.reaper_threads()), 1)
            java_bridge.close_jms_senders('r16-scope', force=True)
            self.assertTrue(wait_until(lambda: not self.reaper_threads(), 3), 'the cleanup thread outlived every sender')
            self.assertFalse(java_bridge._jms_reaper_started)
            java_bridge._send_jms_reused(config, {'destination': 'q', 'body': 'y'}, 5)
            self.assertEqual(len(self.reaper_threads()), 1, 'a new sender restarts the cleanup thread')


class StudioStopReleasesJmsBridgeProcesses(unittest.TestCase):
    def test_stop_terminates_one_shot_bridge_jvms_of_the_application(self):
        # Before: a JMS receive cancelled by Stop left its JVM running until the
        # receive timeout, still able to consume (and auto-acknowledge) a message.
        runtime = WorkflowRuntime()
        runtime._jms_receivers_used = True
        listener_receive, job_receive, other = FakeProcess(), FakeProcess(), FakeProcess()
        java_bridge._track_process('r16-project', listener_receive)
        java_bridge._track_process(runtime.jms_application_scope('r16-project'), job_receive)
        java_bridge._track_process('r16-other-project', other)
        try:
            runtime.close_application_senders('r16-project')
            self.assertFalse(listener_receive.alive)
            self.assertFalse(job_receive.alive)
            self.assertTrue(other.alive, 'another application keeps its bridge processes')
            self.assertNotIn('r16-project', java_bridge._active_processes)
            self.assertNotIn(runtime.jms_application_scope('r16-project'), java_bridge._active_processes)
        finally:
            java_bridge._untrack_process('r16-other-project', other)


class FakeSapWorker:
    def __init__(self, *_args, **_kwargs):
        self.process = FakeProcess()
        self._closed = threading.Event()
        self._lock = threading.Lock()

    def request(self, action, values=None, timeout=None):
        return {'ok': True, 'exports': {}}

    def close(self):
        self._closed.set()
        self.process.returncode = 0


SAP_CONFIG = {'mode': 'external', 'applicationServerHost': 'sap.example.test', 'systemNumber': '00', 'client': '100',
              'username': 'RFC_USER', 'password': 'secret', 'outboundWorkerCount': 2, 'outboundPoolIdleSeconds': 60}


class SapIdlePoolRelease(unittest.TestCase):
    def sweepers(self, adapter):
        return [thread for thread in threading.enumerate() if thread.name == 'mina-sap-pool-idle-cleanup'
                and thread.is_alive() and adapter._pool_sweeper and thread is adapter._pool_sweeper[0]]

    def test_idle_pool_of_a_stopped_application_is_closed_without_another_call(self):
        # Before: the idle rule ran only inside the next SAP call, so the JVM
        # pool (and its SAP logons) of a stopped application stayed until exit.
        adapter = SapAdapter()
        adapter._pool_sweep_seconds = 0.05
        before = set(threading.enumerate())
        with patch('app.sap.start_sap_worker', FakeSapWorker):
            adapter._jco_execute(dict(SAP_CONFIG), {'destinationName': 'R16'})
        workers = [worker for pool in adapter.client_pools.values() for worker in pool]
        self.assertEqual(len(workers), 2)
        self.assertEqual(len(self.sweepers(adapter)), 1)
        key = next(iter(adapter.client_pools))
        self.assertEqual(adapter._pool_idle_limit[key], 60.0)
        adapter._pool_last_used[key] -= 61  # idle beyond outboundPoolIdleSeconds
        self.assertTrue(wait_until(lambda: not adapter.client_pools, 3))
        self.assertTrue(all(not worker.process.alive for worker in workers))
        self.assertEqual(adapter._pool_idle_limit, {})
        self.assertEqual(new_threads(before, 'mina-sap-pool', 3), [], 'the sweeper ends once no pool is left')

    def test_a_recent_or_busy_pool_is_kept(self):
        adapter = SapAdapter()
        with patch('app.sap.start_sap_worker', FakeSapWorker):
            adapter._jco_execute(dict(SAP_CONFIG), {'destinationName': 'R16'})
        key = next(iter(adapter.client_pools))
        self.assertEqual(adapter.retire_idle_pools(), 0)
        adapter._pool_last_used[key] -= 61
        busy = adapter.client_pools[key][0]
        with busy._lock:  # a call is running on this JVM
            self.assertEqual(adapter.retire_idle_pools(), 0)
        self.assertEqual(adapter.retire_idle_pools(), 1)
        adapter.close_all()

    def test_close_all_ends_the_sweeper(self):
        adapter = SapAdapter()
        adapter._pool_sweep_seconds = 0.05
        before = set(threading.enumerate())
        with patch('app.sap.start_sap_worker', FakeSapWorker):
            adapter._jco_execute(dict(SAP_CONFIG), {'destinationName': 'R16'})
        adapter.close_all()
        self.assertEqual(new_threads(before, 'mina-sap-pool', 3), [])


def http_project(port):
    return Project.model_validate({'id': 'r16-http', 'name': 'R16-HTTP', 'active_task_id': 'main',
        'resources': [{'id': 'server', 'name': 'Server', 'type': 'http', 'config': {'connectorMode': 'server',
            'host': '127.0.0.1', 'port': port, 'minimumQtpThreads': 3, 'maximumQtpThreads': 4}}],
        'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': [
            {'id': 'Receive', 'name': 'Receive', 'type': 'http_listener', 'config': {
                'resourceId': 'server', 'path': '/r16', 'operation': 'listen', 'methods': 'GET',
                'authentication': 'basic', 'username': 'u', 'password': 'p'}},
            {'id': 'Reply', 'name': 'Reply', 'type': 'http_response', 'config': {'statusCode': 200}}],
            'transitions': [{'id': 't', 'source': 'Receive', 'target': 'Reply'}]}]})


def poller_projects(folder: Path):
    from test_continuous_connectors import file_starter, starter
    inbox = folder / 'inbox'
    inbox.mkdir()
    receipt = folder / 'receipt.txt'
    return [Project.model_validate(file_starter(inbox, receipt)),
            Project.model_validate(starter('amqp', {'operation': 'receive', 'resourceId': 'amqp', 'queueName': 'orders',
                                                    'receiveTimeout': 50}, receipt, '${last.body}',
                                           [{'id': 'amqp', 'type': 'amqp', 'name': 'AMQP', 'config': {'mode': 'memory'}}])),
            Project.model_validate(starter('kafka', {'operation': 'receive', 'resourceId': 'k', 'topic': 'orders'},
                                           receipt, '${last.body}',
                                           [{'id': 'k', 'type': 'kafka', 'name': 'K', 'config': {'mode': 'memory'}}]))]


class StudioRunStopCycles(unittest.TestCase):
    """Regression guard: Run / Debug / Stop cycles leave no thread, task or registry entry."""

    def cycle(self, client, project, modes=('run', 'debug', 'run')):
        location = f'/api/projects/{project.id}'
        for mode in modes:
            started = client.post(f'{location}/{mode}', json={'environment': 'local', 'breakpoints': []})
            self.assertEqual(started.status_code, 200, started.text)
            state = started.json()
            if mode == 'debug' and state.get('sessionId'):
                client.post(f"/api/debug/{state['sessionId']}/action", json={'action': 'stop'})
            stopped = client.post(f'{location}/stop')
            self.assertEqual(stopped.status_code, 200, stopped.text)

    def assert_released(self, client, before, project_id):
        from app import main
        self.assertEqual(new_threads(before, 'mina-', 5), [])
        diagnostics = client.get('/api/diagnostics/threads').json()
        registries = diagnostics['registries']
        self.assertNotIn(project_id, registries['activeRuns'])
        self.assertEqual(registries['debugRuns'], [])
        self.assertEqual(registries['pendingAcknowledgements'], 0)
        self.assertEqual(registries['bridgeProcesses'], 0)
        self.assertEqual(main.runtime._pending_receives, set())
        self.assertEqual({task for task in main.runtime._detached_runs if not task.done()}, set())

    def test_http_listener_threads_and_port_are_released(self):
        from app import main
        port = free_port()
        project = http_project(port)
        with patch('app.main.get_project', return_value=project), TestClient(main.app) as client:
            before = set(threading.enumerate())
            for _ in range(2):
                self.cycle(client, project)
                self.assertTrue(wait_until(lambda: port_is_free(port), 5), 'the listener socket stayed bound')
            self.assert_released(client, before, project.id)
            self.assertEqual(client.get('/api/diagnostics/threads').json()['mina'].get('mina-http', 0), 0)

    def test_polling_listeners_release_their_loops(self):
        from app import main
        with tempfile.TemporaryDirectory() as folder, TestClient(main.app) as client:
            before = set(threading.enumerate())
            for project in poller_projects(Path(folder)):
                with self.subTest(project=project.tasks[0].activities[0].type), \
                        patch('app.main.get_project', return_value=project):
                    self.cycle(client, project)
                    self.assert_released(client, before, project.id)

    def test_thread_diagnostics_lists_owners(self):
        from app import main
        marker = threading.Event()
        thread = threading.Thread(target=marker.wait, name='mina-r16-probe-7', daemon=True)
        thread.start()
        try:
            with TestClient(main.app) as client:
                body = client.get('/api/diagnostics/threads').json()
            self.assertEqual(body['mina'].get('mina-r16-probe'), 1)
            self.assertIn('mina-r16-probe-7', [row['name'] for row in body['threads']])
            self.assertGreaterEqual(body['total'], body['minaTotal'])
        finally:
            marker.set()
            thread.join(5)


class DeploymentWorkerReleasesRuntimeResources(unittest.TestCase):
    def test_worker_stop_flushes_and_closes_runtime_publishers(self):
        # Before: run_deployment never ran Studio's FastAPI shutdown handler:
        # buffered Kafka records were not flushed and SAP/JMS/HTTP clients were
        # not closed when the Data Plane stopped the worker.
        import run_deployment
        from app import main

        class Producer:
            flushed = []
            def flush(self, timeout=None):
                self.flushed.append(timeout)

        producer = Producer()
        main.runtime._publishers['kafka:r16'] = producer
        closed = []

        async def application(*_args):
            run_deployment._STOP.set()  # the Data Plane asks the worker to stop
            await asyncio.Event().wait()

        with patch.object(run_deployment, 'run_deployment', application), \
                patch.object(main.sap_adapter, 'close_all', lambda: closed.append('sap')):
            asyncio.run(run_deployment.run_until_stopped(Path('unused'), 'local'))
        self.assertEqual(len(Producer.flushed), 1)  # the time left of WorkflowRuntime.PUBLISH_FLUSH_SECONDS
        self.assertNotIn('kafka:r16', main.runtime._publishers)
        self.assertEqual(closed, ['sap'])


ENGINE_CHECK = '''
import sys, threading
sys.path.insert(0, sys.argv[1])
import application.main as engine
import application.engine.sap as sap
closed = []
class Worker:
    process = type('P', (), {'poll': staticmethod(lambda: None)})()
    def close(self):
        closed.append(True)
sap.sap_adapter.client_pools['r16'] = [Worker()]
sys.argv = ['application', '--task', 'main', '--environment', 'local']
code = engine.main()
assert code == 0, code
assert closed == [True], 'the SAP JCo pool outlived the engine'
assert sap.sap_adapter.client_pools == {}
print('released')
'''


class EngineExitReleasesSapProcesses(unittest.TestCase):
    def test_engine_exit_closes_sap_pools(self):
        from app.raw_python import engine_python_files
        project = {'id': 'r16-engine', 'name': 'R16 Engine', 'resources': [
            {'id': 'sap', 'name': 'SAP', 'type': 'sap', 'config': {'mode': 'mock'}}], 'tasks': [
            {'id': 'main', 'name': 'Main', 'kind': 'starter', 'groups': [], 'transitions': [],
             'activities': [{'id': 'log', 'type': 'log', 'name': 'Log', 'config': {'message': 'hello'}}]},
            {'id': 'sapcall', 'name': 'SAP Call', 'kind': 'subtask', 'groups': [], 'transitions': [],
             'activities': [{'id': 'call', 'type': 'sap', 'name': 'Call', 'config': {
                 'operation': 'invoke_rfc_bapi', 'resourceId': 'sap', 'functionName': 'BAPI_X'}}]}]}
        files = engine_python_files(project, {'local': []})
        self.assertIn('application/engine/sap.py', files)
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / 'application.zip'
            with ZipFile(archive, 'w') as package:
                for name, body in files.items():
                    package.writestr(name, body)
            environment = {**os.environ, 'OPENAI_API_KEY': '', 'MINA_DATA_DIR': str(Path(folder) / 'data')}
            completed = subprocess.run([sys.executable, '-c', ENGINE_CHECK, str(archive)], cwd=folder, text=True,
                                       capture_output=True, timeout=120, env=environment)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn('released', completed.stdout)


class EngineStatusReportsThreads(unittest.TestCase):
    def test_runtime_ops_status_includes_thread_counts(self):
        from app.raw_python_support.runtime_ops import RuntimeOps
        with tempfile.TemporaryDirectory() as folder:
            ops = RuntimeOps(None, None, str(Path(folder) / 'status.json'), 'r16-1')
            ops.write_status(force=True)
            threads = json.loads((Path(folder) / 'status.json').read_text(encoding='utf-8'))['threads']
        self.assertGreaterEqual(threads['total'], 1)
        self.assertIn('minaTotal', threads)
        self.assertIsInstance(threads['mina'], dict)


if __name__ == '__main__':
    unittest.main()
