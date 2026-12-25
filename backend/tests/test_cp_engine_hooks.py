"""Control Plane runtime hooks in the exported Python engine.

Covers ``application/runtime_ops.py`` (intake controls, circuit breaker,
failed-job capture, status) and the ``--replay-file`` entry point of an
exported archive, run as a real subprocess.
"""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
import zipfile

from app.models import Project
from app.raw_python import engine_python_files

SUPPORT = Path(__file__).resolve().parents[1] / 'app' / 'raw_python_support' / 'runtime_ops.py'
_spec = importlib.util.spec_from_file_location('mina_runtime_ops_under_test', SUPPORT)
ops_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ops_module)
RuntimeOps = ops_module.RuntimeOps


class Clock:
    def __init__(self):
        self.value = 1000.0

    def __call__(self):
        return self.value


def task(identity, steps, kind='subtask'):
    return {'id': identity, 'name': identity, 'kind': kind,
            'activities': [{'id': name, 'name': name, 'type': activity, 'config': config} for name, activity, config in steps],
            'transitions': [{'id': f'{a[0]}-{b[0]}', 'source': a[0], 'target': b[0]} for a, b in zip(steps, steps[1:])]}


def archive(folder, project):
    package = Path(folder, 'fixture.pympkg')
    with zipfile.ZipFile(package, 'w') as output:
        for path, data in engine_python_files(project.model_dump(), {'local': []}).items():
            output.writestr(path, data)
    return package


def clean_environment(**extra):
    env = {key: value for key, value in os.environ.items()
           if key not in ('PYTHONPATH', 'MINA_DEPLOYMENT_ID', 'MINA_ENABLED_STARTERS', 'MINA_SECRET_FILE', 'MINA_SECRET_VALUES',
                          'MINA_CONTROL_FILE', 'MINA_FAILED_JOBS_DIR', 'MINA_RUNTIME_STATUS_FILE')}
    env.update(extra)
    return env


class RuntimeOpsUnitTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.control = self.root / 'controls.json'
        self.ops = RuntimeOps(str(self.control), str(self.root / 'failed'), str(self.root / 'status.json'), 'w-1')
        self.clock = Clock()
        self.ops._clock = self.clock

    def tearDown(self):
        self.folder.cleanup()

    def set_controls(self, starters, revision=1):
        self.control.write_text(json.dumps({'revision': revision, 'starters': starters}), encoding='utf-8')
        os.utime(self.control, (time.time() + revision, time.time() + revision))  # distinct mtime per revision
        self.clock.value += 5  # past the refresh interval

    def test_inert_without_environment(self):
        ops = RuntimeOps()
        self.assertIsNone(ops.try_admit('orders'))
        ops.release('orders', False)
        ops.capture_failure(object(), None, {'a': 1}, object(), 'task')  # no directory: nothing written
        asyncio.run(asyncio.wait_for(ops.admit('orders'), 1))

    def test_pause_concurrency_and_rate_limits(self):
        self.set_controls({'orders': {'paused': True}})
        self.assertEqual(self.ops.try_admit('orders', 'http_listener')[:2], ('paused', 503))
        self.set_controls({'orders': {'maxConcurrent': 2}}, 2)
        self.assertIsNone(self.ops.try_admit('orders'))
        self.assertIsNone(self.ops.try_admit('orders'))
        self.assertEqual(self.ops.try_admit('orders')[:2], ('concurrency-limit', 503))
        self.ops.release('orders', True)
        self.assertIsNone(self.ops.try_admit('orders'))
        self.set_controls({'orders': {'ratePerMinute': 60}}, 3)
        self.assertIsNone(self.ops.try_admit('orders'))
        blocked = self.ops.try_admit('orders')
        self.assertEqual(blocked[:2], ('rate-limit', 429))  # 60/min: one job per second
        self.assertAlmostEqual(blocked[2], 1.0, places=3)
        self.clock.value += 1.5
        self.assertIsNone(self.ops.try_admit('orders'))
        status = self.ops.status()['starters']['orders']
        self.assertEqual((status['inFlight'], status['admitted'], status['rejected']), (4, 5, 3))
        self.assertEqual(self.ops.status()['controlRevision'], 3)

    def test_nothing_received_refunds_the_admission(self):
        self.set_controls({'orders': {'ratePerMinute': 60}})
        self.assertIsNone(self.ops.try_admit('orders'))
        self.ops.release('orders', None)
        self.assertIsNone(self.ops.try_admit('orders'))
        self.assertEqual(self.ops.status()['starters']['orders']['admitted'], 1)

    def test_circuit_breaker_opens_half_opens_and_closes(self):
        self.set_controls({'orders': {'breaker': {'failureThreshold': 2, 'cooldownSeconds': 30}}})
        for _ in range(2):
            self.assertIsNone(self.ops.try_admit('orders'))
            self.ops.release('orders', False)
        self.assertEqual(self.ops.try_admit('orders')[:2], ('circuit-open', 503))
        self.clock.value += 31
        self.assertIsNone(self.ops.try_admit('orders'))  # half-open trial
        self.assertEqual(self.ops.try_admit('orders')[0], 'circuit-half-open')
        self.ops.release('orders', False)  # trial failed: open again
        self.assertEqual(self.ops.status()['starters']['orders']['breaker'], 'OPEN')
        self.clock.value += 31
        self.assertIsNone(self.ops.try_admit('orders'))
        self.ops.release('orders', True)
        state = self.ops.status()['starters']['orders']
        self.assertEqual((state['breaker'], state['breakerTrips']), ('CLOSED', 2))

    def test_admit_waits_while_paused_and_resumes(self):
        self.ops._clock = time.monotonic
        self.control.write_text(json.dumps({'revision': 1, 'starters': {'timer': {'paused': True}}}), encoding='utf-8')

        async def scenario():
            waiter = asyncio.create_task(self.ops.admit('timer', 'timer'))
            await asyncio.sleep(0.3)
            self.assertFalse(waiter.done())
            self.assertEqual(json.loads((self.root / 'status.json').read_text())['starters']['timer']['waitingFor'], 'paused')
            self.control.write_text(json.dumps({'revision': 2, 'starters': {}}), encoding='utf-8')
            os.utime(self.control, (time.time() + 5, time.time() + 5))
            await asyncio.wait_for(waiter, 5)
        asyncio.run(scenario())

    def test_failed_job_capture_bounds_and_encodes_input(self):
        class Result:
            status, correlation_id, run_id, duration_ms = 'failed', 'order-7', 'run-1', 12.5
            logs = [{'level': 'ERROR', 'kind': 'activity', 'message': 'Partner rejected', 'activityId': 'send', 'faultCode': 'E42'}]

        class Item:
            id, name, type = 'orders', 'Orders', 'jms'
        self.ops.capture_failure(Item(), Item(), {'order': 7}, Result(), 'event')
        self.ops.capture_failure(Item(), Item(), b'\x00binary', Result(), 'event')
        self.ops.capture_failure(Item(), Item(), 'x' * (ops_module.MAX_FAILED_INPUT_BYTES + 10), Result(), 'event')
        records = [json.loads(path.read_text(encoding='utf-8')) for path in sorted((self.root / 'failed').glob('*.json'))]
        self.assertEqual(len(records), 3)
        first = next(r for r in records if r.get('inputEncoding') == 'json')
        self.assertEqual((first['input'], first['correlationId'], first['entryActivityId'], first['mode']), ({'order': 7}, 'order-7', 'orders', 'event'))
        self.assertEqual(first['fault'], {'message': 'Partner rejected', 'activityId': 'send', 'faultCode': 'E42'})
        binary = next(r for r in records if r.get('inputEncoding') == 'base64')
        self.assertEqual(RuntimeOps.decode_input(binary), b'\x00binary')
        self.assertTrue(next(r for r in records if r.get('inputTruncated'))['input'] is None)
        with unittest.mock.patch.object(ops_module, 'MAX_FAILED_JOB_FILES', 2):
            self.ops.capture_failure(Item(), Item(), {}, Result(), 'event')
        self.assertEqual(len(list((self.root / 'failed').glob('*.json'))), 2)

    def test_jobs_that_end_while_the_breaker_is_open_do_not_trip_or_close_it(self):
        self.set_controls({'orders': {'breaker': {'failureThreshold': 2, 'cooldownSeconds': 30}}})
        for _ in range(6):
            self.assertIsNone(self.ops.try_admit('orders'))
        for _ in range(5):
            self.ops.release('orders', False)
        self.clock.value += 20
        self.ops.release('orders', True)  # a slow job from before the outage
        state = self.ops.status()['starters']['orders']
        self.assertEqual((state['breaker'], state['breakerTrips'], state['breakerRetryInSeconds']), ('OPEN', 1, 10.0))
        self.clock.value += 11
        self.assertIsNone(self.ops.try_admit('orders'))
        self.ops.release('orders', True)
        self.assertEqual(self.ops.status()['starters']['orders']['breaker'], 'CLOSED')

    def test_removing_the_breaker_admits_work_at_once(self):
        self.set_controls({'orders': {'breaker': {'failureThreshold': 1, 'cooldownSeconds': 3600}}})
        self.assertIsNone(self.ops.try_admit('orders'))
        self.ops.release('orders', False)
        self.assertEqual(self.ops.try_admit('orders')[0], 'circuit-open')
        self.set_controls({'orders': {'maxConcurrent': 5}}, 2)
        self.assertIsNone(self.ops.try_admit('orders'))
        self.assertEqual(self.ops.status()['starters']['orders']['breaker'], 'CLOSED')

    def test_input_that_is_not_valid_unicode_or_json_is_still_recorded(self):
        class Result:
            status, correlation_id, run_id, duration_ms = 'failed', 'c', 'r', 1
            logs = [{'level': 'ERROR', 'message': 'Bad text \ud800'}]

        class Item:
            id, name, type = 'orders', 'Orders', 'http_listener'
        self.ops.capture_failure(Item(), Item(), {'text': 'a\ud800b', 'amount': float('nan')}, Result(), 'entry')
        path, = (self.root / 'failed').glob('*.json')

        def refuse(name):
            raise AssertionError(name)
        record = json.loads(path.read_text(encoding='utf-8'), parse_constant=refuse)
        self.assertEqual(record['input'], {'text': 'a?b', 'amount': 'NaN'})
        self.assertEqual(record['inputLossy'], ['invalid Unicode', 'non-finite number'])
        self.assertEqual(record['fault'], {'message': 'Bad text ?'})
        with unittest.mock.patch.object(RuntimeOps, 'encode_input', side_effect=RuntimeError('unexpected')), \
                self.assertLogs('mina.python', 'WARNING'):
            self.ops.capture_failure(Item(), Item(), {}, Result(), 'entry')  # reported, never raised


