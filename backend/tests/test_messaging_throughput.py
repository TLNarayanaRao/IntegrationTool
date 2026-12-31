"""Offline correctness guards for throughput optimizations, not rate claims."""
import asyncio
import io
import json
import queue
import threading
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from app import java_bridge
from app.models import SharedResource
from app.runtime import WorkflowRuntime
from tests.connector_fixtures import EngineMessaging


def context(kind, config=None):
    resource = SharedResource(id='c', name='QA', type=kind, config=config or {})
    return {'resources': {'c': resource}, 'last': {}, 'input': {}, 'properties': {},
            'vars': {}, 'context': {}, 'activities': {}, 'tasks': {}}


class MessagingThroughput(unittest.TestCase):
    def test_generated_kafka_routes_both_publish_modes_to_requested_partition(self):
        producer = MagicMock()
        reply = MagicMock()
        reply.timestamp.return_value = (1, 123)
        producer.produce.side_effect = lambda *a, **kw: kw['callback'](None,reply)
        async def exercise():
            adapter = EngineMessaging()
            try:
                for confirmed in (True,False):
                    await adapter.call('kafka','publish',{'bootstrapServers':'qa'},
                        {'topic':'test','assignCustomPartition':True,'partitionId':3,
                         'waitForDelivery':confirmed,'key':'AAE=','keySerializer':'Byte Array',
                         'valueSerializer':'JSON'}, {'sku':'A'})
            finally: await adapter.close()
        with patch('confluent_kafka.Producer',return_value=producer):
            asyncio.run(exercise())
        self.assertEqual(producer.produce.call_count,2)
        for delivery in producer.produce.call_args_list:
            self.assertEqual(delivery.kwargs['partition'],3)
            self.assertEqual(delivery.args[1],b'{"sku":"A"}')
            self.assertEqual(delivery.kwargs['key'],bytes([0,1]))

    def test_jms_batch_keeps_every_body_and_legacy_first_body(self):
        native = {'received': True, 'body': '1', 'messages': [
            {'body': str(i), 'headers': {'JMSMessageID': str(i)}, 'properties': {'n': i}}
            for i in range(3)], 'count': 3}
        listener = MagicMock()
        listener.next_event = AsyncMock(side_effect=[
            {'event': 'listening'},
            dict(native, deliveryId='batch'),
            {'event': 'settled', 'deliveryId': 'batch'},
        ])
        async def exercise():
            runtime = WorkflowRuntime()
            result = await runtime.messaging('jms', {'resourceId': 'c', 'operation': 'get_queue_message',
                'destination': 'qa', 'maxMessages': 3, 'acknowledgeMode': 'Client'},
                context('jms', {'serverUrl': 'test', 'username': 'qa', 'password': 'qa'}))
            self.assertEqual(result['body'], 0)
            self.assertEqual([x['data'] for x in result['messages']], [0, 1, 2])
            self.assertEqual(result['count'], 3)
            self.assertEqual(len(set(result['ackIds'])), 3)
            await runtime.confirm_messages(result['ackIds'][:2])
            listener.acknowledge.assert_not_called()
            await runtime.confirm_messages(result['ackIds'][2])
            listener.acknowledge.assert_called_once_with('batch', True)
        with patch('app.runtime.start_jms_listener', return_value=listener) as invoke:
            asyncio.run(exercise())
        invoke.assert_called_once()
        self.assertEqual(listener.receive_next.call_args.args[0], 'qa')
        self.assertEqual(listener.receive_next.call_args.args[1]['clientBatchSize'], 3)

    def test_jms_request_reply_and_empty_get_remain_distinct(self):
        async def exercise():
            runtime = WorkflowRuntime(); ctx = context('jms', {'serverUrl': 'test', 'username': 'qa', 'password': 'qa'})
            with patch('app.runtime.execute_jms', return_value={'received': True, 'body': '{"reply":1}'}) as invoke:
                value = await runtime.messaging('jms', {'resourceId': 'c', 'operation': 'request_reply', 'queue': 'qa'}, ctx)
                self.assertEqual(value['body'], {'reply': 1}); self.assertEqual(invoke.call_args.args[1], 'request')
            with patch('app.runtime.execute_jms', return_value={'received': False}):
                value = await runtime.messaging('jms', {'resourceId': 'c', 'operation': 'get_queue_message', 'queue': 'qa'}, ctx)
                self.assertEqual(value['count'], 0); self.assertEqual(value['messages'], [])
        asyncio.run(exercise())

    def test_get_batch_limit_is_bounded_and_defaults_to_one(self):
        with patch.object(java_bridge, 'invoke', return_value={}) as invoke:
            with patch.object(java_bridge, '_call_jms_pooled', return_value={}) as pooled:
                java_bridge.execute_jms({}, 'receive', 'qa')
                self.assertEqual(pooled.call_args.args[1]['maxMessages'], 1)
            with patch.object(java_bridge, '_send_jms_reused', return_value={}) as reuse:
                java_bridge.execute_jms({}, 'receive', 'qa', options={'maxMessages': 50000})
                self.assertEqual(reuse.call_args.args[1]['maxMessages'], 10000)
                self.assertEqual(reuse.call_args.kwargs['operation'], 'receive')
            invoke.assert_not_called()
            java_bridge.execute_jms({'clientId':'explicit-owner'}, 'receive', 'qa', options={'maxMessages':2})
            self.assertEqual(invoke.call_count,1)

    def test_kafka_empty_batch_waits_once_and_does_not_block_event_loop(self):
        polling = threading.Event(); release = threading.Event(); instance = MagicMock()
        def poll(timeout):
            polling.set()
            if not release.wait(2): raise AssertionError('Event loop was blocked by consumer polling')
            return None
        instance.poll.side_effect = poll
        sdk = types.SimpleNamespace(Consumer=MagicMock(return_value=instance), Producer=MagicMock(), TopicPartition=MagicMock())
        async def exercise():
            runtime = WorkflowRuntime()
            task = asyncio.create_task(runtime.messaging('kafka', {'resourceId': 'c', 'operation': 'get',
                'maxMessages': 1000}, context('kafka', {'bootstrapServers': 'qa'})))
            for _ in range(100):
                if polling.is_set(): break
                await asyncio.sleep(.005)
            release.set()
            self.assertEqual((await task)['count'], 0)
        with patch.dict('sys.modules', {'confluent_kafka': sdk}): asyncio.run(exercise())
        instance.poll.assert_called_once(); instance.close.assert_called_once()

    def test_kafka_consumer_closes_if_subscription_fails(self):
        consumer = MagicMock(); consumer.subscribe.side_effect = ValueError('bad destination')
        sdk = types.SimpleNamespace(Consumer=lambda _: consumer, Producer=MagicMock(), TopicPartition=MagicMock())
        with patch.dict('sys.modules', {'confluent_kafka': sdk}):
            with self.assertRaisesRegex(ValueError, 'bad destination'):
                asyncio.run(WorkflowRuntime().messaging('kafka', {'resourceId': 'c', 'operation': 'get'},
                    context('kafka', {'bootstrapServers': 'qa'})))
        consumer.close.assert_called_once()

    def test_pubsub_cached_publisher_does_not_reload_private_key(self):
        client = MagicMock(); client.publish.return_value.result.return_value = 'confirmed'
        client.topic_path.return_value = 'projects/qa/topics/test'
        async def exercise():
            runtime = WorkflowRuntime()
            try:
                for _ in range(10):
                    value = await runtime.messaging('pubsub', {'resourceId': 'c', 'operation': 'publish',
                        'topic': 'test', 'waitForDelivery': True}, context('pubsub', {'projectId': 'qa'}))
                    self.assertTrue(value['deliveryConfirmed'])
            finally: runtime.close_publishers()
        with patch('app.runtime.create_pubsub_client', return_value=client) as create, \
                patch('app.google_pubsub.client_configuration', side_effect=AssertionError('Repeated credentials parsing')):
            asyncio.run(exercise())
        create.assert_called_once(); self.assertEqual(client.publish.call_count, 10)

    def test_engine_pubsub_loads_credentials_on_cache_miss_only(self):
        client = MagicMock(); client.publish.return_value.result.return_value = 'confirmed'
        credentials = {'type': 'service_account', 'project_id': 'qa', 'client_email': 'test@example.invalid',
                       'private_key': 'test-only', 'token_uri': 'https://example.invalid/token'}
        async def exercise():
            adapter = EngineMessaging()
            try:
                for _ in range(10):
                    await adapter.call('pubsub', 'publish', {'serviceAccountJson': json.dumps(credentials)},
                        {'topic': 'test', 'waitForDelivery': True}, {})
            finally: await adapter.close()
        with patch('google.cloud.pubsub_v1.PublisherClient', __name__='PublisherClient', return_value=client), \
                patch('google.oauth2.service_account.Credentials.from_service_account_info', return_value=object()) as load:
            asyncio.run(exercise())
        load.assert_called_once()

    def test_pubsub_failed_pull_closes_transport(self):
        subscriber = MagicMock(); subscriber.pull.side_effect = ValueError('pull failed')
        with patch('app.runtime.create_pubsub_client', return_value=subscriber):
            with self.assertRaisesRegex(ValueError, 'pull failed'):
                asyncio.run(WorkflowRuntime().messaging('pubsub', {'resourceId': 'c', 'operation': 'pull'},
                    context('pubsub', {'projectId': 'qa'})))
        subscriber.close.assert_called_once()

    def test_pubsub_manual_confirmation_keeps_transport_until_last_ack(self):
        subscriber = MagicMock()
        subscriber.pull.return_value.received_messages = [types.SimpleNamespace(ack_id=str(i), message=
            types.SimpleNamespace(message_id=str(i), data=b'test', attributes={}, publish_time=None)) for i in range(2)]
        async def exercise():
            runtime = WorkflowRuntime()
            value = await runtime.messaging('pubsub', {'resourceId': 'c', 'operation': 'pull', 'acknowledgeMode': 'Client', 'maxMessages': 2},
                context('pubsub', {'projectId': 'qa'}))
            subscriber.close.assert_not_called()
            first, second = [item['ackId'] for item in value['messages']]
            await runtime.confirm_messages([first])
            subscriber.close.assert_not_called()
            await runtime.confirm_messages([second])
            subscriber.close.assert_called_once()
        with patch('app.runtime.create_pubsub_client', return_value=subscriber): asyncio.run(exercise())

    def test_listener_notifications_cancel_without_orphan_waiters(self):
        # No reader thread/process is needed to exercise the cross-thread handoff.
        listener = object.__new__(java_bridge.SapJcoListener)
        listener._events = queue.Queue(2); listener._closed = threading.Event()
        listener._event_waiters_lock = threading.Lock(); listener._event_waiters = set()
        listener.process = MagicMock(); listener.process.poll.return_value = None
        async def exercise():
            for i in range(50):
                task = asyncio.create_task(listener.next_event(timeout=2))
                await asyncio.sleep(0)
                thread = threading.Thread(target=listener._put_event, args=({'value': i},))
                thread.start()
                self.assertEqual((await task)['value'], i); thread.join()
            pending = asyncio.create_task(listener.next_event())
            await asyncio.sleep(0); pending.cancel()
            with self.assertRaises(asyncio.CancelledError): await pending
            self.assertEqual(listener._event_waiters, set())
            with self.assertRaises(java_bridge.JavaBridgeError): await listener.next_event(timeout=.01)
            self.assertEqual(listener._event_waiters, set())
        asyncio.run(exercise())


if __name__ == '__main__': unittest.main()
