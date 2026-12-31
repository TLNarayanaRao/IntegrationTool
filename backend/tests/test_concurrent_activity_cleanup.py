"""Transaction isolation and cleanup at connector and orchestration boundaries."""
import asyncio
import threading
import unittest
from unittest.mock import AsyncMock, Mock, patch

from app.runtime import WorkflowRuntime


class ConcurrentCleanup(unittest.IsolatedAsyncioTestCase):
    def test_snapshot_has_one_owner_and_stable_nested_output_index(self):
        runtime = WorkflowRuntime()
        for marker in ('a', 'b'):
            runtime._active_execution[marker] = dict(
                projectId='p', taskId='main', correlationId=marker,
                logs=[{'message': marker}] * 1001, activities={'step': marker},
                tasks={'main': {'activities': {'step': marker}}})
        snapshot = runtime.execution_snapshot('p', 'main')
        self.assertEqual(snapshot['logs'], [{'message': 'a'}] * 1000)
        self.assertEqual(snapshot['runId'], snapshot['activityOutputs']['step'])
        runtime._active_execution.pop('a')['tasks']['main']['activities']['late'] = 1
        self.assertNotIn('late', snapshot['taskOutputs']['main']['activities'])
        self.assertEqual(runtime.execution_snapshot('p')['correlationId'], 'b')

    async def test_a_receive_keeps_its_connection_unless_settlement_fails(self):
        runtime = WorkflowRuntime()
        for failure in (True, False):
            listener = Mock()
            listener.next_event = AsyncMock(side_effect=[
                {'event': 'listening'}, {'deliveryId': 'd', 'body': '{"id":42}'}])
            with patch('app.runtime.start_jms_listener', return_value=listener), patch(
                    'app.runtime.settle_jms_delivery', new_callable=AsyncMock) as settle:
                if failure:
                    settle.side_effect = RuntimeError('settlement failed')
                receive = runtime._receive_jms('jms', 'r', {}, 'q',
                    {'operation': 'get_queue_message', 'confirmOnSuccess': True}, {}, False)
                if failure:
                    with self.assertRaisesRegex(RuntimeError, 'settlement failed'):
                        await receive
                else:
                    self.assertEqual((await receive)['body'], {'id': 42})
                settle.assert_awaited_once_with(listener, 'd', True)
                # The connection has no consumer between receives, so it may stay warm.
                self.assertEqual(listener.close.call_count, int(failure))
                self.assertEqual(len(runtime._jms_delivery_listeners), int(not failure))

    def test_failed_listener_does_not_skip_other_clients_or_executor(self):
        runtime = WorkflowRuntime()
        bad, good = Mock(), Mock()
        bad.close.side_effect = RuntimeError('bridge failure')
        runtime._jms_delivery_listeners.update({('a', None): bad, ('b', None): good})
        executor = runtime._kafka_executor = Mock()
        with self.assertLogs('app.runtime', level='ERROR'):
            runtime.close_publishers()
        good.close.assert_called_once()
        executor.shutdown.assert_called_once()
        self.assertFalse(runtime._jms_delivery_listeners)

    async def test_shutdown_waits_for_late_manual_receive(self):
        runtime = WorkflowRuntime()
        entered, resume = threading.Event(), threading.Event()

        def poll():
            entered.set()
            resume.wait(5)
            return {'ackId': 'late'}

        runtime.release_unconfirmed = AsyncMock()
        worker = asyncio.create_task(runtime._receive_batch(poll, {}, True))
        runtime._detached_runs.add(worker)
        worker.add_done_callback(runtime._detached_runs.discard)
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 3))
            draining = asyncio.create_task(runtime.drain_background(cancel=True))
            await asyncio.wait_for(asyncio.gather(worker, return_exceptions=True), 2)
            self.assertTrue(worker.cancelled())
            self.assertFalse(draining.done())
        finally:
            resume.set()
        await asyncio.wait_for(draining, 3)
        runtime.release_unconfirmed.assert_awaited_once_with({'ackId': 'late'})
        self.assertFalse(runtime._pending_receives)
        self.assertFalse(runtime._detached_runs)
