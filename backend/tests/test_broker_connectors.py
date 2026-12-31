"""Kafka, Schema Registry, Pub/Sub, EMS/JMS and SAP behaviour shared by Studio and the exported engine."""
import asyncio
import base64
import io
import struct
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app import java_bridge, schema_registry
from app.faults import MinaFault
from app.kafka_client import KafkaSession, kafka_connection_settings, kafka_headers
from app.models import SharedResource
from app.runtime import WorkflowRuntime


def context(kind, config=None, **extra):
    resource = SharedResource(id='c', name='QA', type=kind, config=config or {})
    return {'resources': {'c': resource}, 'last': {}, 'input': {}, 'properties': {}, 'vars': {}, 'context': {},
            'activities': {}, 'tasks': {}, **extra}


class KafkaConnection(unittest.TestCase):
    def test_authentication_type_decides_the_mechanism(self):
        base = {'bootstrapServers': 'b', 'securityProtocol': 'SASL_SSL', 'saslMechanism': 'PLAIN', 'username': 'u', 'password': 'p'}
        self.assertEqual(kafka_connection_settings({**base, 'authenticationType': 'SCRAM-SHA-512'})['sasl.mechanism'], 'SCRAM-SHA-512')
        oauth = kafka_connection_settings({**base, 'authenticationType': 'OAUTHBEARER', 'oauthTokenUrl': 'https://idp/token', 'oauthScope': 's'})
        self.assertEqual((oauth['sasl.oauthbearer.client.id'], oauth['sasl.oauthbearer.scope']), ('u', 's'))
        self.assertNotIn('sasl.username', oauth)
        kerberos = {**base, 'authenticationType': 'GSSAPI', 'keytabFile': 'k'}
        self.assertEqual(kafka_connection_settings(kerberos)['sasl.kerberos.keytab'], 'k')
        self.assertNotIn('sasl.kerberos.keytab', kafka_connection_settings({**kerberos, 'useTicketCache': 'true'}))

    def test_binary_headers_become_base64(self):
        self.assertEqual(kafka_headers([('a', b'b'), ('bin', b'\xff\x01')]), {'a': 'b', 'bin': '/wE='})


class KafkaOffsets(unittest.TestCase):
    def session(self, records):
        consumer = MagicMock()
        pending = [SimpleNamespace(topic=lambda: 't', partition=lambda: 0, offset=lambda n=n: n, error=lambda: None) for n in records]
        consumer.poll.side_effect = lambda timeout: pending.pop(0) if pending else None
        consumer.commit.return_value = []
        session = KafkaSession(consumer, ['t'], topic_partition=lambda topic, partition, offset: (partition, offset))
        self.addCleanup(session.close)
        return consumer, session

    def test_only_a_confirmed_prefix_is_committed(self):
        consumer, session = self.session([10, 11, 12])
        first, second, third = session.receive(3, .2, .2)
        session.settle(second, True)
        consumer.commit.assert_not_called()
        session.settle(first, True)
        self.assertEqual(consumer.commit.call_args.kwargs['offsets'], [(0, 12)])
        session.settle(third, False)
        consumer.seek.assert_called_once_with((0, 12))  # the failed record is read again
        self.assertEqual(consumer.commit.call_count, 1)


class AvroRegistry(unittest.TestCase):
    def setUp(self):
        schema_registry._by_id.clear(); schema_registry._by_subject.clear()

    def test_wire_format_round_trip_uses_one_lookup(self):
        entry = {'id': 7, 'schema': '{"type":"record","name":"O","fields":[{"name":"id","type":"int"},{"name":"price","type":"double"}]}'}
        registry = schema_registry.SchemaRegistry({'schemaRegistryUrl': 'http://r'}, {'useRegistry': True})
        with patch.object(schema_registry.SchemaRegistry, '_get', return_value=entry) as get:
            raw = registry.encode({'id': 1, 'price': 2.5}, 'orders', 'value')
            self.assertEqual(raw[:5], b'\0' + struct.pack('>I', 7))
            self.assertEqual(registry.decode(raw, 'value'), {'id': 1, 'price': 2.5})
            registry.encode({'id': 2, 'price': 1}, 'orders', 'value')
        get.assert_called_once_with('/subjects/orders-value/versions/latest')
        with patch.object(schema_registry.SchemaRegistry, '_get', return_value=entry), self.assertRaises(MinaFault) as raised:
            registry.encode({'id': 'x'}, 'orders', 'value')
        self.assertEqual(raised.exception.fault_type, 'KafkaSerializationException')
        with self.assertRaises(MinaFault):
            registry.decode(b'{"plain":1}', 'value')


