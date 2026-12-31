"""Pub/Sub correctness/concurrency guards; no hosted-cloud rate claims."""
import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Event
from unittest.mock import MagicMock, patch
import types
import unittest
from app.google_pubsub import publisher_batch_delay
from app.runtime import WorkflowRuntime
from app.models import SharedResource
from tests.connector_fixtures import EngineMessaging


class PubsubThroughputTests(unittest.TestCase):
    def test_publisher_batch_delay_preserves_explicit_settings(self):
        self.assertEqual(publisher_batch_delay({'waitForDelivery': 'true'}, {}), 2)
        self.assertEqual(publisher_batch_delay({'waitForDelivery': 'false'}, {}), 10)
        self.assertEqual(publisher_batch_delay({'waitForDelivery': True}, {'batchDelayThresholdMilliseconds': 18}), 18)
        self.assertEqual(publisher_batch_delay({'batchDelayThresholdMilliseconds': 5},
                                               {'batchDelayThresholdMilliseconds': 18}), 5)

    def test_publish_bypasses_a_saturated_receiver_pool_in_engine(self):
        client = MagicMock()
        confirmation = Future()
        confirmation.set_result('confirmed')
        client.publish.return_value = confirmation
        client.topic_path.return_value = 'projects/qa/topics/test'

        async def exercise():
            loop = asyncio.get_running_loop()
            loop.set_default_executor(ThreadPoolExecutor(max_workers=1))
            entered, release = Event(), Event()
            def receiver():
                entered.set()
                release.wait(5)

            blocked = loop.run_in_executor(None, receiver)
            runtime = WorkflowRuntime()
            resource = SharedResource(id='p', name='QA', type='pubsub', config={'projectId': 'qa'})
            cfg = {'resourceId': 'p', 'topic': 'test', 'waitForDelivery': True}
            try:
                while not entered.is_set():
                    await asyncio.sleep(0)
                result = await asyncio.wait_for(runtime.messaging('pubsub', cfg, {'resources': {'p': resource}, 'last': {}}), 1)
                self.assertEqual(result['providerMessageId'], 'confirmed')
                self.assertIn('confirmationMs', result['publishTiming'])
                self.assertFalse(blocked.done())
            finally:
                release.set()
                await blocked
                runtime.close_publishers()

        with patch('app.runtime.create_pubsub_client', return_value=client) as engine_client:
            asyncio.run(exercise())
        self.assertEqual(engine_client.call_args.args[1]['batchDelayThresholdMilliseconds'], 2)

    def test_fully_qualified_topic_is_not_prefixed_twice(self):
        client=MagicMock();future=Future();future.set_result('id');client.publish.return_value=future
        async def exercise():
            runtime=WorkflowRuntime();resource=SharedResource(id='p',name='QA',type='pubsub',config={'projectId':'qa'})
            ctx={'resources':{'p':resource},'last':{},'input':{},'properties':{},'vars':{},'context':{}}
            try:
                await runtime.messaging('pubsub',{'resourceId':'p','topic':'projects/other/topics/test','waitForDelivery':True},ctx)
                client.topic_path.assert_not_called()
                self.assertEqual(client.publish.call_args.args[0],'projects/other/topics/test')
            finally:runtime.close_publishers()
        with patch('app.runtime.create_pubsub_client',return_value=client):asyncio.run(exercise())

    def test_engine_publisher_honors_endpoint_and_bounded_flow_control(self):
        client=MagicMock();future=Future();future.set_result('id');client.publish.return_value=future
        async def exercise():
            adapter = EngineMessaging()
            try:
                await adapter.call('pubsub', 'publish',{'projectId':'qa','endpoint':'regional.example.invalid'},
                    {'topic':'test','waitForDelivery':True,'flowControlMaxMessages':23,'flowControlMaxBytes':12345},{})
            finally:await adapter.close()
        with patch('google.cloud.pubsub_v1.PublisherClient', __name__='PublisherClient',return_value=client) as create:
            asyncio.run(exercise())
        self.assertEqual(create.call_args.kwargs['client_options']['api_endpoint'],'regional.example.invalid')
        flow=create.call_args.kwargs['publisher_options'].flow_control
        self.assertEqual(flow.message_limit,23);self.assertEqual(flow.byte_limit,12345)

    def test_confirmation_wait_does_not_occupy_shared_executor(self):
        futures=[];client=MagicMock();client.topic_path.return_value='projects/qa/topics/test'
        def publish(*args,**kwargs):
            value=Future();futures.append(value);return value
        client.publish.side_effect=publish
        async def exercise():
            asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=1))
            runtime=WorkflowRuntime();resource=SharedResource(id='p',name='QA',type='pubsub',config={'projectId':'qa'})
            ctx={'resources':{'p':resource},'last':{},'input':{},'properties':{},'vars':{},'context':{}}
            first=asyncio.create_task(runtime.messaging('pubsub',{'resourceId':'p','topic':'test','waitForDelivery':True},ctx))
            try:
                for _ in range(100):
                    if futures:break
                    await asyncio.sleep(.005)
                result=await asyncio.wait_for(runtime.messaging('pubsub',{'resourceId':'p','topic':'test'},ctx),.5)
                self.assertFalse(result['deliveryConfirmed']);self.assertFalse(first.done())
                for i,value in enumerate(futures):value.set_result(str(i))
                self.assertTrue((await first)['deliveryConfirmed'])
            finally:
                for value in futures:
                    if not value.done():value.set_result('cleanup')
                await asyncio.gather(first,return_exceptions=True);runtime.close_publishers()
        with patch('app.runtime.create_pubsub_client',return_value=client):asyncio.run(exercise())

    def test_engine_pull_auto_acknowledges_but_manual_mode_does_not(self):
        adapter=EngineMessaging()
        client=MagicMock()
        client.subscription_path.return_value='projects/qa/subscriptions/test'
        client.pull.return_value.received_messages=[types.SimpleNamespace(ack_id='ack',message=types.SimpleNamespace(message_id='id', data=b'body',attributes={},publish_time=None))]
        async def exercise():
            result=await adapter.call('pubsub', 'pull',{'projectId':'qa','endpoint':'regional.example.invalid'},{'subscription':'test'},None)
            self.assertEqual(result['messages'][0]['data'],'body')
            self.assertEqual(result['Attributes'], {})
            self.assertIsNone(result['PublishTime'])
            # A receive inside the job body (not the job's trigger) acks on receive.
            client.acknowledge.assert_called_once_with(request={'subscription':'projects/qa/subscriptions/test','ack_ids':['ack']})
            client.acknowledge.reset_mock()
            await adapter.call('pubsub', 'pull',{'projectId':'qa'},{'subscription':'test','acknowledgeMode':'Client'},None)
            client.acknowledge.assert_not_called()
            await adapter.close()
        with patch('google.cloud.pubsub_v1.SubscriberClient', __name__='SubscriberClient',return_value=client) as create:
            asyncio.run(exercise())
            self.assertEqual(create.call_args_list[0].kwargs['client_options']['api_endpoint'],'regional.example.invalid')

    def test_engine_pull_exposes_message_metadata_for_existing_workflow_mappings(self):
        from google.cloud import pubsub_v1
        published = datetime(2026, 1, 1, tzinfo=timezone.utc)
        client = MagicMock()
        client.pull.return_value = pubsub_v1.types.PullResponse(received_messages=[
            {'ack_id': 'ack', 'message': {'message_id': 'id-1', 'data': b'body',
             'attributes': {'category': 'orders'}, 'publish_time': published}},
        ])
        with patch('google.cloud.pubsub_v1.SubscriberClient', __name__='SubscriberClient', return_value=client):
            result = asyncio.run(EngineMessaging().call('pubsub', 'pull', {'projectId': 'qa'},
                                                   {'subscription': 'projects/qa/subscriptions/test'}, None))
        self.assertEqual(result['messages'][0], {'orderingKey': '', 'deliveryAttempt': None, 'id': 'id-1', 'messageId': 'id-1', 'data': 'body',
                         'attributes': {'category': 'orders'}, 'publishTime': published.isoformat()})
        self.assertEqual(result['MessageID'], 'id-1')
        self.assertEqual(result['Attributes'], {'category': 'orders'})
        self.assertEqual(result['Data'], 'body')

    def test_engine_manual_batch_confirms_one_delivery_and_releases_the_other(self):
        client = MagicMock()
        client.pull.return_value.received_messages = [
            types.SimpleNamespace(ack_id=handle, message=types.SimpleNamespace(message_id=handle, data=b'payload',attributes={},publish_time=None))
            for handle in ('first', 'second')
        ]
        adapter = EngineMessaging()
        subscription = 'projects/qa/subscriptions/test'

        async def exercise():
            result = await adapter.call('pubsub', 'pull', {'projectId': 'qa'},
                {'subscription': subscription, 'acknowledgeMode': 'Client', 'maxMessages': 2}, None)
            client.acknowledge.assert_not_called()
            await adapter.runtime.confirm_messages(result['messages'][0]['ackId'])
            client.close.assert_not_called()
            await adapter.close()

        with patch('google.cloud.pubsub_v1.SubscriberClient', __name__='SubscriberClient', return_value=client):
            asyncio.run(exercise())
        client.acknowledge.assert_called_once_with(request={'subscription': subscription, 'ack_ids': ['first']})
        client.modify_ack_deadline.assert_called_once_with(request={'subscription': subscription,
                                                                    'ack_ids': ['second'], 'ack_deadline_seconds': 0})
        client.close.assert_called_once()

if __name__=='__main__':unittest.main()
