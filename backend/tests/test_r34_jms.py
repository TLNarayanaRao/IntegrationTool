"""EMS and JMS against a real bridge JVM and a small broker: requests, stops, parallel receives, lost parents."""
import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app import java_bridge
from app.faults import MinaFault
from app.models import SharedResource
from app.runtime import WorkflowRuntime
from tests.jms_broker_fixture import Broker
from tests.test_r25_reconnect import Listener

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK required')
class JmsBroker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.classes = Path(cls.folder.name) / 'classes'
        cls.classes.mkdir()
        subprocess.run(['javac', '-nowarn', '-encoding', 'UTF-8', '-d', str(cls.classes), str(ROOT / 'java-bridge/src/com/mina/bridge/MinaJavaBridge.java'),
                        str(ROOT / 'backend/tests/fixtures/jmstcp/Tcp.java')], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def setUp(self):
        for name, value in (('_classpath', lambda config, family: (str(self.classes), [])), ('_java_executable', lambda: shutil.which('java'))):
            patcher = patch.object(java_bridge, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(java_bridge.close_jms_senders, force=True)
        self.broker = Broker()
        self.addCleanup(self.broker.server_close)
        self.addCleanup(self.broker.shutdown)

    def config(self, **more):
        return {'connectionFactoryClass': 'fixture.Tcp$Factory', 'serverUrl': self.broker.url, 'mode': 'external', **more}

    def send(self, body='order-1', destination='q', **options):
        return java_bridge.execute_jms(self.config(), 'send', destination, body, options)

    def listen(self, config, workers=1, **connection):
        return Listener('ems', self.config(**connection), {'operation': 'queue_receiver', 'queue': 'q', 'acknowledgeMode': 'Auto',
                                                           'maxMessages': 1, 'receiveTimeout': 2000, **config}, workers=workers)

    def wait(self, check, seconds=20):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not check():
            time.sleep(.05)
        return check()

    def in_job(self, work, **connection):
        """Run work(act) with one runtime; act(config, scope) is one activity of a job."""
        async def run():
            runtime = WorkflowRuntime()
            resource = SharedResource(id='c', name='C', type='jms', config=self.config(**connection))
            async def act(config, scope=None):
                context = {'resources': {'c': resource}, 'last': None, 'input': {}, 'properties': {}, 'vars': {}, 'context': {'taskId': 't', 'activityId': 'a'},
                           'activities': {}, 'tasks': {}, 'logs': [], '_deliveryScope': set() if scope is None else scope}
                return await runtime.messaging('jms', {'resourceId': 'c', **config}, context)
            try:
                return await work(runtime, act)
            finally:
                await asyncio.to_thread(runtime.close_publishers)
        return asyncio.run(run())


class JmsTests(JmsBroker):
    # --- starters --------------------------------------------------------
    def test_a_request_without_a_reply_activity_runs_once(self):
        self.send(replyTo='answers')
        with self.listen({}) as starter:
            self.assertTrue(self.wait(lambda: len(self.broker.acked) == 1))
            time.sleep(1.5)
        self.assertEqual(starter.jobs, [('order-1', 'completed')])

    def test_stop_keeps_the_messages_of_an_unfinished_auto_batch(self):
        for index in range(3):
            self.send(f'order-{index}')
        with self.listen({'maxMessages': 100, 'receiveTimeout': 30000}) as starter:
            self.assertTrue(self.wait(lambda: self.broker.deliveries >= 3))
        self.assertEqual(starter.jobs, [])
        self.assertTrue(self.wait(lambda: self.broker.depth('q:q') == 3, 5))

    def test_a_full_auto_batch_is_acknowledged_once(self):
        for index in range(3):
            self.send(f'order-{index}')
        with self.listen({'maxMessages': 3, 'receiveTimeout': 20000}) as starter:
            self.assertTrue(self.wait(lambda: starter.jobs))
        self.assertEqual(len(self.broker.acked), 3)
        self.assertEqual(self.broker.depth('q:q'), 0)

    def test_all_sessions_of_a_shared_subscription_connect_with_a_client_id(self):
        with self.listen({'operation': 'topic_subscriber', 'queue': '', 'topic': 'T', 'sharedSubscription': True, 'durable': True,
                          'subscriptionName': 's', 'maxSessions': 3}, workers=3, clientId='orders-app') as starter:
            connected = self.wait(lambda: self.broker.connections == 3)
        self.assertTrue(connected, [line['message'] for line in starter.logs if line.get('level') == 'ERROR'])

    def test_the_listener_ends_with_its_parent(self):
        code = f"""import sys, asyncio
sys.path.insert(0, {str(ROOT / 'backend')!r})
from app import java_bridge
java_bridge._classpath = lambda config, family: ({str(self.classes)!r}, [])
java_bridge._java_executable = lambda: {shutil.which('java')!r}
listener = java_bridge.start_jms_listener({self.config(clientId='app')!r}, 'T', {{'topic': True, 'durable': True, 'subscriptionName': 's'}})
print(asyncio.run(listener.next_event(20))['event'], flush=True); sys.stdin.read()"""
        parent = subprocess.Popen([sys.executable, '-W', 'ignore', '-c', code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                  env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        try:
            self.assertEqual(parent.stdout.readline().strip(), 'listening')
        finally:
            parent.kill(); parent.wait(); parent.stdin.close(); parent.stdout.close()
        self.assertTrue(self.wait(lambda: self.broker.connections == 0, 10), 'the JVM kept its connection and client ID')

    # --- receives inside a job -------------------------------------------
    def test_parallel_jobs_each_receive_a_message(self):
        for index in range(6):
            self.send(f'm{index}')
        async def work(runtime, act):
            async def job(_):
                message = await act({'operation': 'get_queue_message', 'queue': 'q', 'acknowledgeMode': 'Client', 'receiveTimeout': 5000})
                await asyncio.sleep(1)
                await runtime.confirm_messages(message['ackId'])
                return message['body']
            return await asyncio.gather(*map(job, range(6)))  # more than the four warm connections
        self.assertEqual(sorted(self.in_job(work)), [f'm{index}' for index in range(6)])
        self.assertEqual(len(self.broker.acked), 6)

    def test_an_idle_receive_leaves_the_next_message_to_others(self):
        self.send('first')
        async def work(runtime, act):
            first = await act({'operation': 'receive_message', 'destination': 'q', 'receiveTimeout': 5000})
            await asyncio.to_thread(self.send, 'second')
            await asyncio.sleep(1.5)
            waiting = self.broker.depth('q:q'), len(runtime._jms_delivery_listeners)
            return first['body'], waiting, (await act({'operation': 'receive_message', 'destination': 'q', 'receiveTimeout': 5000}))['body'], len(runtime._jms_delivery_listeners)
        self.assertEqual(self.in_job(work), ('first', (1, 1), 'second', 1))

    def test_connecting_is_not_part_of_the_receive_timeout(self):
        self.send()
        async def work(runtime, act):
            scope = set()
            message = await act({'operation': 'get_queue_message', 'queue': 'q', 'acknowledgeMode': 'Client', 'receiveTimeout': 50}, scope)
            await runtime.release_delivery_scope(scope)
            empty = await act({'operation': 'get_queue_message', 'queue': 'other', 'acknowledgeMode': 'Client', 'receiveTimeout': 50})
            return message['body'], empty['received']
        self.assertEqual(self.in_job(work), ('order-1', False))
        self.assertTrue(self.wait(lambda: self.broker.depth('q:q') == 1, 5))

    def test_reply_carries_its_type_and_reports_the_message_id(self):
        async def work(runtime, act):
            async def serve():
                scope = set()
                request = await act({'operation': 'wait_request', 'destination': 'q', 'acknowledgeMode': 'Client', 'receiveTimeout': 8000}, scope)
                return request, await act({'operation': 'reply_message', 'message': 'answer', 'headers': {'JMSType': 'T1'}}, scope)
            server = asyncio.create_task(serve())
            answer = await act({'operation': 'request_reply', 'queue': 'q', 'message': 'ask', 'requestTimeout': 9000, 'temporaryReplyDestination': True})
            return answer, *(await server)
        answer, request, reply = self.in_job(work)
        self.assertEqual((answer['body'], answer['headers']['JMSType']), ('answer', 'T1'))
        self.assertTrue(reply['messageId'] and reply['timestamp'])
        self.assertNotIn('[', request['replyTo'])

    def test_reply_to_is_a_plain_name_and_a_jndi_name_is_looked_up(self):
        async def work(runtime, act):
            await act({'operation': 'send_message', 'destination': 'jms/queue/Orders', 'message': 'x', 'replyTo': 'jms/queue/Replies'})
            return await act({'operation': 'get_queue_message', 'queue': 'jms/queue/Orders', 'receiveTimeout': 5000})
        message = self.in_job(work, connectionFactoryType='JNDI', jndiContextFactory='fixture.Tcp$Ctx', jndiProviderUrl=self.broker.url,
                              connectionFactory='cf', jndiDestination='true')
        self.assertEqual(message['replyTo'], 'phys.Replies')

    def test_missing_names_and_broken_properties_are_reported(self):
        async def work(runtime, act):
            for config in ({'operation': 'send_message', 'destination': ' ', 'message': 'x'},
                           {'operation': 'get_queue_message', 'queue': ''},
                           {'operation': 'send_message', 'destination': 'q', 'message': 'x', 'dynamicProperties': '{"region": "EU",}'}):
                with self.subTest(config), self.assertRaises(MinaFault) as caught:
                    await act(config)
                self.assertEqual(caught.exception.fault_type, 'JMSInvalidInputException')
        self.in_job(work)
        self.assertEqual(self.broker.depth('q:q'), 0)

    def test_an_exhausted_java_heap_is_named(self):
        with self.assertRaisesRegex(java_bridge.JavaBridgeError, r'out of memory .*16 MB.*maximum heap'):
            java_bridge.execute_jms(self.config(jvmMaximumHeapMb=16, jvmInitialHeapMb=16), 'send', 'q', 'a' * (12 << 20))

    def test_a_trust_store_without_its_password_says_so(self):
        store = Path(self.folder.name) / 'trust.p12'
        def keytool(*arguments):
            subprocess.run(['keytool', *arguments, '-storepass', 'changeit'], check=True, capture_output=True)
        keytool('-genkeypair', '-alias', 'ca', '-keyalg', 'EC', '-dname', 'CN=localhost', '-keystore', str(store), '-storetype', 'PKCS12')
        with self.assertRaisesRegex(java_bridge.JavaBridgeError, 'trust store password'):
            java_bridge.test_jms(self.config(sslEnabled=True, sslTrustedCertificates=str(store)))
        java_bridge.test_jms(self.config(sslEnabled=True, sslTrustedCertificates=str(store), sslTrustStorePassword='changeit'))


class MemoryBrokerTests(unittest.TestCase):
    def test_an_auto_request_is_confirmed_when_the_job_succeeds(self):
        async def run():
            runtime = WorkflowRuntime()
            resource = SharedResource(id='c', name='C', type='ems', config={'mode': 'memory'})
            def context(scope):
                return {'resources': {'c': resource}, 'last': None, 'input': {}, 'properties': {}, 'vars': {}, 'context': {}, 'activities': {},
                        'tasks': {}, 'logs': [], '_deliveryScope': scope}
            await runtime.messaging('ems', {'resourceId': 'c', 'operation': 'send', 'queue': 'q', 'message': 'x', 'replyTo': 'answers'}, context(set()))
            scope = set()
            receive = {'resourceId': 'c', 'operation': 'queue_receiver', 'queue': 'q', 'acknowledgeMode': 'Auto'}
            first = await runtime.messaging('ems', receive, context(scope))
            await runtime.confirm_auto_deliveries(scope)
            await runtime.release_delivery_scope(scope)
            return first['body'], (await runtime.messaging('ems', receive, context(set())))['received']
        self.assertEqual(asyncio.run(run()), ('x', False))


if __name__ == '__main__':
    unittest.main()