class StarterWorkers(unittest.TestCase):
    def test_parallel_receivers_never_duplicate_messages(self):
        count = WorkflowRuntime.listener_worker_count
        self.assertEqual(count('kafka', {'consumerCount': '4'}), 4)
        self.assertEqual(count('kafka', {'consumerCount': 4, 'assignCustomPartition': True}), 1)
        self.assertEqual(count('ems', {'operation': 'queue_receiver', 'maxSessions': 3}), 3)
        self.assertEqual(count('ems', {'operation': 'topic_subscriber', 'maxSessions': 3}), 1)
        self.assertEqual(count('jms', {'operation': 'topic_subscriber', 'maxSessions': 3, 'sharedSubscription': True}), 3)
        self.assertEqual(count('pubsub', {'maxConcurrentMessages': 500}), 32)
        self.assertEqual(count('pubsub', {}), 1)


class PubSubMessages(unittest.TestCase):
    def test_json_data_and_a_reused_subscriber(self):
        from google.cloud import pubsub_v1
        client = MagicMock()
        client.pull.return_value = pubsub_v1.types.PullResponse(received_messages=[
            {'ack_id': 'a', 'message': {'message_id': '1', 'data': b'{"n":5}', 'ordering_key': 'k'}, 'delivery_attempt': 2}])
        async def exercise():
            runtime = WorkflowRuntime()
            try:
                for _ in range(2):
                    ctx = context('pubsub', {'projectId': 'qa', 'authenticationType': 'Application Default Credentials'}, _listenerLoop='w', _deliveryScope=set(), _eventReceive=True)
                    result = await runtime.messaging('pubsub', {'resourceId': 'c', 'operation': 'subscribe', 'subscription': 's',
                                                                'valueDeserializer': 'JSON'}, ctx)
                    client.acknowledge.assert_not_called() if _ == 0 else None
                    await runtime.confirm_auto_deliveries(ctx['_deliveryScope'])
                return result
            finally:
                runtime.close_listener_clients(); runtime.close_publishers()
        with patch('google.cloud.pubsub_v1.SubscriberClient', __name__='SubscriberClient', return_value=client) as create:
            result = asyncio.run(exercise())
        self.assertEqual((result['Data'], result['OrderingKey'], result['DeliveryAttempt']), ({'n': 5}, 'k', 2))
        self.assertEqual(create.call_count, 1)
        self.assertEqual(client.acknowledge.call_count, 2)


