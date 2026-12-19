"""Regressions from the messaging activity audit (JMS, EMS, Kafka, AMQP, Pub/Sub).

No live brokers: provider SDKs are replaced with the same kind of fakes the
existing messaging tests use.
"""
import asyncio
import sys
import types
import unittest
from concurrent.futures import Future as ConcurrentFuture
from decimal import Decimal
from unittest.mock import MagicMock, patch

from app import amqp, java_bridge
from app.faults import MinaFault
from app.kafka_payload import decode_kafka_value, encode_kafka_value
from app.models import Activity, SharedResource
from app.runtime import WorkflowRuntime


def context(*resources, **extra):
    return dict(resources={resource.id: resource for resource in resources}, last={}, context={}, properties={},
                input={}, vars={}, logs=[], _deliveryScope=set(), **extra)


def activity(kind, operation, **config):
    return Activity(id='a', type=kind, name='Audit', config={'operation': operation, **config})


KAFKA = SharedResource(id='k', type='kafka', name='Kafka', config={'bootstrapServers': 'localhost:9092'})
PUBSUB = SharedResource(id='p', type='pubsub', name='PubSub', config={'projectId': 'demo', 'serviceAccountJson': '{}'})


class DocumentedMessagingFaults(unittest.IsolatedAsyncioTestCase):
    """Error handlers catch the fault types the activity editor documents."""

    async def fault(self, act, ctx):
        with self.assertRaises(MinaFault) as raised:
            await WorkflowRuntime().execute(act, ctx)
        return raised.exception

    async def test_missing_shared_connection_is_a_connection_fault(self):
        for kind, expected in (('kafka', 'KafkaConnectionException'), ('pubsub', 'GooglePubSubConnectionException'),
                               ('jms', 'JMSConnectionException'), ('ems', 'JMSConnectionException')):
            fault = await self.fault(activity(kind, 'send', resourceId='missing'), context())
            self.assertEqual(fault.fault_type, expected, kind)

    async def test_kafka_producer_failure_is_kafka_producer_exception(self):
        producer = MagicMock()
        producer.produce.side_effect = RuntimeError('Local: Unknown topic')
        with patch('confluent_kafka.Producer', return_value=producer):
            fault = await self.fault(activity('kafka', 'send', resourceId='k', topic='orders', message='x'), context(KAFKA))
        self.assertEqual(fault.fault_type, 'KafkaProducerException')
        self.assertIn('Unknown topic', str(fault))

    async def test_kafka_consumer_failure_is_kafka_consumer_exception(self):
        consumer = MagicMock()
        consumer.poll.side_effect = RuntimeError('Broker transport failure')
        with patch('confluent_kafka.Consumer', return_value=consumer):
            fault = await self.fault(activity('kafka', 'get', resourceId='k', topic='orders', assignCustomPartition=True,
                                              partitionIds='0', timeout=.01), context(KAFKA))
        self.assertEqual(fault.fault_type, 'KafkaConsumerException')
        consumer.close.assert_called_once()

    async def test_jms_reply_without_request_is_jms_send_exception(self):
        broker = SharedResource(id='j', type='ems', name='EMS', config={'mode': 'memory'})
        fault = await self.fault(activity('ems', 'reply', resourceId='j', message='x'), context(broker))
        self.assertEqual(fault.fault_type, 'JMSSendException')

    async def test_pubsub_publish_failure_is_google_publisher_exception(self):
        publisher = MagicMock()
        publisher.topic_path.side_effect = lambda project, topic: f'projects/{project}/topics/{topic}'
        publisher.publish.side_effect = RuntimeError('PERMISSION_DENIED')
        with patch('app.google_pubsub.client_configuration', return_value=({}, 'demo')), \
                patch('app.runtime.create_pubsub_client', return_value=publisher):
            fault = await self.fault(activity('pubsub', 'publish', resourceId='p', topic='events', data='x'), context(PUBSUB))
        self.assertEqual(fault.fault_type, 'GooglePublisherException')


