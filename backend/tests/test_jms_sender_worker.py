import shutil
import asyncio
import subprocess
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from app import java_bridge as bridge
from app.models import Project
from app.runtime import WorkflowRuntime


@unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK required')
class JmsSenderWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.classes = Path(cls.folder.name)
        root = Path(__file__).resolve().parents[2]
        subprocess.run(['javac', '-encoding', 'UTF-8', '-d', str(cls.classes),
            str(root / 'java-bridge/src/com/mina/bridge/MinaJavaBridge.java'),
            str(Path(__file__).parent / 'fixtures/FakeJmsFactory.java')], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        bridge.close_jms_senders(force=True)
        cls.folder.cleanup()

    def setUp(self):
        self.cp = patch.object(bridge, '_classpath', return_value=(str(self.classes), []))
        self.java = patch.object(bridge, '_java_executable', return_value=shutil.which('java'))
        self.cp.start(); self.java.start()
        self.config = {'connectionFactoryClass': 'fixture.FakeJmsFactory', 'serverUrl': 'fake',
                       'username': 'test', 'password': 'test', '_executionScope': 'debug-one'}

    def tearDown(self):
        bridge.close_jms_senders(force=True)
        self.cp.stop(); self.java.stop()

    def test_reuses_connection_and_producer_and_resets_delivery_options(self):
        with patch.object(bridge, '_start_jms_sender', wraps=bridge._start_jms_sender) as start:
            first = bridge.execute_jms(self.config, 'send', 'queue', 'one', {'deliveryMode': 'Non-Persistent', 'priority': 8, 'expiration': 99})
        self.assertEqual(start.call_args.args[1], bridge.jms_values(self.config))
        second = bridge.execute_jms(self.config, 'send', 'queue', 'two')
        self.assertFalse(first['senderReused'])
        self.assertTrue(second['senderReused'])
        self.assertEqual(first['messageId'], '1:1:1:1:8:99:one')
        self.assertEqual(second['messageId'], '1:1:2:2:4:0:two')
        self.assertIn('providerSendMs', second)
        self.assertGreaterEqual(second['sessionWaitMs'], 0)

    def test_batch_get_reuses_connection_but_closes_each_consumer_and_resets_selector(self):
        first=bridge.execute_jms(self.config,'receive','queue',options={'maxMessages':2,'receiveTimeout':1000,'messageSelector':'first'})
        second=bridge.execute_jms(self.config,'receive','queue',options={'maxMessages':2,'receiveTimeout':1000,'messageSelector':'first'})
        self.assertEqual(first['count'],2);self.assertEqual(second['count'],2)
        self.assertTrue(second['receiverReused'])
        self.assertTrue(first['body'].startswith('1:1:0:queue:first:'))
        self.assertTrue(second['body'].startswith('1:2:1:queue:first:'))
        self.assertNotEqual(first['messages'][0]['body'],first['messages'][1]['body'])
        self.assertEqual(len(bridge._jms_senders),1)
        selected=bridge.execute_jms(self.config,'receive','another',options={'maxMessages':2,'receiveTimeout':1000,'messageSelector':'second'})
        self.assertTrue(selected['body'].startswith('1:1:0:another:second:'))
        self.assertEqual(len(bridge._jms_senders),2)

    def test_receive_failure_is_not_replayed_and_sender_pool_is_independent(self):
        bridge.execute_jms(self.config,'send','queue','one')
        with self.assertRaises(bridge.JavaBridgeError):
            bridge.execute_jms(self.config,'receive','FAIL',options={'maxMessages':2,'receiveTimeout':1000})
        self.assertEqual(len(bridge._jms_senders),1)
        output=bridge.execute_jms(self.config,'send','queue','two')
        self.assertTrue(output['senderReused'])

    def test_run_jobs_reuse_sender_and_application_stop_is_isolated(self):
        config = {key: value for key, value in self.config.items() if key != '_executionScope'}
        project = Project(id='run-app', name='Run app', resources=[{
            'id': 'ems', 'name': 'EMS', 'type': 'ems', 'config': {**config, 'mode': 'external'}}],
            tasks=[{'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': [
                {'id': 'start', 'name': 'Start', 'type': 'start'},
                {'id': 'send', 'name': 'Send', 'type': 'ems', 'config': {
                    'operation': 'send', 'resourceId': 'ems', 'destination': 'queue', 'message': 'hello'}},
                {'id': 'end', 'name': 'End', 'type': 'end'}],
                'transitions': [{'id': 'a', 'source': 'start', 'target': 'send'}, {'id': 'b', 'source': 'send', 'target': 'end'}]}])
        runtime = WorkflowRuntime()
        async def exercise():
            async def run(item):
                result = await runtime.run(item.tasks[0], {}, {r.id: r for r in item.resources}, {}, project=item)
                self.assertEqual(result.status, 'completed', result.logs)
                return result
            try:
                results = [await run(project) for _ in range(12)]
                self.assertEqual(len({result.run_id for result in results}), 12)
                self.assertEqual(len(bridge._jms_senders), 1)
                worker = next(iter(bridge._jms_senders.values()))['worker']
                other = project.model_copy(update={'id': 'other-app'})
                await run(other)
                self.assertEqual(len(bridge._jms_senders), 2)
                runtime.close_application_senders(project.id)
                self.assertIsNotNone(worker.process.poll())
                self.assertEqual(len(bridge._jms_senders), 1)
                other_worker = next(iter(bridge._jms_senders.values()))['worker']
                await run(other)
                self.assertIs(next(iter(bridge._jms_senders.values()))['worker'], other_worker)
                await run(project)  # Restart creates a fresh sender.
                self.assertEqual(len(bridge._jms_senders), 2)
            finally:
                runtime.close_publishers()
        asyncio.run(exercise())

    def test_failed_send_is_not_replayed_and_next_send_reconnects(self):
        bridge.execute_jms(self.config, 'send', 'queue', 'one')
        with self.assertRaises(bridge.JavaBridgeError):
            bridge.execute_jms(self.config, 'send', 'queue', 'FAIL')
        self.assertFalse(bridge._jms_senders)
        result = bridge.execute_jms(self.config, 'send', 'queue', 'next')
        self.assertFalse(result['senderReused'])
        self.assertEqual(result['messageId'], '1:1:1:2:4:0:next')

    def test_multiple_destinations_share_connection_not_producer(self):
        bridge.execute_jms(self.config, 'send', 'first', 'one')
        second = bridge.execute_jms(self.config, 'send', 'second', 'two')
        third = bridge.execute_jms(self.config, 'send', 'first', 'three')
        self.assertEqual(second['messageId'], '1:2:2:2:4:0:two')
        self.assertEqual(third['messageId'], '1:2:3:2:4:0:three')
        self.assertEqual(len(bridge._jms_senders), 1)

    def test_debug_stop_closes_only_its_scope(self):
        bridge.execute_jms(self.config, 'send', 'queue', 'one')
        other = {**self.config, '_executionScope': 'debug-two'}
        bridge.execute_jms(other, 'send', 'queue', 'two')
        stopped = next(entry['worker'] for entry in bridge._jms_senders.values() if entry['scope'] == 'debug-one')
        bridge.terminate_execution_processes('debug-one')
        self.assertIsNotNone(stopped.process.poll())
        self.assertTrue(bridge.execute_jms(other, 'send', 'queue', 'three')['senderReused'])

    def test_concurrent_sends_share_one_connection_and_keep_results_correlated(self):
        bridge.execute_jms(self.config, 'send', 'queue', 'warmup')
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda index: bridge.execute_jms(self.config, 'send', 'queue', f'body-{index}'), range(40)))
        for index, result in enumerate(results):
            self.assertTrue(result['senderReused'])
            self.assertTrue(result['messageId'].startswith('1:'))  # one connection, a producer per session
            self.assertTrue(result['messageId'].endswith(f':body-{index}'))
        self.assertEqual(len({result['messageId'] for result in results}), 40)
        self.assertEqual(len(bridge._jms_senders), 1)

    def test_slow_confirmation_of_one_job_does_not_hold_up_the_others(self):
        bridge.execute_jms(self.config, 'send', 'queue', 'warmup')
        with ThreadPoolExecutor(max_workers=8) as pool:
            started = time.perf_counter()
            results = list(pool.map(lambda index: bridge.execute_jms(self.config, 'send', 'queue', f'SLOW-{index}'), range(8)))
        self.assertLess(time.perf_counter() - started, 1.6)  # 8 x 300 ms one after another is 2.4 s
        self.assertEqual({result['messageId'].split(':')[0] for result in results}, {'1'})
        self.assertGreater(int(results[-1]['messageId'].split(':')[1]), 1)  # a producer per session

    def test_non_persistent_messages_stay_on_one_session(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda index: bridge.execute_jms(self.config, 'send', 'queue', f'SLOW-{index}',
                                    {'deliveryMode': 'Non-Persistent'}), range(4)))
        self.assertEqual({result['messageId'].split(':')[1] for result in results}, {'1'})

    def test_failed_send_does_not_interrupt_messages_of_other_jobs(self):
        bridge.execute_jms(self.config, 'send', 'queue', 'warmup')
        old = next(iter(bridge._jms_senders.values()))['worker']
        with ThreadPoolExecutor(max_workers=4) as pool:
            slow = [pool.submit(bridge.execute_jms, self.config, 'send', 'queue', f'SLOW-{index}') for index in range(3)]
            time.sleep(.1)
            with self.assertRaises(bridge.JavaBridgeError):
                bridge.execute_jms(self.config, 'send', 'queue', 'FAIL')
            for index, item in enumerate(slow):
                self.assertTrue(item.result(5)['messageId'].endswith(f'SLOW-{index}'))
        self.assertIsNotNone(old.process.poll(), 'the last caller closes the failed sender')
        self.assertFalse(bridge._active_processes.get('debug-one'))
        self.assertFalse(bridge.execute_jms(self.config, 'send', 'queue', 'next')['senderReused'])