class JmsMessages(unittest.TestCase):
    def test_message_types_and_typed_properties(self):
        values = java_bridge.jms_message_values({'a': 1, 'b': True, 'c': 1.5, 'n': None, 'd': {'x': 1}}, 'Map', {'qty': 5, 'big': 2 ** 40, 's': 'x', 'none': None})
        self.assertEqual((values['bodyType'], values['entryCount']), ('map', 4))
        self.assertEqual([values[f'entry.{i}.type'] for i in range(4)], ['int', 'boolean', 'double', 'string'])
        self.assertEqual((values['messageProperty.qty'], values['messagePropertyType.qty'], values['messagePropertyType.big']), (5, 'int', 'long'))
        self.assertNotIn('messagePropertyType.s', values)
        self.assertNotIn('messageProperty.none', values)
        self.assertEqual(base64.b64decode(java_bridge.jms_message_values(b'\xff', 'Bytes')['body']), b'\xff')
        with self.assertRaises(MinaFault):
            java_bridge.jms_message_values('text', 'Map')
        self.assertEqual(java_bridge.jms_message_body({'body': '/w==', 'bodyEncoding': 'base64'}), b'\xff')
        self.assertEqual(java_bridge.jms_message_body({'body': '{"a":1}'}), {'a': 1})

    def test_only_topic_subscribers_use_the_exact_client_id(self):
        config = {'serverUrl': 'x', 'clientId': 'billing'}
        with patch.object(java_bridge, '_send_jms_reused', return_value={}) as send, patch.object(java_bridge, 'invoke', return_value={}) as invoke:
            java_bridge.execute_jms(config, 'send', 'q', 'x')
            java_bridge.execute_jms(config, 'receive', 't', options={'topic': True, 'durable': True, 'subscriptionName': 's'})
        self.assertRegex(send.call_args.args[1]['clientId'], r'^billing-[0-9a-f]{8}$')
        received = invoke.call_args.args[2]
        self.assertEqual((received['clientId'], received['durable'], received['subscriptionName']), ('billing', 'true', 's'))

    def test_jobs_that_append_to_one_file_at_the_same_time_keep_every_line(self):
        import tempfile
        from concurrent.futures import ThreadPoolExecutor
        from app.file_operations import file_activity
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'out.txt'
            write = lambda number: file_activity('write', {'path': str(target), 'textContent': str(number), 'append': True, 'addLineSeparator': True, 'encoding': 'UTF-8'}, {})
            with ThreadPoolExecutor(16) as pool: list(pool.map(write, range(400)))
            self.assertEqual(sorted(map(int, target.read_text().split())), list(range(400)))

    def test_a_dropped_jms_session_is_replaced(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock
        from app.java_bridge import JavaBridgeError
        from app.models import SharedResource
        from app.runtime import MinaFault, WorkflowRuntime
        # The Java process stays alive after the provider closed its session.
        def listener(*events):
            return SimpleNamespace(process=SimpleNamespace(poll=lambda: None), next_event=AsyncMock(side_effect=events), close=MagicMock())
        dropped = listener(JavaBridgeError('Consumer is closed'))
        fresh = listener({'ok': True, 'received': True, 'deliveryId': '1', 'body': 'hello', 'headers': {}, 'properties': {}})
        runtime = WorkflowRuntime()
        context = dict(last={}, properties={}, context={}, vars={}, input={}, activities={}, tasks={}, _listenerLoop='one', _deliveryScope=set(),
                       resources={'c': SharedResource(id='c', type='jms', name='C', config={'serverUrl': 'tcp://broker:1'})})
        config = {'resourceId': 'c', 'operation': 'receive_message', 'destination': 'orders', 'acknowledgeMode': 'Client', 'receiveTimeout': 500}
        async def check():
            with self.assertRaises(MinaFault): await runtime.messaging('jms', config, context)
            return await runtime.messaging('jms', config, context)
        with patch('app.runtime.start_jms_listener', side_effect=[dropped, fresh]):
            received = asyncio.run(check())
        dropped.close.assert_called_once()
        self.assertEqual(received['body'], 'hello')

    def test_separate_jndi_factories_follow_the_destination_kind(self):
        config = {'connectionFactoryType': 'JNDI', 'messagingStyle': 'Queue/Topic', 'connectionFactory': 'CF', 'queueConnectionFactory': 'QCF', 'topicConnectionFactory': 'TCF'}
        with patch.object(java_bridge, '_send_jms_reused', return_value={}) as send:
            java_bridge.execute_jms(config, 'send', 'q', 'x')
            java_bridge.execute_jms(config, 'send', 't', 'x', {'topic': True})
        self.assertEqual([call.args[1]['connectionFactory'] for call in send.call_args_list], ['QCF', 'TCF'])

    def test_waiting_request_does_not_block_another_request(self):
        entered, release = threading.Event(), threading.Event()
        def factory(*_):
            worker = MagicMock(); worker.process.poll.return_value = None
            def request(operation, values, timeout):
                if values['body'] == 'slow': entered.set(); release.wait(5)
                return {'received': True}
            worker.request.side_effect = request
            return worker
        config = {'_executionScope': 'pooled-requests'}
        with patch.object(java_bridge, '_start_jms_sender', side_effect=factory) as start:
            slow = threading.Thread(target=java_bridge.execute_jms, args=(config, 'request', 'q', 'slow'))
            try:
                slow.start(); self.assertTrue(entered.wait(2))
                self.assertTrue(java_bridge.execute_jms(config, 'request', 'q', 'fast')['received'])
                self.assertTrue(java_bridge.execute_jms(config, 'request', 'q', 'fast')['receiverReused'])
                self.assertTrue(slow.is_alive())
                self.assertEqual(start.call_count, 2)
            finally:
                release.set(); slow.join(5); java_bridge.close_jms_senders('pooled-requests', force=True)

    def test_request_timeout_and_standard_headers(self):
        async def exercise():
            return await WorkflowRuntime().messaging('jms', {'resourceId': 'c', 'operation': 'request_reply', 'destination': 'q', 'message': 'x',
                'requestTimeout': 1500, 'headers': {'JMSCorrelationID': 'C', 'JMSMessageID': 'old', 'JMSXGroupID': 'g', 'n': 1}},
                context('jms', {'serverUrl': 'x'}))
        with patch.object(java_bridge, '_call_jms_pooled', return_value={'received': False}) as call:
            asyncio.run(exercise())
        values = call.call_args.args[1]
        self.assertEqual((values['timeoutMs'], values['correlationId']), (1500, 'C'))
        self.assertEqual({key for key in values if key.startswith('messageProperty.') and 'trace' not in key},
                         {'messageProperty.JMSXGroupID', 'messageProperty.n'})

    def test_a_failed_job_gets_its_message_again(self):
        async def exercise():
            runtime = WorkflowRuntime()
            receive = {'resourceId': 'c', 'operation': 'queue_receiver', 'destination': 'q', 'acknowledgeMode': 'After job succeeds'}
            await runtime.messaging('ems', {'resourceId': 'c', 'operation': 'send', 'destination': 'q', 'message': 'job'}, context('ems', {'mode': 'memory'}))
            async def job():
                ctx = context('ems', {'mode': 'memory'}, _deliveryScope=set(), _eventReceive=True)
                return await runtime.messaging('ems', receive, ctx), ctx['_deliveryScope']
            first, scope = await job()
            await runtime.release_delivery_scope(scope)
            second, scope = await job()
            await runtime.confirm_auto_deliveries(scope)
            third, _ = await job()
            return first, second, third
        first, second, third = asyncio.run(exercise())
        self.assertEqual((first['body'], second['body'], third['received']), ('job', 'job', False))
        self.assertTrue(second['headers']['JMSRedelivered'])

    def test_durable_subscriber_needs_a_client_id(self):
        with self.assertRaises(MinaFault) as raised:
            asyncio.run(WorkflowRuntime().messaging('ems', {'resourceId': 'c', 'operation': 'topic_subscriber', 'destination': 't', 'durable': True,
                'subscriptionName': 's'}, context('ems', {'serverUrl': 'x'})))
        self.assertEqual(raised.exception.fault_type, 'JMSInvalidInputException')


class SapParameters(unittest.TestCase):
    def test_nested_tables_keep_their_place(self):
        values = {}
        java_bridge.flatten_sap_parameter(values, 'argument', 'HEADER', {'VBELN': '1', 'ITEMS': [{'MATNR': 'A', 'TEXTS': [{'T': 'x'}]}, {'MATNR': 'B'}]})
        java_bridge.flatten_sap_parameter(values, 'changing', 'IDS', ['7', '8'])
        java_bridge.flatten_sap_rows(values, 'tableArg', 'ROWS', [{'A': 1, 'S': {'B': 2}}])
        self.assertEqual(values, {'argument.HEADER.VBELN': '1', 'cell.HEADER>ITEMS>#0>MATNR': 'A', 'cell.HEADER>ITEMS>#0>TEXTS>#0>T': 'x',
                                  'cell.HEADER>ITEMS>#1>MATNR': 'B', 'cell.IDS>#0': '7', 'cell.IDS>#1': '8',
                                  'tableArg.ROWS.0.A': 1, 'cell.ROWS>#0>S>B': 2})

    def test_a_listener_reply_keeps_nested_tables(self):
        listener = java_bridge.SapJcoListener.__new__(java_bridge.SapJcoListener)
        listener.process = MagicMock(); listener.process.poll.return_value = None; listener.process.stdin = io.StringIO()
        listener._command_lock = threading.Lock()
        listener.acknowledge('8', True, {'exports': {'OUT': {'ROWS': [{'A': 1}]}}, 'tables': {'T': [{'B': 2}]}})
        self.assertEqual([line.split('\t')[2] for line in listener.process.stdin.getvalue().splitlines() if line.startswith('set')],
                         ['cell.OUT>ROWS>#0>A', 'table.T.0.B'])


if __name__ == '__main__':
    unittest.main()