class ExportedEngineHookTests(unittest.TestCase):
    def project(self):
        timer = task('nightly', [('tick', 'timer', {'operation': 'schedule', 'scheduleMode': 'interval', 'runOnceOnLocalStart': True,
                                                    'repeatEnabled': False, 'interval': 1, 'unit': 'seconds'}),
                                 ('reject', 'throw', {'message': 'Partner endpoint rejected the batch', 'code': 'PARTNER_DOWN'}),
                                 ('end', 'end', {})], 'starter')
        echo = task('echo', [('start', 'start', {}), ('end', 'end', {'inputMappings': {'word': '${input.word}'}})])
        return Project.model_validate({'id': 'hooks', 'name': 'Hooks', 'tasks': [timer, echo]})

    def test_failed_timer_job_is_captured_and_replayed(self):
        with tempfile.TemporaryDirectory() as folder:
            package = archive(folder, self.project())
            failed = Path(folder, 'failed')
            result = subprocess.run([sys.executable, str(package), '--environment', 'local'], cwd=folder, capture_output=True,
                                    text=True, timeout=60, env=clean_environment(MINA_FAILED_JOBS_DIR=str(failed)))
            self.assertEqual(result.returncode, 0, result.stderr)
            records = list(failed.glob('*.json'))
            self.assertEqual(len(records), 1, result.stderr)
            job = json.loads(records[0].read_text(encoding='utf-8'))
            self.assertEqual((job['taskId'], job['starterType'], job['entryActivityId'], job['mode']), ('nightly', 'timer', 'tick', 'event'))
            self.assertIn('Partner endpoint rejected', job['fault']['message'])
            replay = subprocess.run([sys.executable, str(package), '--environment', 'local', '--replay-file', str(records[0])],
                                    cwd=folder, capture_output=True, text=True, timeout=60, env=clean_environment())
            self.assertEqual(replay.returncode, 4, replay.stderr)
            report = json.loads(replay.stdout.strip().splitlines()[-1])
            self.assertEqual(report['status'], 'failed')
            self.assertIn('Partner endpoint rejected', report['fault']['message'])
            request = Path(folder, 'echo.json')
            request.write_text(json.dumps({'taskId': 'echo', 'mode': 'task', 'inputEncoding': 'json', 'input': {'word': 'order'}}), encoding='utf-8')
            replay = subprocess.run([sys.executable, str(package), '--environment', 'local', '--replay-file', str(request)],
                                    cwd=folder, capture_output=True, text=True, timeout=60, env=clean_environment())
            self.assertEqual(replay.returncode, 0, replay.stderr)
            report = json.loads(replay.stdout.strip().splitlines()[-1])
            self.assertEqual((report['status'], report['output']), ('completed', {'word': 'order'}))

    def test_paused_timer_takes_no_work_and_reports_status(self):
        project = self.project()
        project.tasks[0].activities[0].config['repeatEnabled'] = True
        # Windows can hold the killed engine's archive handle for a moment after exit.
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            package = archive(folder, project)
            control, status, failed = Path(folder, 'controls.json'), Path(folder, 'status.json'), Path(folder, 'failed')
            control.write_text(json.dumps({'revision': 9, 'starters': {'nightly': {'paused': True, 'reason': 'blackout'}}}), encoding='utf-8')
            process = subprocess.Popen([sys.executable, str(package), '--environment', 'local'], cwd=folder,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       env=clean_environment(MINA_CONTROL_FILE=str(control), MINA_RUNTIME_STATUS_FILE=str(status),
                                                             MINA_FAILED_JOBS_DIR=str(failed), MINA_INSTANCE_ID='w-1'))
            try:
                deadline, document = time.time() + 30, None
                while time.time() < deadline:
                    try:
                        document = json.loads(status.read_text(encoding='utf-8'))
                        if document['starters'].get('nightly', {}).get('waitingFor') == 'paused':
                            break
                    except (OSError, ValueError, KeyError):
                        pass
                    time.sleep(0.2)
                self.assertEqual(document['starters']['nightly']['waitingFor'], 'paused', document)
                self.assertEqual((document['controlRevision'], document['instanceId']), (9, 'w-1'))
                time.sleep(1.5)
                self.assertFalse(list(failed.glob('*.json')), 'a paused timer must not run jobs')
            finally:
                process.kill()
                process.wait(timeout=10)


if __name__ == '__main__':
    unittest.main()
