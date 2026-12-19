"""Regression cases for typed activity settings, ordered commits and cleanup."""
import asyncio
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.faults import MinaFault
from app.kafka_payload import KafkaBatch
from app.message_state import MessageStateException, operate
from app.models import Activity, SharedResource
from app.runtime import WorkflowRuntime
from app.sap import SapAdapter


def message(partition, offset):
    item = MagicMock()
    item.topic.return_value = 'orders'
    item.partition.return_value = partition
    item.offset.return_value = offset
    item.error.return_value = None
    item.key.return_value = b''
    item.value.return_value = b'order'
    item.timestamp.return_value = (0, 0)
    item.headers.return_value = []
    return item


class ActivitySafety(unittest.IsolatedAsyncioTestCase):
    def test_text_false_does_not_spawn_or_lose_subtask_output(self):
        from backend.tests import test_python_mapper_parity as parity
        check = parity.PythonMapperParityTests()
        project = check.project(input_mappings={'result': '${last}'})
        task = project['tasks'][0]
        child = check.project(input_mappings={'result': '${input}'})['tasks'][0]
        child.update(id='child', name='Child', kind='subtask')
        project['tasks'].append(child)
        task['activities'].insert(1, dict(id='Call', name='Call', type='call_task',
            config={'taskId': 'child', 'spawn': 'false', 'inputMappings': {'payload': '${input}'}}))
        task['transitions'] = [dict(id='t0', source='Start', target='Call'),
                               dict(id='t1', source='Call', target='End')]
        payload = {'amount': 0, 'items': [False, 'ok']}
        check.assert_studio(project, payload, payload)
        check.assert_exports(project, payload, payload, test_zip=True)

    async def test_unconfirmed_pubsub_batch_releases_every_handle(self):
        runtime = WorkflowRuntime()
        ctx = dict(last={}, properties={}, _deliveryScope=set(), resources={
            'p': SharedResource(id='p', type='pubsub', name='PubSub', config={'mode': 'memory'})})
        for data in ('A', 'B'):
            await runtime.messaging('pubsub', dict(operation='publish', resourceId='p', topic='t', data=data), ctx)
        cfg = dict(operation='pull', resourceId='p', subscription='t', acknowledgeMode='Client', maxMessages=2)
        received = await runtime.messaging('pubsub', cfg, ctx)
        self.assertEqual(len(received['ackIds']), 2)
        await runtime.confirm_messages(received['ackId'])
        await runtime.release_delivery_scope(ctx['_deliveryScope'])
        self.assertFalse(runtime.acknowledgements)
        retry = await runtime.messaging('pubsub', cfg, ctx)
        self.assertEqual([row['data'] for row in retry['messages']], ['B'])
        await runtime.confirm_messages(retry['ackIds'])

    def test_partition_gaps_and_failed_commit(self):
        consumer = MagicMock()
        consumer.commit.return_value = []
        a, b, c, other = message(0, 7), message(0, 10), message(0, 11), message(1, 2)
        batch = KafkaBatch(consumer, [a, b, c, other])
        batch.settle(c, True)
        consumer.commit.assert_not_called()
        batch.settle(other, True)
        consumer.commit.assert_called_once_with(message=other, asynchronous=False)
        consumer.commit.side_effect = RuntimeError('commit failed')
        with self.assertRaisesRegex(RuntimeError, 'commit failed'):
            batch.settle(a, True)
        batch.settle(b, True)
        self.assertEqual(consumer.commit.call_count, 2)
        consumer.close.assert_called_once()

    async def test_kafka_manual_batch_and_cleanup(self):
        runtime = WorkflowRuntime()
        consumer = MagicMock()
        a, b, c = [message(0, offset) for offset in (1, 5, 6)]
        consumer.poll.side_effect = [a, b, c]
        consumer.commit.return_value = []
        ctx = dict(last={}, properties={}, _deliveryScope=set(), resources={
            'k': SharedResource(id='k', type='kafka', name='Kafka', config={'bootstrapServers': 'localhost'})})
        with patch('confluent_kafka.Consumer', return_value=consumer):
            result = await runtime.messaging('kafka', dict(resourceId='k', operation='get', topic='orders',
                maxMessages=3, acknowledgeMode='Manual', confirmOnSuccess='false'), ctx)
        self.assertEqual(result['messages'][0]['key'], '')
        first, second, third = result['ackIds']
        with self.assertRaises(RuntimeError):
            await runtime.confirm_messages([first, 'unknown'])
        with self.assertRaises(RuntimeError):
            await runtime.confirm_messages([first, first])
        await runtime.confirm_messages(second)
        consumer.commit.assert_not_called()
        await runtime.confirm_messages(first)
        consumer.commit.assert_called_once_with(message=b, asynchronous=False)
        self.assertEqual(ctx['_deliveryScope'], {third})
        await runtime.release_delivery_scope(ctx['_deliveryScope'])
        consumer.close.assert_called_once()
        self.assertFalse(runtime.acknowledgements)

    async def test_cancelled_manual_poll_releases_late_delivery(self):
        runtime = WorkflowRuntime()
        started, finish = threading.Event(), threading.Event()
        release = MagicMock()
        def receive():
            started.set()
            if not finish.wait(3):
                raise AssertionError('Worker timed out')
            return {'ackId': runtime.register_acknowledgement('pubsub', 'late', release=release)}
        task = asyncio.create_task(runtime._receive_batch(receive, {}, True))
        self.assertTrue(await asyncio.to_thread(started.wait, 2))
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        finish.set()
        await asyncio.gather(*runtime._pending_receives)
        release.assert_called_once()
        self.assertFalse(runtime.acknowledgements)

    async def test_sleep_rejects_invalid_input_before_waiting(self):
        runtime = WorkflowRuntime()
        ctx = dict(input={}, last=0, vars={}, properties={})
        with patch('app.runtime.asyncio.sleep') as sleep:
            for duration in (-1, True, 'NaN', 'inf', '1e1000', {}):
                activity = Activity(id='sleep', name='Sleep', type='basic',
                                    config={'operation': 'sleep', 'duration': duration})
                with self.assertRaises(MinaFault) as error:
                    await runtime.execute(activity, ctx)
                self.assertEqual(error.exception.fault_type, 'InvalidInputException')
            sleep.assert_not_called()

    def test_zero_keys_and_metadata_only(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = dict(stateFile=str(Path(directory) / 'state.db'), messageKey=0)
            claim = operate('deduplicate', cfg, {'text': 'private'})
            operate('message_receipt', dict(cfg, action='fail', claimToken=claim['claimToken']), None)
            result = operate('replay_messages', dict(cfg, metadataOnly='true'), None)
            self.assertEqual(result['messages'], [{'messageKey': '0', 'status': 'failed'}])
            for bad in (False, 0, 1.5, 'NaN', []):
                with self.assertRaises(MessageStateException):
                    operate('split_records', {'batchSize': bad}, [1, 2])
            self.assertEqual(operate('split_records', {'batchSize': '2'}, [1, 2, 3])['batches'], [[1, 2], [3]])

    def test_sap_dynamic_flags_and_invalid_settings(self):
        adapter = SapAdapter()
        cfg = dict(mode='mock', sessionID='test', transactional='false', terminateConnection='false')
        result = adapter.execute('dynamic_connection', cfg, {})
        self.assertTrue(result['connected'])
        self.assertFalse(result['transactional'])
        adapter.execute('dynamic_connection', dict(cfg, terminateConnection=True), {})
        with patch('app.sap.start_sap_worker') as worker:
            with self.assertRaises(ValueError):
                adapter.execute('dynamic_connection', {'maximumDynamicSessions': 'bad'}, {})
            worker.assert_not_called()

