"""No message is dropped when a receive fails, a job is stopped or an application shuts down."""
import asyncio
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app import amqp, email_connectors, signals
from app.kafka_client import KafkaSession
from app.models import Activity, Project, SharedResource
from app.runtime import WorkflowRuntime
from tests import reconnect_fixtures as fixtures
from tests.test_execution_parity_matrix import clean_environment, export_files, write_files


def context(kind, config, **extra):
    return {'resources': {'link': SharedResource(id='link', type=kind, name='Link', config=config)}, 'input': {}, 'last': {},
            'properties': {}, 'vars': {}, 'context': {}, 'logs': [], '_deliveryScope': set(), **extra}


async def stopped(work, after):
    """Cancel the work once `after` holds."""
    job = asyncio.ensure_future(work)
    while not after():
        if job.done():
            job.result()
            raise AssertionError('the work ended too early')
        await asyncio.sleep(.02)
    job.cancel()
    try:
        await job
    except asyncio.CancelledError:
        return
    raise AssertionError('the work was not cancelled')


class KafkaMessages(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        try:
            self.cluster = fixtures.KafkaCluster(brokers=1, partitions=1)
        except (RuntimeError, AttributeError) as error:
            self.skipTest(str(error))
        self.addCleanup(self.cluster.close)
        self.config = {'bootstrapServers': self.cluster.servers, 'mode': 'external'}
        self.runtime = WorkflowRuntime()
        self.addCleanup(self.runtime.close_publishers)

    def produce(self, *bodies):
        from confluent_kafka import Producer
        producer = Producer({'bootstrap.servers': self.cluster.servers})
        for body in bodies:
            producer.produce('orders', body, partition=0)
        self.assertEqual(producer.flush(20), 0)

    def receive(self, ctx=None, **options):
        return self.runtime.messaging('kafka', {'resourceId': 'link', 'operation': 'receive', 'topic': 'orders', 'groupId': 'g', 'timeout': 3,
                                                'maxMessages': 10, 'sessionTimeoutMs': 6000, 'heartbeatIntervalMs': 500, **options},
                                      ctx or context('kafka', self.config))

    @staticmethod
    def bodies(output):
        return [item['data'] for item in output['messages']]

    async def test_records_read_before_a_bad_one_reach_the_job(self):
        for name, extra in (('receive in a job', {}), ('starter', {'_listenerLoop': 'one'})):
            with self.subTest(name):
                group = {'groupId': name.replace(' ', '-'), 'enableAutoCommit': True, 'valueDeserializer': 'JSON'}
                if name == 'receive in a job':
                    self.produce(b'1', b'2', b'{bad', b'3')
                ctx = context('kafka', self.config, **extra)
                found, failures = [], 0
                for _ in range(20):
                    try:
                        found += self.bodies(await self.receive(ctx, **group))
                    except Exception:
                        failures += 1
                    if len(found) >= 3 or failures > 1:
                        break
                self.assertEqual((found, failures), ([1, 2, 3], 1))

    async def test_a_stopped_receive_takes_no_record(self):
        await self.stop_while_waiting()

    async def test_a_stopped_starter_takes_no_record(self):
        await self.stop_while_waiting(_listenerLoop='one', _eventReceive=True)

    async def stop_while_waiting(self, **extra):
        group, runtime, began = {'groupId': 'stop', 'enableAutoCommit': True}, self.runtime, time.monotonic()
        await stopped(self.receive(context('kafka', self.config, **extra), timeout=6, **group), lambda: time.monotonic() - began > 4.5)
        self.produce(b'after the stop')
        await asyncio.sleep(2)  # the thread of the stopped receive reads the record meanwhile
        while runtime._pending_receives:
            await asyncio.sleep(.05)
        await asyncio.to_thread(runtime.close_listener_clients)
        self.assertEqual(self.bodies(await self.receive(timeout=5, **group)), ['after the stop'])

    async def test_a_partition_that_moved_during_a_long_job_is_read_after_it_returns(self):
        """A session pauses its partitions while a job runs. One of them goes to another application and comes back."""
        from confluent_kafka import Consumer, Producer, TopicPartition
        cluster = fixtures.KafkaCluster(brokers=1, partitions=2)
        self.addCleanup(cluster.close)
        common = {'bootstrap.servers': cluster.servers, 'group.id': 'moving', 'auto.offset.reset': 'earliest', 'session.timeout.ms': 6000,
                  'heartbeat.interval.ms': 300, 'enable.auto.commit': False, 'enable.auto.offset.store': False}
        session = KafkaSession(Consumer(common), ['orders'], topic_partition=TopicPartition)
        self.addCleanup(session.close)
        producer = Producer({'bootstrap.servers': cluster.servers})

        def send(name):
            for partition in (0, 1):
                producer.produce('orders', f'{name}-{partition}'.encode(), partition=partition)
            self.assertEqual(producer.flush(20), 0)

        def read(*wanted):
            missing, end = set(wanted), time.monotonic() + 12
            while missing and time.monotonic() < end:
                for message in session.receive(10, .3, 10):
                    missing.discard(message.value().decode())
                    held.append(message)
            self.assertEqual(missing, set())

        def scenario():
            send('one')
            read('one-0', 'one-1')
            other = Consumer(common)
            try:
                other.subscribe(['orders'])
                end = time.monotonic() + 15
                while not other.assignment() and time.monotonic() < end:  # the job of the session still runs
                    other.poll(.1)
                self.assertEqual(len(other.assignment()), 1)
                session.receive(10, .3, 10)  # the job ended; the session reads the partition that it kept
            finally:
                other.close()
            end = time.monotonic() + 15
            while len(session._consumer.assignment()) < 2 and time.monotonic() < end:
                session.receive(10, .1, 10)
            send('two')
            read('two-0', 'two-1')
        held = []
        await asyncio.to_thread(scenario)
    def stored(self):
        from confluent_kafka import Consumer, TopicPartition
        consumer = Consumer({'bootstrap.servers': self.cluster.servers, 'group.id': 'count'})
        try:
            return consumer.get_watermark_offsets(TopicPartition('orders', 0), timeout=10)[1]
        finally:
            consumer.close()

    async def test_queued_records_survive_a_shutdown_during_a_short_outage(self):
        self.config['clientProperties'] = {'reconnect.backoff.max.ms': 300}
        send = {'resourceId': 'link', 'operation': 'publish', 'topic': 'orders', 'partitionId': 0}
        await self.runtime.messaging('kafka', {**send, 'message': 'first', 'waitForDelivery': True}, context('kafka', self.config, last='first'))
        self.cluster.down()
        for _ in range(5):
            result = await self.runtime.messaging('kafka', {**send, 'message': 'queued'}, context('kafka', self.config, last='queued'))
            self.assertEqual(result['deliveryStatus'], 'queued')
        recovery = threading.Timer(4.5, self.cluster.up)
        recovery.start()
        await asyncio.to_thread(self.runtime.close_publishers)
        await asyncio.to_thread(recovery.join)
        self.assertEqual(await asyncio.to_thread(self.stored), 6)

    async def test_a_one_shot_producer_reports_what_it_could_not_deliver(self):
        producer = MagicMock()
        producer.flush.return_value = 1
        self.runtime._publishers = {f'pubsub-receive:{number}': MagicMock() for number in range(32)}
        with patch('confluent_kafka.Producer', return_value=producer), self.assertRaisesRegex(TimeoutError, 'broker acknowledgement'):
            await self.runtime.messaging('kafka', {'resourceId': 'link', 'operation': 'publish', 'topic': 'orders', 'message': 'x'},
                                         context('kafka', self.config, last='x'))


class PubSubMessages(unittest.IsolatedAsyncioTestCase):
    async def test_queued_messages_survive_the_shutdown(self):
        import grpc
        from concurrent.futures import ThreadPoolExecutor
        from google.pubsub_v1.types import PublishRequest, PublishResponse
        published = []

        def publish(request, _context):
            time.sleep(1)
            published.extend(item.data for item in request.messages)
            return PublishResponse(message_ids=[str(number) for number in range(len(request.messages))])
        server = grpc.server(ThreadPoolExecutor(8))
        server.add_generic_rpc_handlers((grpc.method_handlers_generic_handler('google.pubsub.v1.Publisher', {
            'Publish': grpc.unary_unary_rpc_method_handler(publish, PublishRequest.deserialize, PublishResponse.serialize)}),))
        port = server.add_insecure_port('127.0.0.1:0')
        server.start()
        self.addCleanup(server.stop, 0)
        runtime = WorkflowRuntime()
        config = {'mode': 'external', 'projectId': 'p', 'authenticationType': 'emulator', 'emulatorHost': f'127.0.0.1:{port}'}
        for number in range(250):
            result = await runtime.messaging('pubsub', {'resourceId': 'link', 'operation': 'publish', 'topic': 't', 'message': f'm{number}'},
                                             context('pubsub', config, last=f'm{number}'))
            self.assertFalse(result['deliveryConfirmed'])
        await asyncio.to_thread(runtime.close_publishers)
        self.assertEqual(len(set(published)), 250)
        self.assertFalse(runtime._pubsub_pending)

    async def test_a_stopped_pull_hands_the_message_back(self):
        state = fixtures.pubsub_server()
        self.addCleanup(state.stop)
        runtime = WorkflowRuntime()
        config = {'mode': 'external', 'projectId': 'p', 'authenticationType': 'emulator', 'emulatorHost': f'127.0.0.1:{state.port}'}
        began = time.monotonic()
        await stopped(runtime.messaging('pubsub', {'resourceId': 'link', 'operation': 'receive', 'subscription': 's', 'receiveTimeout': 5},
                                        context('pubsub', config)), lambda: time.monotonic() - began > 1)
        with state.lock:
            state.queue.append(b'late')
        while runtime._pending_receives:
            await asyncio.sleep(.02)
        await asyncio.sleep(.1)
        self.assertEqual((state.acknowledged, list(state.queue)), ([], [b'late']))

    async def test_a_message_that_the_job_confirms_itself_stays_with_a_long_job(self):
        state = fixtures.pubsub_server()
        self.addCleanup(state.stop)
        state.queue.append(b'order')
        runtime = WorkflowRuntime()
        ctx = context('pubsub', {'mode': 'external', 'projectId': 'p', 'authenticationType': 'emulator', 'emulatorHost': f'127.0.0.1:{state.port}'},
                      _listenerLoop='one')
        pull = {'resourceId': 'link', 'operation': 'receive', 'subscription': 's', 'receiveTimeout': 1, 'acknowledgeMode': 'Client', 'ackExtensionIntervalSeconds': 1}
        output = await runtime.messaging('pubsub', pull, ctx)
        await asyncio.sleep(4)  # the lease of this server ends after 3 seconds
        self.assertEqual((await runtime.messaging('pubsub', pull, ctx))['count'], 0)
        await runtime.confirm_messages(output['ackId'])
        self.assertEqual(state.acknowledged, [b'order'])
        await asyncio.to_thread(runtime.close_listener_clients)

    async def test_a_message_of_a_starter_that_closed_is_still_handed_back(self):
        state = fixtures.pubsub_server()
        self.addCleanup(state.stop)
        state.queue.append(b'order')
        runtime = WorkflowRuntime()
        ctx = context('pubsub', {'mode': 'external', 'projectId': 'p', 'authenticationType': 'emulator', 'emulatorHost': f'127.0.0.1:{state.port}'},
                      _listenerLoop='one', _eventReceive=True)
        await runtime.messaging('pubsub', {'resourceId': 'link', 'operation': 'receive', 'subscription': 's', 'receiveTimeout': 5}, ctx)
        await asyncio.to_thread(runtime.close_listener_clients)
        await runtime.release_delivery_scope(ctx['_deliveryScope'])
        self.assertEqual((list(state.queue), state.leased), ([b'order'], {}))


class AmqpMessages(unittest.IsolatedAsyncioTestCase):
    def process(self, *steps):
        ids = ['get', *[step['id'] for step in steps], 'end']
        return Project.model_validate({'id': 'amqp-app', 'name': 'AMQP', 'resources': [
            {'id': 'link', 'name': 'Link', 'type': 'amqp', 'config': {'brokerType': 'Qpid-1-0', 'hostPort': 'fixture'}}], 'tasks': [{
                'id': 'main', 'name': 'Main', 'kind': 'subtask', 'activities': [
                    {'id': 'start', 'name': 'Start', 'type': 'start', 'config': {}},
                    {'id': 'get', 'name': 'Get', 'type': 'amqp', 'config': {'operation': 'get', 'acknowledgeMode': 'Client', 'resourceId': 'link'}},
                    *steps, {'id': 'end', 'name': 'End', 'type': 'end', 'config': {}}],
                'transitions': [{'id': f't{number}', 'source': a, 'target': b} for number, (a, b) in enumerate(zip(['start', *ids], ids))]}]})

    async def test_an_unconfirmed_delivery_of_any_broker_returns_when_the_job_ends(self):
        released, confirmed = [], []

        def get(*_args, **_options):
            def settle(*_args): confirmed.append(1)
            settle.release = lambda: released.append(1)
            return {'messageId': 'm', 'body': 'order'}, settle
        runtime = WorkflowRuntime()
        fail = {'id': 'fail', 'name': 'Fail', 'type': 'throw', 'config': {'message': 'broken'}}
        confirm = {'id': 'confirm', 'name': 'Confirm', 'type': 'confirm', 'config': {'inputMappings': {'ackId': '${activities.get.output.ackId}'}}}
        with patch.object(amqp.amqp_adapter, 'get', get):
            for steps, status in (((fail,), 'failed'), ((), 'completed'), ((confirm,), 'completed')):
                project = self.process(*steps)
                result = await runtime.run(project.tasks[0], {}, {item.id: item for item in project.resources}, project=project)
                self.assertEqual(result.status, status, result.logs)
                self.assertFalse(runtime.acknowledgements)
        self.assertEqual((len(released), len(confirmed)), (2, 1))

    async def test_a_stopped_receive_returns_its_late_delivery(self):
        started, finish, released = threading.Event(), threading.Event(), []

        def get(*_args, **_options):
            started.set()
            finish.wait(5)
            def settle(*_args): pass
            settle.release = lambda: released.append(1)
            return {'messageId': 'late'}, settle
        with patch.object(amqp.amqp_adapter, 'get', get):
            job = asyncio.create_task(amqp.receive_message({'brokerType': 'AzureSB-1-0'}, {'operation': 'get', 'acknowledgeMode': 'Client'}))
            await asyncio.to_thread(started.wait, 5)
            job.cancel()
            await asyncio.sleep(.05)
            job.cancel()  # Stop after a timeout
            await asyncio.sleep(.05)
            finish.set()
            with self.assertRaises(asyncio.CancelledError):
                await job
        self.assertEqual(released, [1])

    def azure(self, activity, **options):
        """One receive through a double of the Service Bus client."""
        receiver, client, seen = MagicMock(), MagicMock(), {}
        receiver.__enter__.return_value = receiver
        receiver.receive_messages.return_value = [SimpleNamespace(
            application_properties={}, message_id='m', expires_at_utc=None, content_type=None, correlation_id=None, subject=None,
            session_id=None, delivery_count=1, lock_token='lock')]
        client.get_queue_receiver.side_effect = lambda **settings: seen.update(settings) or receiver
        sdk = types.ModuleType('azure.servicebus')
        sdk.ServiceBusReceiveMode = SimpleNamespace(PEEK_LOCK='lock', RECEIVE_AND_DELETE='delete')

        @contextmanager
        def connect(_config):
            yield client
        with patch.dict(sys.modules, {'azure.servicebus': sdk}), patch.object(amqp, '_azure_client', connect):
            message, settle = amqp.get({'brokerType': 'AzureSB-1-0'}, {'queueName': 'q', 'prefetchCount': 20, **activity}, **options)
        return receiver, seen, message, settle

    async def test_service_bus_auto_takes_one_message_and_forgets_none(self):
        receiver, seen, message, settle = self.azure({'acknowledgeMode': 'Auto'})
        # "Receive and delete" with a prefetch of 20 removed 20 messages and returned one.
        self.assertEqual((seen['receive_mode'], seen['prefetch_count']), ('lock', 0))
        receiver.complete_message.assert_called_once()
        self.assertEqual((message['messageId'], settle), ('m', None))

    async def test_service_bus_returns_a_released_message_at_once(self):
        receiver, _seen, _message, settle = self.azure({'acknowledgeMode': 'Client'})
        settle.release()
        receiver.abandon_message.assert_called_once()
        receiver.complete_message.assert_not_called()
        abandoned = threading.Event()
        abandoned.set()
        receiver, _seen, message, _settle = self.azure({'acknowledgeMode': 'Auto'}, abandoned=abandoned)
        self.assertIsNone(message)
        receiver.abandon_message.assert_called_once()
        receiver.complete_message.assert_not_called()


class EmailMessages(unittest.IsolatedAsyncioTestCase):
    async def test_a_stopped_receive_leaves_the_mail_unread(self):
        reading, go_on, client = threading.Event(), threading.Event(), MagicMock()
        client.capabilities = ('IMAP4REV1', 'UIDPLUS')
        client.select.return_value = ('OK', [b'1'])

        def uid(command, *arguments):
            if command == 'SEARCH': return 'OK', [b'7']
            if command == 'FETCH' and 'SIZE' in arguments[1]: return 'OK', [b'1 (UID 7 RFC822.SIZE 60)']
            if command == 'FETCH':
                reading.set()
                go_on.wait(5)
                return 'OK', [(b'1 (UID 7 BODY[] {60}', b'From: a@example.test\r\nSubject: order\r\n\r\nbody\r\n'), b')']
            return 'OK', [b'']
        client.uid.side_effect = uid
        step = Activity(id='mail', name='Mail', type='basic', config={'operation': 'email_receive', 'resourceId': 'link', 'postAction': 'mark_seen'})
        ctx = context('imap', {'host': 'mail.example.test', 'username': 'u', 'password': 'p'})
        with patch.object(email_connectors.imaplib, 'IMAP4_SSL', return_value=client):
            runtime = WorkflowRuntime()
            await stopped(runtime.execute(step, ctx), reading.is_set)
            go_on.set()
            await asyncio.sleep(.5)
            commands = [call.args[0] for call in client.uid.call_args_list]
            self.assertNotIn('STORE', commands)
            client.logout.assert_called_once()
            output = await runtime.execute(step, ctx)
        self.assertEqual((output['count'], client.uid.call_args_list[-1].args[0]), (1, 'STORE'))


class Signals(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        signals.reset()
        self.addCleanup(signals.reset)

    async def test_a_notification_for_a_job_that_was_just_stopped_reaches_the_next_one(self):
        for late in (False, True):
            with self.subTest(late=late):
                waiting = asyncio.create_task(signals.wait({'signalKey': 'order'}))
                await asyncio.sleep(.01)
                if late:
                    self.assertEqual(signals.notify({'signalKey': 'order'}, 'paid')['delivered'], 1)
                    waiting.cancel()
                else:
                    self.assertEqual(signals.notify({'signalKey': 'order'}, 'paid')['delivered'], 1)
                    asyncio.get_running_loop().call_soon(waiting.cancel)
                with self.assertRaises(asyncio.CancelledError):
                    await waiting
                self.assertEqual((await asyncio.wait_for(signals.wait({'signalKey': 'order', 'timeoutSeconds': 1}), 3))['message'], 'paid')
        self.assertFalse(signals._waiting or signals._stored)


ENGINE = '''
import asyncio
from types import SimpleNamespace
from unittest.mock import patch
from application import main as m

async def check(redeliverable):
    project = m.prepare('local'); task = project.tasks[0]
    received, done, released = asyncio.Queue(), [], []
    received.put_nowait('slow')
    async def receive(event, context):
        body = await received.get()
        if redeliverable:
            token = m.RUNTIME.register_acknowledgement('kafka', body, lambda: None, lambda: released.append(body))
            m.RUNTIME.track_delivery(context['_deliveryScope'], {'ackId': token})
        return {'messages': [body], 'count': 1}
    async def run(task, output, *args, **kwargs):
        body = output['messages'][0]
        if body == 'slow':
            m._STOP.set()
            await asyncio.sleep(.2)
            received.put_nowait('late')      # the second worker receives it while the application stops
            await asyncio.sleep(.5)
        done.append(body)
        return SimpleNamespace(status='completed', logs=[])
    with patch.object(m.RUNTIME, 'execute_with_policy', receive), patch.object(m.RUNTIME, 'run', run):
        await m._until_stopped(m._receive_forever(project, task, task.activities[0], 'local'))
    return sorted(done), released

assert asyncio.run(check(False)) == (['late', 'slow'], []), 'an acknowledged message was dropped'
done, released = asyncio.run(check(True))
assert done == ['slow'] and 'late' in released, (done, released)
'''


class ExportedEngine(unittest.TestCase):
    def test_a_message_acknowledged_on_receipt_is_processed_while_the_application_stops(self):
        project = Project.model_validate({'id': 'app', 'name': 'App', 'resources': [
            {'id': 'link', 'name': 'Link', 'type': 'kafka', 'config': {'mode': 'memory'}}], 'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': [
                {'id': 'receive', 'name': 'Receive', 'type': 'kafka', 'config': {'operation': 'receive', 'resourceId': 'link', 'topic': 't', 'consumerCount': 2}},
                {'id': 'end', 'name': 'End', 'type': 'end', 'config': {}}], 'transitions': [{'id': 't', 'source': 'receive', 'target': 'end'}]}]})
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root:
            folder = Path(root)
            write_files(folder, export_files(project))
            done = subprocess.run([sys.executable, '-c', ENGINE], cwd=folder, capture_output=True, text=True, timeout=90,
                                  env=clean_environment(folder, MINA_SHUTDOWN_GRACE_SECONDS='10'))
            self.assertEqual(done.returncode, 0, done.stdout[-2000:] + done.stderr[-3000:])


if __name__ == '__main__':
    unittest.main()