class KafkaPayloads(unittest.TestCase):
    def test_string_serializer_publishes_bytes_not_python_repr(self):
        self.assertEqual(encode_kafka_value(bytearray(b'\x00\xffab')), b'\x00\xffab')
        self.assertEqual(encode_kafka_value(memoryview(b'raw')), b'raw')

    def test_string_serializer_publishes_json_booleans(self):
        self.assertEqual(encode_kafka_value(True), b'true')
        self.assertEqual(encode_kafka_value(False, 'String'), b'false')
        self.assertEqual(encode_kafka_value(Decimal('1.10')), b'1.10')

    def test_invalid_json_record_is_a_serialization_fault(self):
        for raw in (b'not json', b'\xff\xfe'):
            with self.assertRaises(MinaFault) as raised:
                decode_kafka_value(raw, 'JSON')
            self.assertEqual(raised.exception.fault_type, 'KafkaSerializationException')

    def test_poison_json_record_faults_and_closes_consumer(self):
        item = MagicMock()
        item.error.return_value = None
        item.topic.return_value, item.partition.return_value, item.offset.return_value = 'orders', 0, 3
        item.timestamp.return_value = (0, 1)
        item.headers.return_value = []
        item.key.return_value = None
        item.value.return_value = b'{broken'
        consumer = MagicMock()
        consumer.poll.return_value = item
        with patch('confluent_kafka.Consumer', return_value=consumer):
            with self.assertRaises(MinaFault) as raised:
                asyncio.run(WorkflowRuntime().messaging('kafka', dict(resourceId='k', operation='get', topic='orders',
                    valueDeserializer='JSON', acknowledgeMode='Manual', assignCustomPartition=True, partitionIds='0'),
                    context(KAFKA)))
        self.assertEqual(raised.exception.fault_type, 'KafkaSerializationException')
        consumer.close.assert_called_once()
        consumer.commit.assert_not_called()


class FakePublisher:
    instances = []

    def __init__(self, fail_first=False):
        self.fail_first = fail_first
        self.published, self.resumed = [], []
        FakePublisher.instances.append(self)

    def topic_path(self, project, topic):
        return f'projects/{project}/topics/{topic}'

    def publish(self, path, data, ordering_key='', **kwargs):
        self.published.append((path, data, ordering_key, kwargs))
        future = ConcurrentFuture()
        if self.fail_first and len(self.published) == 1:
            future.set_exception(RuntimeError('UNAVAILABLE'))
        else:
            future.set_result(f'id-{len(self.published)}')
        return future

    def resume_publish(self, path, ordering_key):
        self.resumed.append((path, ordering_key))

    def stop(self):
        pass


class PubSubPublisher(unittest.TestCase):
    def publish(self, runtime, factory, **config):
        with patch('app.google_pubsub.client_configuration', return_value=({}, 'demo')), \
                patch('app.runtime.create_pubsub_client', side_effect=factory) as create:
            result = asyncio.run(runtime.messaging('pubsub', {'resourceId': 'p', 'topic': 'events', **config}, context(PUBSUB)))
        return result, create

    def test_null_ordering_key_publishes_unordered(self):
        publisher = FakePublisher()
        _, create = self.publish(WorkflowRuntime(), lambda *_: publisher, data='x', orderingKey=None, waitForDelivery=True)
        self.assertEqual(publisher.published[0][2], '')
        self.assertFalse(create.call_args.args[1]['enableMessageOrdering'])

    def test_failed_ordered_publish_resumes_the_ordering_key(self):
        runtime = WorkflowRuntime()
        publisher = FakePublisher(fail_first=True)
        with self.assertRaisesRegex(Exception, 'UNAVAILABLE'):
            self.publish(runtime, lambda *_: publisher, data='one', orderingKey='customer-7', waitForDelivery=True)
        self.assertEqual(publisher.resumed, [('projects/demo/topics/events', 'customer-7')])
        result, _ = self.publish(runtime, lambda *_: publisher, data='two', orderingKey='customer-7', waitForDelivery=True)
        self.assertEqual(result['MessageID'], 'id-2')
        self.assertEqual(len(publisher.resumed), 1)

    def test_buffered_ordered_publish_failure_also_resumes(self):
        publisher = FakePublisher(fail_first=True)
        result, _ = self.publish(WorkflowRuntime(), lambda *_: publisher, data='one', orderingKey='k1')
        self.assertTrue(result['queued'])
        self.assertEqual(publisher.resumed, [('projects/demo/topics/events', 'k1')])

    def test_publish_requires_data_or_attribute(self):
        publisher = FakePublisher()
        for data in (None, ''):
            with self.assertRaises(MinaFault) as raised:
                self.publish(WorkflowRuntime(), lambda *_: publisher, data=data)
            self.assertEqual(raised.exception.fault_type, 'PublisherInvalidInputException')
        self.assertEqual(publisher.published, [])
        self.publish(WorkflowRuntime(), lambda *_: publisher, data=None, attributes={'type': 'ping'}, waitForDelivery=True)
        self.assertEqual(publisher.published[0][1], b'')
        self.assertEqual(publisher.published[0][3]['type'], 'ping')

    def test_bytearray_data_is_published_as_bytes(self):
        publisher = FakePublisher()
        self.publish(WorkflowRuntime(), lambda *_: publisher, data=bytearray(b'\x00\x01'), waitForDelivery=True)
        self.assertEqual(publisher.published[0][1], b'\x00\x01')


