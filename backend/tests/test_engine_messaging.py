import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from app.models import SharedResource
from app.runtime import WorkflowRuntime


class EngineMessagingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.runtime = WorkflowRuntime()
        self.broker = SharedResource(id='b', name='broker', type='jms', config={'mode': 'memory'})
        self.ctx = dict(resources={'b': self.broker}, last={}, context={}, properties={},
                        input={}, vars={}, _deliveryScope=set())

    async def send(self, operation, ctx=None, **options):
        return await self.runtime.messaging(self.broker.type, dict(
            resourceId='b', destination='orders', operation=operation, **options), ctx or self.ctx)

    async def test_shared_queue_reverse_order_and_scope(self):
        for self.broker.type in ('jms', 'ems'):
            jobs = [asyncio.create_task(self.send('request_reply', message=i, correlationId=str(i),
                    replyTo='answers', requestTimeout=2000)) for i in (1, 2)]
            deliveries = [await self.send('wait_request', receiveTimeout=500) for _ in jobs]
            with self.assertRaisesRegex(RuntimeError, 'Multiple'):
                await self.send('reply')
            with self.assertRaisesRegex(RuntimeError, 'no longer pending'):
                await self.send('reply', dict(self.ctx, _deliveryScope=set()), requestAckId=deliveries[0]['ackId'])
            for delivery in reversed(deliveries):
                await self.send('reply_message', requestAckId=delivery['ackId'],
                                message=delivery['body'] * 2, dynamicProperties={'status': 'ok'})
            replies = await asyncio.gather(*jobs)
            self.assertEqual([r['body'] for r in replies], [2, 4])
            self.assertTrue(all(r['properties']['status'] == 'ok' for r in replies))
            self.assertFalse(self.runtime.acknowledgements)
            self.assertFalse(self.ctx['_deliveryScope'])
            self.assertFalse(self.runtime._jms_requests)

    async def test_timeout_and_cancel_cleanup(self):
        result = await asyncio.wait_for(self.send('request_reply', requestTimeout=5, receiveTimeout=30000), 1)
        self.assertFalse(result['received'])
        request = asyncio.create_task(self.send('request_reply', temporaryReplyDestination=True, replyTo='shared'))
        delivery = await self.send('wait_request', receiveTimeout=500)
        self.assertTrue(delivery['replyTo'].startswith('_mina.reply.'))
        request.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await request
        await self.runtime.release_delivery_scope(self.ctx['_deliveryScope'])
        self.assertFalse(self.runtime._jms_requests)
        self.assertFalse((await self.send('wait_request', receiveTimeout=5))['received'])
        self.assertFalse(self.runtime._jms_waiters)

    async def test_release_wakes_waiter_and_confirm_is_single_use(self):
        await self.send('send_message', message={'order': 7})
        original = await self.send('queue_receiver', acknowledgeMode='Client')
        waiting = asyncio.create_task(self.send('wait_request', acknowledgeMode='Client', receiveTimeout=1000))
        await asyncio.sleep(0)
        await self.runtime.release_delivery_scope(self.ctx['_deliveryScope'])
        retry = await asyncio.wait_for(waiting, .5)
        self.assertEqual(retry['body'], original['body'])
        self.assertTrue(retry['headers']['JMSRedelivered'])
        self.assertNotEqual(original['ackId'], retry['ackId'])
        await self.runtime.confirm_messages(retry['ackId'])
        with self.assertRaisesRegex(RuntimeError, 'already confirmed'):
            await self.runtime.confirm_messages(retry['ackId'])
        self.assertFalse(self.runtime.acknowledgements)

    async def test_request_options_passed_to_provider(self):
        self.broker.config = dict(serverUrl='tcp://localhost:61616', driverDirectory='lib',
                                  connectionFactoryClass='qa.Factory')
        with patch('app.runtime.execute_jms', return_value={'received': True, 'body': '{"id":7}'}) as provider:
            result = await self.send('request_reply', requestTimeout=350, receiveTimeout=30000,
                                     temporaryReplyDestination=True, replyTo='named')
        self.assertEqual(result['body'], {'id': 7})
        self.assertEqual(provider.call_args.args[-1]['receiveTimeout'], 350)
        self.assertFalse(provider.call_args.args[-1]['replyTo'])

    async def test_partial_client_batch_rolls_back_once_and_releases_consumer(self):
        self.broker.config = dict(serverUrl='tcp://localhost:61616', driverDirectory='lib',
                                  connectionFactoryClass='qa.Factory')
        listener = MagicMock()
        listener.next_event = AsyncMock(side_effect=[
            {'event': 'listening'},
            {'deliveryId': 'batch', 'messages': [{'body': str(i)} for i in range(3)]},
            {'event': 'settled', 'deliveryId': 'batch'},
        ])
        with patch('app.runtime.start_jms_listener', return_value=listener):
            result = await self.send('get_queue_message', maxMessages=3, acknowledgeMode='Client')
        await self.runtime.confirm_messages(result['ackIds'][0])
        listener.acknowledge.assert_not_called()
        await self.runtime.release_delivery_scope(self.ctx['_deliveryScope'])
        listener.acknowledge.assert_called_once_with('batch', False)
        listener.close.assert_called_once()
        self.assertFalse(self.runtime._jms_delivery_listeners)
        self.assertFalse(self.runtime.acknowledgements)
