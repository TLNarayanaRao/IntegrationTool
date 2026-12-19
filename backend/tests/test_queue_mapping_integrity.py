"""Regression tests for local broker ownership, FIFO redelivery and loop planning."""
import asyncio
import unittest

from app.models import Activity, SharedResource
from app.runtime import WorkflowRuntime
from backend.tests import test_python_mapper_parity as parity


def context(kind):
    resource = SharedResource(id='c', type=kind, name='Broker', config={'mode': 'memory'})
    return dict(input={}, resources={'c': resource}, properties={}, vars={}, last={}, context={}, _deliveryScope=set())


class QueueMappingIntegrity(unittest.TestCase):
    def test_batch_redelivery_preserves_order_and_contents(self):
        async def check(kind, send, get, use_scope):
            runtime = WorkflowRuntime()
            ctx = context(kind)
            options = dict(resourceId='c', destination='events')
            for i in range(5):
                value = {'ids': [i]}
                await runtime.messaging(kind, dict(options, operation=send, data=value), ctx)
                value['ids'].clear()
            first = await runtime.messaging(kind, dict(options, operation=get, maxMessages=4,
                                                       acknowledgeMode='Client'), ctx)
            self.assertEqual([m['data']['ids'] for m in first['messages']], [[0], [1], [2], [3]])
            first['messages'][0]['data']['ids'].append('changed')
            await runtime.confirm_messages(first['ackIds'][1])
            if use_scope:
                await runtime.release_delivery_scope(ctx['_deliveryScope'])
            else:
                await runtime.release_unconfirmed(first)
            self.assertFalse(runtime.acknowledgements)
            self.assertFalse(ctx['_deliveryScope'])
            again = await runtime.messaging(kind, dict(options, operation=get, maxMessages=5), ctx)
            self.assertEqual([m['data']['ids'] for m in again['messages']], [[0], [2], [3], [4]])
            self.assertFalse(again['ackIds'])

        for args in [('kafka', 'send', 'get'), ('pubsub', 'publish', 'pull'),
                     ('jms', 'send_message', 'receive_message'), ('ems', 'queue_sender', 'queue_receiver')]:
            for scope in (False, True):
                with self.subTest(provider=args[0], scope=scope):
                    asyncio.run(check(*args, scope))

    def test_partition_selection_leaves_unmatched_messages_in_place(self):
        async def check():
            runtime = WorkflowRuntime()
            ctx = context('kafka')
            cfg = dict(resourceId='c', topic='orders')
            for i in range(6):
                await runtime.messaging('kafka', dict(cfg, operation='send', partitionId=i % 2, data=i), ctx)
            selected = await runtime.messaging('kafka', dict(cfg, operation='get', partition=1, offset=1), ctx)
            self.assertEqual([m['data'] for m in selected['messages']], [3])
            rest = await runtime.messaging('kafka', dict(cfg, operation='get', maxMessages=6), ctx)
            self.assertEqual([m['data'] for m in rest['messages']], [0, 1, 2, 4, 5])
        asyncio.run(check())

    def test_amqp_unconfirmed_delivery_isolated_from_edits(self):
        async def check():
            runtime = WorkflowRuntime()
            ctx = context('amqp')
            async def operation(op, **kwargs):
                config = dict(resourceId='c', queueName='orders', operation=op, **kwargs)
                return await runtime.execute(Activity(id=op, name=op, type='amqp', config=config), ctx)
            for i in range(3):
                ctx['last'] = {'items': [i]}
                await operation('send')
                ctx['last']['items'].clear()
            for i in range(2):
                message = await operation('get', acknowledgeMode='Client')
                self.assertEqual(message['body'], {'items': [i]})
                message['body']['items'].clear()
            await runtime.release_delivery_scope(ctx['_deliveryScope'])
            for i in range(3):
                message = await operation('get')
                self.assertEqual(message['body'], {'items': [i]})
                self.assertNotIn('ackId', message)
        asyncio.run(check())

    def test_out_of_order_nested_mappings_and_similar_prefixes(self):
        check = parity.PythonMapperParityTests()
        project = check.project(input_mappings={
            'result.row.lines.id': 'current()/id',
            'result.row.lines': {'$rule': 'for-each', 'select': 'current()/items'},
            'result.rows': {'$rule': 'copy-of', 'select': '${input.rows}'},
            'result.row': {'$rule': 'for-each', 'select': '${input.rows}'},
            'result.row.number': 'position()',
            'result.rowCount': '${input.total}'})
        payload = {'rows': [{'items': [{'id': 0}, {'id': 2}]}, {'items': []}], 'total': 2}
        expected = {'row': [{'lines': [{'id': 0}, {'id': 2}], 'number': 1}, {'lines': [], 'number': 2}],
                    'rows': payload['rows'], 'rowCount': 2}
        check.assert_studio(project, payload, expected)
        check.assert_exports(project, payload, expected, test_zip=True)
