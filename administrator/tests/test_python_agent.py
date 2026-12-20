import asyncio
import io
import json
import os
import runpy
import subprocess
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from administrator.agent.bootstrap import extract_python_package
from administrator.agent.main import PythonAgent, Settings
from administrator.app.activity_metric_wire import read_batch
from administrator.app import main as control_plane


def package_bytes(*, unsafe=False):
    body = io.BytesIO()
    with zipfile.ZipFile(body, 'w') as archive:
        archive.writestr('manifest.json', json.dumps({
            'applicationId': 'orders', 'pythonSource': {'entrypoint': 'application/main.py', 'formatVersion': 2}}))
        archive.writestr('../outside.txt' if unsafe else 'application/main.py', 'print("ready")\n')
    return body.getvalue()


class PythonAgentTests(unittest.TestCase):
    def test_metrics_reader_only_advances_past_complete_records(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'instance.log'
            one = json.dumps({'kind': 'activity', 'time': '2026-01-01T10:00:00Z', 'activityId': 'parse',
                              'durationMs': 3.2, 'message': 'private'})
            two = json.dumps({'kind': 'activity', 'time': '2026-01-01T10:00:01Z', 'activityId': 'send', 'durationMs': 1})
            path.write_bytes(f'INFO {one}\nINFO {two[:10]}'.encode())
            first = read_batch(path, 'worker-a', {})
            self.assertEqual([event['activityId'] for event in first['events']], ['parse'])
            self.assertNotIn('private', str(first))
            offsets = {first['source']: first['end']}
            self.assertIsNone(read_batch(path, 'worker-a', offsets))
            with path.open('ab') as stream:
                stream.write((two[10:] + '\n').encode())
            second = read_batch(path, 'worker-a', offsets)
            self.assertEqual(second['start'], first['end'])
            self.assertEqual([event['activityId'] for event in second['events']], ['send'])

    def test_linux_agent_handles_spaced_paths_restart_and_failed_worker(self):
        with tempfile.TemporaryDirectory(prefix='mina linux ') as folder:
            root = Path(folder)
            ini = root / 'agent.ini'
            ini.write_text('[control-plane]\nadmin_key=unit-test\n[data-plane]\nid=qa\n', encoding='utf-8')
            environment = {'MINA_CONFIG_FILE': str(ini), 'MINA_INSTALL_ROOT': str(root),
                           'MINA_AGENT_ROOT': str(root / 'external state'), 'MINA_RUNTIME_COMMAND': ''}
            with patch.dict(os.environ, environment):
                loader = runpy.run_path(str(Path(__file__).parents[2] / 'scripts/linux/remote-data-plane-agent.py'))
                agent = loader['start'].__globals__
                deployment = {'id': 'qa-1', 'state': 'RUNNING', 'environment': 'qa', 'runtimeGeneration': 'one'}
                application = agent['APP_ROOT'] / deployment['id'] / 'application'
                application.mkdir(parents=True)
                (application / 'project.json').touch()
                first, second = Mock(pid=1234), Mock(pid=1235)
                first.poll.return_value = second.poll.return_value = None
                with patch.object(subprocess, 'Popen', side_effect=[first, second]) as launch, \
                        patch.dict(agent, {'json_call': Mock()}), patch('os.killpg', create=True) as kill_group:
                    # The stopped worker exits once signalled (a stop now polls for the exit).
                    first.poll.side_effect = lambda: 0 if (first.terminate.called or kill_group.called) else None
                    agent['reconcile']([deployment])
                    self.assertEqual(launch.call_args.args[0], [str(root / 'runtime/mina-runtime'),
                        '--application', str(application), '--environment', 'qa'])
                    agent['reconcile']([deployment])
                    self.assertEqual(launch.call_count, 1)
                    marker = Path(launch.call_args.kwargs['env']['MINA_WORKER_HEARTBEAT_FILE'])
                    marker.touch()
                    old = time.time() - 60
                    os.utime(marker, (old, old))
                    agent['reconcile']([deployment])
                    stalled = agent['json_call'].call_args.args[2]
                    self.assertEqual((stalled['state'], stalled['health']['status']), ('RUNNING', 'UNRESPONSIVE'))
                    agent['reconcile']([{**deployment, 'runtimeGeneration': 'two'}])
                    self.assertEqual(launch.call_count, 2)
                    self.assertFalse(marker.exists())
                    if os.name == 'posix':
                        kill_group.assert_called_once()
                    else:
                        first.terminate.assert_called_once()
                    second.poll.return_value = 1
                    agent['reconcile']([{**deployment, 'runtimeGeneration': 'two'}])
                    # A crashed worker is restarted after a backoff (final review, 19 December 2026);
                    # it is FAILED only after MAX_CRASH_RESTARTS (scripts/tests/test_final_linux_agent.py).
                    crashed = agent['json_call'].call_args.args[2]
                    self.assertEqual((crashed['state'], crashed['health']['status']), ('RUNNING', 'DEGRADED'))
                    self.assertIn('restart 1 of', crashed['message'])
                    self.assertEqual(crashed['runtimeGeneration'], 'two')

    def test_control_plane_ignores_agent_reports_for_previous_generation(self):
        current = {'id': 'deployment', 'dataPlaneId': 'qa', 'state': 'RUNNING', 'runtimeGeneration': 'two'}
        with patch.object(control_plane, 'require_runtime_agent'), patch.object(control_plane, 'read_json', return_value=[current]), \
                patch.object(control_plane, 'write_json') as write:
            result = control_plane.agent_deployment_report('qa', 'deployment', None,
                                                           {'runtimeGeneration': 'one', 'state': 'FAILED'})
        self.assertEqual(result['state'], 'RUNNING')
        write.assert_not_called()

    def test_agent_heartbeat_reports_real_host_capacity(self):
        with tempfile.TemporaryDirectory() as folder:
            agent = PythonAgent(Settings('https://control.example', 'agent-key', 'remote-host', state_dir=Path(folder)))
            sent = []
            async def request(_method, _path, **kwargs): sent.append(kwargs['json'])
            agent._request = request
            asyncio.run(agent._heartbeat())
            self.assertIn('diskFreeBytes', sent[0]['telemetry']['system'])
            self.assertEqual(sent[0]['processCount'], 0)
            asyncio.run(agent.close())

    def test_local_agent_log_tail_is_bounded(self):
        deployment_id = '11111111-2222-3333-4444-555555555555'
        with tempfile.TemporaryDirectory() as folder:
            agent = PythonAgent(Settings('https://control.example', 'agent-key', 'remote-host', state_dir=Path(folder)))
            directory = agent._deployment_dir(deployment_id)
            directory.mkdir()
            (directory / 'instance-1.log').write_text(''.join(f'line {index}\n' for index in range(400)), encoding='utf-8')
            logs = agent._local_logs(deployment_id, 1)
            self.assertEqual(len(logs[0]['lines']), 200)
            self.assertEqual(logs[0]['lines'][-1], 'line 399')
            asyncio.run(agent.close())

    def test_control_plane_exposes_undeploy_tombstone_to_agent(self):
        record = {'id': '11111111-2222-3333-4444-555555555555', 'dataPlaneId': 'remote-host',
                  'state': 'UNDEPLOYED'}
        with patch.object(control_plane, 'deployment_inventory', return_value=[record]), \
             patch.object(control_plane, 'package_inventory', return_value=[]), \
             patch.object(control_plane, 'deployment_secret_values', return_value={}):
            self.assertEqual(control_plane.agent_deployment_record('remote-host')[0]['state'], 'UNDEPLOYED')

    def test_bootstrap_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, 'Unsafe Python package path'):
                extract_python_package(package_bytes(unsafe=True), Path(folder) / 'work')

    def test_local_agent_launches_python_entry_and_keeps_secrets_out_of_arguments(self):
        class Process:
            pid = 12345
            returncode = None
            # A stop polls for the exit (final review, 19 December 2026: graceful drain).
            def poll(self): return self.returncode
            def terminate(self): self.returncode = 0
            def kill(self): self.returncode = -9
            def wait(self, timeout=None): return 0
        with tempfile.TemporaryDirectory() as folder:
            settings = Settings('https://control.example', 'agent-key', 'remote-host', state_dir=Path(folder))
            agent = PythonAgent(settings)
            captured, reported = [], []
            async def package(_item): return package_bytes(), ''
            async def report(_item, **values): reported.append(values)
            agent._package, agent._report = package, report
            item = {'id': '11111111-2222-3333-4444-555555555555', 'applicationId': 'orders',
                    'packageId': 'orders:1.0.0', 'state': 'RUNNING', 'environment': 'dev',
                    'starterStates': {'main': 'STARTED'}, 'desiredInstances': 1,
                    'runtimeLookups': {'revision':0,'tables':{}},
                    'secrets': {'database.password': 'redacted-in-test'}}
            with patch('administrator.agent.main.subprocess.Popen', side_effect=lambda *args, **kwargs: (captured.append((args, kwargs)) or Process())):
                asyncio.run(agent._reconcile_local(item))
            args, options = captured[0]
            self.assertEqual(args[0][1:3], ['-m', 'application.main'])
            self.assertNotIn('redacted-in-test', str(args))
            self.assertEqual(options['env']['MINA_ENABLED_STARTERS'], '["main"]')
            self.assertEqual(options['env']['FABRIC_ENABLED_STARTERS'], '["main"]')
            self.assertEqual(options['env']['FABRIC_SECRET_FILE'], options['env']['MINA_SECRET_FILE'])
            self.assertEqual(options['env']['FABRIC_ENVIRONMENT'], 'dev')
            self.assertEqual(reported[0]['state'], 'RUNNING')
            marker = Path(options['env']['MINA_WORKER_HEARTBEAT_FILE'])
            marker.touch()
            old = time.time() - 60
            os.utime(marker, (old, old))
            async def reconcile_changed():
                await agent._reconcile_local(item)
                self.assertEqual(reported[-1]['health'], 'UNRESPONSIVE')
                item['runtimeLookups'] = {'revision':1,'tables':{'Codes':{'A':'One'}}}
                await agent._reconcile_local(item)
                self.assertEqual(json.loads(Path(options['env']['MINA_LOOKUP_FILE']).read_text()),item['runtimeLookups'])
                self.assertEqual(len(captured),1)
                item['starterStates']['main'] = 'STOPPED'
                await agent._reconcile_local(item)
            with patch('administrator.agent.main.subprocess.Popen', side_effect=lambda *args, **kwargs: (captured.append((args, kwargs)) or Process())):
                asyncio.run(reconcile_changed())
            self.assertEqual(len(captured), 2, 'unchanged configuration should reuse the process; a starter change should restart it')
            self.assertEqual(captured[-1][1]['env']['MINA_ENABLED_STARTERS'], '[]')
            self.assertFalse(marker.exists())
            self.assertEqual(captured[-1][1]['env']['FABRIC_ENABLED_STARTERS'], '[]')
            asyncio.run(agent.close())


if __name__ == '__main__':
    unittest.main()
