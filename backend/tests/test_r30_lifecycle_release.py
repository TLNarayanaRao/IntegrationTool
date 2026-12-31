"""A job that is cancelled twice still releases its locks, database sessions and deliveries."""
import asyncio
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.debugger import DebugManager
from app.models import Activity, GroupDefinition, ProcessDefinition, SharedResource, Transition
from app.runtime import WorkflowRuntime


def process(*groups):
    steps = [Activity(id='start', name='Start', type='start'), Activity(id='sql', name='SQL', type='jdbc', config={'resourceId': 'db', 'sql': 'SELECT 1'}),
             Activity(id='end', name='End', type='end')]
    return ProcessDefinition(id='main', name='Main', activities=steps, groups=list(groups),
                             transitions=[Transition(id='a', source='start', target='sql'), Transition(id='b', source='sql', target='end')])


class DoubleCancellation(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.runtime = WorkflowRuntime()
        self.resources = {'db': SharedResource(id='db', name='DB', type='jdbc', config={'driver': 'sqlite', 'url': ':memory:'})}
        self.connection, self.busy, self.go_on = MagicMock(), threading.Event(), threading.Event()
        self.addCleanup(self.go_on.set)
        self.before = set(threading.enumerate())

    def statement(self, *_arguments):
        self.busy.set()
        self.go_on.wait(10)
        return {'rows': []}

    async def cancel_twice(self, job):
        """A timeout and then Stop, while the database still works on a statement."""
        self.assertTrue(await asyncio.to_thread(self.busy.wait, 5))
        for _ in range(3):
            job.cancel()
            await asyncio.sleep(.05)
        self.go_on.set()
        with self.assertRaises(asyncio.CancelledError):
            await job

    async def no_transaction_worker(self):
        for _ in range(100):
            left = [thread.name for thread in threading.enumerate() if thread not in self.before and thread.name.startswith('mina-jdbc-tx')]
            if not left:
                return
            await asyncio.sleep(.02)
        self.fail(f'still running: {left}')

    async def test_every_group_is_released(self):
        flow = process(GroupDefinition(id='outer', name='Outer', type='critical_section', config={'lockName': 'orders'}),
                       GroupDefinition(id='tx', name='Tx', type='transaction_jdbc', member_activity_ids=['sql'], parent_group_id='outer', config={'resourceId': 'db'}))
        with patch('app.runtime.jdbc_adapter', SimpleNamespace(connect=lambda _config: self.connection, execute=self.statement)):
            job = asyncio.create_task(self.runtime.run(flow, {}, self.resources))
            while 'orders' not in self.runtime.group_locks and not job.done():
                await asyncio.sleep(.01)
            self.assertFalse(job.done(), job.done() and job.result())
            lock = self.runtime.group_locks['orders']
            await self.cancel_twice(job)
        self.connection.rollback.assert_called_once()
        self.connection.close.assert_called_once()
        self.connection.commit.assert_not_called()
        self.assertFalse(lock.locked(), 'every later job would wait for the lock')
        self.assertFalse(self.runtime._jdbc_transaction_workers)
        await self.no_transaction_worker()

    async def test_a_session_that_opens_late_is_closed(self):
        def connect(_config):
            self.busy.set()
            self.go_on.wait(10)
            return self.connection
        flow = process(GroupDefinition(id='tx', name='Tx', type='transaction_jdbc', member_activity_ids=['sql'], config={'resourceId': 'db'}))
        with patch('app.runtime.jdbc_adapter', SimpleNamespace(connect=connect, execute=self.statement)):
            await self.cancel_twice(asyncio.create_task(self.runtime.run(flow, {}, self.resources)))
        self.connection.close.assert_called_once()
        await self.no_transaction_worker()

    async def test_every_delivery_is_released(self):
        released, scope = [], set()

        async def release(number):
            await asyncio.sleep(.1)
            released.append(number)
        for number in range(4):
            token = self.runtime.register_acknowledgement('kafka', str(number), release=lambda number=number: release(number))
            self.runtime.track_delivery(scope, {'ackId': token})
        job = asyncio.create_task(self.runtime.release_delivery_scope(scope))
        for _ in range(3):
            await asyncio.sleep(.03)
            job.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await job
        self.assertEqual(sorted(released), [0, 1, 2, 3])
        self.assertFalse(self.runtime.acknowledgements)

    async def test_a_receipt_is_confirmed_although_the_job_is_stopped_meanwhile(self):
        """Every worker thread is busy, so the confirmation waits for one when Stop arrives."""
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=1))
        steps = [Activity(id='start', name='Start', type='start'), Activity(id='confirm', name='Confirm', type='confirm', config={'ackId': '${input.ackId}'}),
                 Activity(id='end', name='End', type='end')]
        links = [Transition(id='a', source='start', target='confirm'), Transition(id='b', source='confirm', target='end')]
        for automatic in (False, True):
            with self.subTest(automatic=automatic):
                self.go_on.clear()
                settled, runtime = [], self.runtime
                token = runtime.register_acknowledgement('pubsub', 'm', lambda: asyncio.to_thread(settled.append, 'confirmed'),
                                                         lambda: asyncio.to_thread(settled.append, 'released'))
                runtime.acknowledgements[token]['autoConfirm'] = automatic
                flow = ProcessDefinition(id='main', name='Main', activities=[steps[0], steps[2]] if automatic else steps,
                                         transitions=[Transition(id='c', source='start', target='end')] if automatic else links)
                blocker = asyncio.ensure_future(asyncio.to_thread(self.go_on.wait, 10))
                await asyncio.sleep(.05)
                delivery = {'ackId': token}
                job = asyncio.create_task(runtime.run(flow, delivery, {}, None, 'start', event_output=delivery, delivery_scope=set()))
                while token in runtime.acknowledgements:
                    self.assertFalse(job.done(), job.done() and job.result())
                    await asyncio.sleep(.01)
                job.cancel()
                await asyncio.sleep(.05)
                self.go_on.set()
                with self.assertRaises(asyncio.CancelledError):
                    await job
                await blocker
                self.assertEqual(settled, ['confirmed'])
    async def test_a_confirmed_job_is_reported_as_completed_although_stop_arrives_with_the_confirmation(self):
        runtime, reported, confirming, confirmed = self.runtime, [], asyncio.Event(), asyncio.Event()

        async def confirm():
            confirming.set()
            await confirmed.wait()
        token = runtime.register_acknowledgement('pubsub', 'm', confirm)
        runtime.acknowledgements[token]['autoConfirm'] = True
        flow = ProcessDefinition(id='main', name='Main', activities=[Activity(id='start', name='Start', type='start'), Activity(id='end', name='End', type='end')],
                                 transitions=[Transition(id='a', source='start', target='end')])

        async def listener():
            delivery, scope = {'ackId': token}, {token}
            try:
                result = await runtime.run(flow, delivery, {}, None, 'start', event_output=delivery, delivery_scope=scope)
            finally:
                await runtime.release_delivery_scope(scope)
            reported.append(result.status)
            await asyncio.sleep(0)
            reported.append('the listener went on')
        job = asyncio.create_task(listener())
        await asyncio.wait_for(confirming.wait(), 5)
        job.cancel()
        await asyncio.sleep(.05)
        confirmed.set()
        with self.assertRaises(asyncio.CancelledError):
            await job
        self.assertEqual(reported, ['completed'])

    async def test_a_debug_session_confirms_its_receipt_although_it_is_stopped_meanwhile(self):
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=1))
        settled, runtime = [], self.runtime
        token = runtime.register_acknowledgement('pubsub', 'm', lambda: asyncio.to_thread(settled.append, 'confirmed'),
                                                 lambda: asyncio.to_thread(settled.append, 'released'))
        runtime.acknowledgements[token]['autoConfirm'] = True
        blocker = asyncio.ensure_future(asyncio.to_thread(self.go_on.wait, 10))
        await asyncio.sleep(.05)
        job = asyncio.create_task(DebugManager(runtime)._settle_event({'deliveryScope': {token}, 'logs': []}, True))
        while token in runtime.acknowledgements:
            await asyncio.sleep(.01)
        job.cancel()
        await asyncio.sleep(.05)
        self.go_on.set()
        with self.assertRaises(asyncio.CancelledError):
            await job
        await blocker
        self.assertEqual(settled, ['confirmed'])

    async def test_cleanup_that_hangs_does_not_hold_the_caller_for_ever(self):
        ended = asyncio.Event()

        async def hang():
            await ended.wait()
        job = asyncio.create_task(self.runtime._run_to_end(hang(), limit=.2))
        await asyncio.sleep(.01)
        job.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(job, 3)
        ended.set()


if __name__ == '__main__':
    unittest.main()