class AmqpPayloadsAndDeadLetter(unittest.TestCase):
    def test_rabbit_send_publishes_json_not_python_repr(self):
        connection = MagicMock()
        channel = connection.channel.return_value
        config = {'brokerType': 'RabbitMQ', 'hostPort': 'localhost:5672'}
        cases = [({'id': 1, 'amount': Decimal('1.10'), 'ok': True}, b'{"id": 1, "amount": 1.10, "ok": true}'),
                 (True, b'true'), (bytearray(b'\x01'), b'\x01'), ('text', b'text')]
        with patch.object(amqp, '_rabbit_connection', return_value=connection):
            for body, expected in cases:
                amqp.send(config, {'body': body, 'queueName': 'orders', 'declareQueue': False})
                self.assertEqual(channel.basic_publish.call_args.kwargs['body'], expected, body)

    def test_azure_send_serializes_objects(self):
        sent = []
        sender = MagicMock()
        sender.__enter__.return_value = sender
        sender.send_messages.side_effect = sent.append
        client = MagicMock()
        client.__enter__.return_value = client
        client.get_queue_sender.return_value = sender
        with patch.object(amqp, '_azure_client', return_value=client):
            amqp.send({'brokerType': 'AzureSB-1-0'}, {'body': {'id': 1}, 'queueName': 'orders'})
        self.assertEqual(b''.join(sent[0].body), b'{"id": 1}')

    def test_azure_dead_letter_uses_dead_letter_activity_reason(self):
        message = MagicMock()
        message.application_properties, message.message_id, message.expires_at_utc = {}, 'm1', None
        message.content_type = message.correlation_id = message.subject = message.session_id = None
        message.delivery_count, message.lock_token = 1, 'lock'
        receiver = MagicMock()
        receiver.__enter__.return_value = receiver
        receiver.receive_messages.return_value = [message]
        client = MagicMock()
        client.__enter__.return_value = client
        with patch.object(amqp, '_azure_client', return_value=client), patch.object(amqp, '_azure_receiver', return_value=receiver):
            _, settle = amqp.get({'brokerType': 'AzureSB-1-0'}, {'queueName': 'orders', 'acknowledgeMode': 'Client'})
            settle(True, reason='invalid-order', description='missing customer')
        receiver.dead_letter_message.assert_called_once_with(message, reason='invalid-order', error_description='missing customer')

    def test_dead_letter_activity_forwards_reason_to_the_broker(self):
        resource = SharedResource(id='q', type='amqp', name='AMQP', config={'brokerType': 'AzureSB-1-0'})
        calls = []

        def settle(dead=False, reason=None, description=None):
            calls.append((dead, reason, description))

        async def receive(*_):
            return {'messageId': 'm1', 'body': 'x'}, settle

        async def exercise():
            runtime = WorkflowRuntime()
            ctx = context(resource)
            with patch('app.runtime.receive_amqp_message', side_effect=receive):
                message = await runtime.execute(activity('amqp', 'receive', resourceId='q', acknowledgeMode='Client'), ctx)
                return await runtime.execute(activity('amqp', 'dead_letter', resourceId='q', settlementToken=message['settlementToken'],
                                                      deadLetterReason='invalid', deadLetterErrorDescription='bad total'), ctx)
        result = asyncio.run(exercise())
        self.assertEqual(result['status'], 'Success')
        self.assertEqual(calls, [(True, 'invalid', 'bad total')])


class JmsBinaryBodies(unittest.TestCase):
    def test_utf8_bytes_are_sent_as_text_and_binary_gets_a_documented_fault(self):
        with patch.object(java_bridge, '_send_jms_reused', return_value={'messageId': 'ID:1'}) as send:
            java_bridge.execute_jms({'serverUrl': 'tcp://x'}, 'send', 'orders', 'héllo'.encode())
        self.assertEqual(send.call_args.args[1]['body'], 'héllo')
        with self.assertRaises(MinaFault) as raised:
            java_bridge.execute_jms({'serverUrl': 'tcp://x'}, 'send', 'orders', b'\xff\x00')
        self.assertEqual(raised.exception.fault_type, 'JMSMessageCreateException')

    def test_reply_bytes_are_not_published_as_python_repr(self):
        process = MagicMock()
        process.poll.return_value = None
        listener = java_bridge.SapJcoListener.__new__(java_bridge.SapJcoListener)
        listener.process = process
        listener._command_lock = __import__('threading').Lock()
        listener.reply_jms('d1', b'ok', {})
        line = process.stdin.write.call_args.args[0]
        self.assertEqual(line.split('\t')[2].strip(), 'b2s=')  # base64('ok')


if __name__ == '__main__':
    unittest.main()
