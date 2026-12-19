"""Regression tests for the 2026-12-18 product audit runtime findings."""
import asyncio
import json
import sqlite3
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from lxml import etree

from app import delivery_recovery
from app.data_formats import DataFormats, json_from_xml
from app.mapping_literals import parse_literal
from app.message_state import MessageStateException, operate
from app.models import Activity, GroupDefinition, ProcessDefinition, SharedResource, Transition
from app.runtime import WorkflowRuntime
from app.script_transform import Parser


def activity(identifier, kind='basic', operation='empty', **config):
    return Activity(id=identifier, type=kind, name=identifier.title(), config={'operation': operation, **config})


def kafka_message(partition, offset, value=b'{}'):
    item = MagicMock()
    item.error.return_value = None
    item.topic.return_value = 'orders'
    item.partition.return_value = partition
    item.offset.return_value = offset
    item.timestamp.return_value = (0, 1)
    item.headers.return_value = []
    item.key.return_value = None
    item.value.return_value = value
    return item


class GroupUnwindTests(unittest.TestCase):
    def test_end_inside_transaction_group_commits(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'tx.sqlite'
            connection = sqlite3.connect(path); connection.execute('create table events (value text)'); connection.commit(); connection.close()
            resource = SharedResource(id='db', type='jdbc', name='DB', config={'driver': 'sqlite', 'url': str(path)})
            process = ProcessDefinition(
                id='tx-end', name='Tx End',
                activities=[activity('start', 'start'),
                            activity('insert', 'jdbc', operation='insert', resourceId='db', sql='insert into events(value) values (?)', parameters=['x']),
                            activity('reply', 'http_response', statusCode=200)],
                transitions=[Transition(id='a', source='start', target='insert'), Transition(id='b', source='insert', target='reply')],
                groups=[GroupDefinition(id='tx', type='transaction_jdbc', name='Transaction', member_activity_ids=['insert', 'reply'], config={'resourceId': 'db'})],
            )
            result = asyncio.run(WorkflowRuntime().run(process, {}, {'db': resource}))
            self.assertEqual(result.status, 'completed', result.logs)
            connection = sqlite3.connect(path)
            self.assertEqual(connection.execute('select count(*) from events').fetchone()[0], 1)
            connection.close()

    def test_end_inside_critical_section_releases_lock(self):
        process = ProcessDefinition(
            id='cs-end', name='CS End',
            activities=[activity('start', 'start'), activity('work', 'log', message='x'), activity('reply', 'http_response', statusCode=200)],
            transitions=[Transition(id='a', source='start', target='work'), Transition(id='b', source='work', target='reply')],
            groups=[GroupDefinition(id='lock', type='critical_section', name='Locked', member_activity_ids=['work', 'reply'], config={'lockName': 'audit-end-lock'})],
        )
        runtime = WorkflowRuntime()

        async def twice():
            first = await asyncio.wait_for(runtime.run(process, {}), 5)
            second = await asyncio.wait_for(runtime.run(process, {}), 5)
            return first, second, runtime.group_locks.get('audit-end-lock')

        first, second, lock = asyncio.run(twice())
        self.assertEqual((first.status, second.status), ('completed', 'completed'))
        self.assertTrue(lock is None or not lock.locked())

    def test_critical_section_lock_wait_is_bounded(self):
        process = ProcessDefinition(
            id='cs-timeout', name='CS Timeout',
            activities=[activity('start', 'start'), activity('work', 'log', message='x'), activity('end', 'end')],
            transitions=[Transition(id='a', source='start', target='work'), Transition(id='b', source='work', target='end')],
            groups=[GroupDefinition(id='lock', type='critical_section', name='Locked', member_activity_ids=['work'],
                                    config={'lockName': 'audit-held-lock', 'lockTimeoutSeconds': 0.05})],
        )
        runtime = WorkflowRuntime()

        async def blocked():
            held = runtime.group_locks.setdefault('audit-held-lock', asyncio.Lock())
            await held.acquire()
            try:
                return await asyncio.wait_for(runtime.run(process, {}), 5)
            finally:
                held.release()

        result = asyncio.run(blocked())
        self.assertEqual(result.status, 'failed')
        self.assertTrue(any('timed out' in str(entry.get('message')) for entry in result.logs))


class ParallelBranchTests(unittest.TestCase):
    def fan_out(self, with_catch=True):
        activities = [activity('start', 'start'), activity('fan', 'log', message='fan'),
                      activity('a', 'throw', message='branch failed'), activity('b', 'log', message='b'),
                      activity('join', 'log', message='join'), activity('end', 'end')]
        transitions = [Transition(id='1', source='start', target='fan'),
                       Transition(id='2', source='fan', target='a'), Transition(id='3', source='fan', target='b'),
                       Transition(id='4', source='a', target='join'), Transition(id='5', source='b', target='join'),
                       Transition(id='6', source='join', target='end')]
        if with_catch:
            activities += [activity('catch', 'catch'), activity('handled', 'log', message='handled'), activity('end2', 'end')]
            transitions += [Transition(id='7', source='catch', target='handled'), Transition(id='8', source='handled', target='end2')]
        return ProcessDefinition(id='fan', name='Fan', activities=activities, transitions=transitions)

    def test_branch_fault_is_caught_once_by_the_parent_and_join_does_not_run(self):
        result = asyncio.run(WorkflowRuntime().run(self.fan_out(), {}))
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertIn('handled', result.activity_outputs)
        self.assertNotIn('join', result.activity_outputs)
        caught = [entry for entry in result.logs if entry.get('kind') == 'exception']
        self.assertEqual(len(caught), 1)

    def test_uncaught_branch_fault_fails_the_job(self):
        result = asyncio.run(WorkflowRuntime().run(self.fan_out(with_catch=False), {}))
        self.assertEqual(result.status, 'failed')
        self.assertNotIn('join', result.activity_outputs)

    def test_branch_variable_writes_are_merged_after_the_join(self):
        class Writer(WorkflowRuntime):
            seen = None
            async def execute(self, current, ctx):
                if current.id in ('a', 'b'):
                    ctx['vars'][f'from_{current.id}'] = current.id.upper()
                    ctx['vars']['shared'] = current.id
                    return {}
                if current.id == 'join':
                    Writer.seen = dict(ctx['vars'])
                    return {}
                return await super().execute(current, ctx)

        process = ProcessDefinition(
            id='merge', name='Merge',
            activities=[activity('start', 'start'), activity('fan'), activity('a'), activity('b'), activity('join'), activity('end', 'end')],
            transitions=[Transition(id='1', source='start', target='fan'), Transition(id='2', source='fan', target='a'),
                         Transition(id='3', source='fan', target='b'), Transition(id='4', source='a', target='join'),
                         Transition(id='5', source='b', target='join'), Transition(id='6', source='join', target='end')])
        result = asyncio.run(Writer().run(process, {}))
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual((Writer.seen['from_a'], Writer.seen['from_b']), ('A', 'B'))
        self.assertEqual(Writer.seen['shared'], 'b')  # deterministic: process activity order, later wins
        self.assertTrue(any('both wrote variable' in str(entry.get('message')) for entry in result.logs))


class AcknowledgementTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_delivery_settles_exactly_once(self):
        runtime = WorkflowRuntime()
        release = MagicMock()

        def broken():
            raise RuntimeError('broker unavailable')

        token = runtime.register_acknowledgement('kafka', 'm1', broken, release)
        with self.assertRaisesRegex(RuntimeError, 'broker unavailable'):
            await runtime.confirm_messages(token)
        release.assert_not_called()  # the failed confirm already settled it (no double nack/count)
        self.assertNotIn(token, runtime.acknowledgements)
        pending = runtime.acknowledgements[runtime.register_acknowledgement('kafka', 'm2', MagicMock(), release)]
        pending['release'](); pending['callback'](); pending['release']()
        release.assert_called_once()

    def test_kafka_batch_settles_each_record_once(self):
        from app.kafka_payload import KafkaBatch
        consumer = MagicMock()
        consumer.commit.side_effect = RuntimeError('commit failed')
        first, second = kafka_message(0, 1), kafka_message(0, 2)
        batch = KafkaBatch(consumer, [first, second])
        with self.assertRaises(RuntimeError):
            batch.settle(first, True)
        batch.settle(first, False)  # release after the failed confirm: no-op
        self.assertEqual(batch.remaining, 1)
        consumer.close.assert_not_called()
        batch.settle(second, False)
        self.assertEqual(batch.remaining, 0)
        consumer.close.assert_called_once()

    def kafka_context(self, **extra):
        return dict(last={}, properties={}, context={}, _deliveryScope=set(), resources={
            'k': SharedResource(id='k', type='kafka', name='Kafka', config={'bootstrapServers': 'localhost'})}, **extra)

    async def test_triggering_kafka_receipt_commits_only_after_confirmation(self):
        runtime = WorkflowRuntime()
        consumer = MagicMock()
        consumer.poll.side_effect = [kafka_message(0, 4), None]
        consumer.commit.return_value = []
        ctx = self.kafka_context(_eventReceive=True)
        with patch('confluent_kafka.Consumer', return_value=consumer) as create:
            result = await runtime.messaging('kafka', dict(resourceId='k', operation='receive', topic='orders'), ctx)
        self.assertEqual(result['count'], 1)
        self.assertFalse(create.call_args.args[0]['enable.auto.commit'])
        consumer.commit.assert_not_called()
        await runtime.confirm_auto_deliveries(ctx['_deliveryScope'])
        consumer.commit.assert_called_once()
        consumer.close.assert_called_once()

    async def test_kafka_receive_in_the_job_body_commits_on_receive(self):
        runtime = WorkflowRuntime()
        consumer = MagicMock()
        consumer.poll.side_effect = [kafka_message(0, 4), None]
        ctx = self.kafka_context()
        with patch('confluent_kafka.Consumer', return_value=consumer) as create:
            result = await runtime.messaging('kafka', dict(resourceId='k', operation='receive', topic='orders'), ctx)
        self.assertEqual(result['count'], 1)
        self.assertTrue(create.call_args.args[0]['enable.auto.commit'])
        consumer.close.assert_called_once()  # closing commits; nothing is held open
        self.assertFalse(ctx['_deliveryScope'])
        self.assertFalse(runtime.acknowledgements)

    def starter_process(self, fail):
        activities = [activity('read', 'kafka', operation='receive', resourceId='k', topic='orders'),
                      activity('next', 'throw', message='downstream failed') if fail else activity('next', 'log', message='ok'),
                      activity('end', 'end')]
        return ProcessDefinition(id='consume', name='Consume', activities=activities,
                                 transitions=[Transition(id='a', source='read', target='next'), Transition(id='b', source='next', target='end')])

    async def test_starter_kafka_receipt_follows_the_job_outcome(self):
        resource = SharedResource(id='k', type='kafka', name='Kafka', config={'bootstrapServers': 'localhost'})
        for fail in (True, False):
            with self.subTest(fail=fail):
                consumer = MagicMock()
                consumer.poll.side_effect = [kafka_message(0, 9), None]
                consumer.commit.return_value = []
                runtime = WorkflowRuntime()
                with patch('confluent_kafka.Consumer', return_value=consumer):
                    result = await runtime.run(self.starter_process(fail), {}, {'k': resource})
                self.assertEqual(result.status, 'failed' if fail else 'completed')
                self.assertEqual(consumer.commit.call_count, 0 if fail else 1)
                consumer.close.assert_called_once()
                self.assertFalse(runtime.acknowledgements)

    async def test_failed_auto_confirm_keeps_the_job_completed(self):
        resource = SharedResource(id='k', type='kafka', name='Kafka', config={'bootstrapServers': 'localhost'})
        consumer = MagicMock()
        consumer.poll.side_effect = [kafka_message(0, 9), None]
        consumer.commit.side_effect = RuntimeError('commit rejected')
        runtime = WorkflowRuntime()
        with patch('confluent_kafka.Consumer', return_value=consumer):
            result = await runtime.run(self.starter_process(False), {}, {'k': resource})
        self.assertEqual(result.status, 'completed')
        self.assertTrue(any(entry.get('confirmationFailed') for entry in result.logs))
        consumer.close.assert_called_once()

    async def test_pubsub_held_receipt_extends_its_ack_deadline(self):
        client = MagicMock()
        client.subscription_path.return_value = 'projects/qa/subscriptions/s'
        client.pull.return_value.received_messages = [SimpleNamespace(
            ack_id='ack', message=SimpleNamespace(message_id='m', data=b'x', attributes={}, publish_time=None))]
        runtime = WorkflowRuntime()
        ctx = dict(last={}, properties={}, context={}, _deliveryScope=set(), _eventReceive=True, resources={
            'p': SharedResource(id='p', type='pubsub', name='PubSub', config={'projectId': 'qa', 'authenticationType': 'adc'})})
        with patch('app.runtime.create_pubsub_client', return_value=client):
            await runtime.messaging('pubsub', dict(resourceId='p', operation='pull', subscription='s',
                                                    ackExtensionIntervalSeconds=1), ctx)
        client.acknowledge.assert_not_called()
        await asyncio.sleep(1.3)
        extended = [call for call in client.modify_ack_deadline.call_args_list
                    if call.kwargs['request']['ack_deadline_seconds'] > 0]
        self.assertTrue(extended)
        await runtime.confirm_auto_deliveries(ctx['_deliveryScope'])
        client.acknowledge.assert_called_once()
        count = client.modify_ack_deadline.call_count
        await asyncio.sleep(1.2)
        self.assertEqual(client.modify_ack_deadline.call_count, count)  # stopped after settling
        client.close.assert_called_once()

    async def pubsub_pull(self, data, **options):
        client = MagicMock()
        client.subscription_path.return_value = 'projects/qa/subscriptions/s'
        client.pull.return_value.received_messages = [SimpleNamespace(
            ack_id='ack', message=SimpleNamespace(message_id='m', data=data, attributes={}, publish_time=None))]
        runtime = WorkflowRuntime()
        ctx = dict(last={}, properties={}, context={}, resources={
            'p': SharedResource(id='p', type='pubsub', name='PubSub', config={'projectId': 'qa', 'authenticationType': 'adc'})})
        with patch('app.runtime.create_pubsub_client', return_value=client):
            return await runtime.messaging('pubsub', dict(resourceId='p', operation='pull', subscription='s', **options), ctx)

    async def test_pubsub_binary_payload_is_not_corrupted(self):
        result = await self.pubsub_pull(b'\x1f\x8b\xff\x00')
        self.assertEqual(result['messages'][0]['dataEncoding'], 'base64')
        self.assertEqual(result['Data'], 'H4v/AA==')
        explicit = await self.pubsub_pull(b'text', valueDeserializer='Byte Array')
        self.assertEqual(explicit['Data'], 'dGV4dA==')
        text = await self.pubsub_pull('h\u00e9llo'.encode())
        self.assertEqual(text['Data'], 'h\u00e9llo')
        self.assertNotIn('dataEncoding', text['messages'][0])


class ExpressionTests(unittest.TestCase):
    def setUp(self):
        self.runtime = WorkflowRuntime()
        self.ctx = {'input': {'flag': True, 'missing': None, 'obj': {'a': 1}, 'amount': '1500', 'code': '200', 'n': 5},
                    'last': {}, 'vars': {}, 'properties': {}, 'activities': {}, 'context': {}}

    def test_interpolation_renders_json_values(self):
        value = self.runtime.mapping_value('f=${input.flag} m=${input.missing} o=${input.obj}', self.ctx)
        self.assertEqual(value, 'f=true m=null o={"a":1}')

    def test_secret_settings_keep_their_quotes(self):
        resolved = self.runtime.resolve({'password': '"p@ss"', 'clientSecret': "'s'", 'name': '"orders"'}, self.ctx)
        self.assertEqual(resolved, {'password': '"p@ss"', 'clientSecret': "'s'", 'name': 'orders'})

    def test_numeric_text_compares_numerically(self):
        self.assertTrue(self.runtime.condition('${input.amount} > 1000', self.ctx))
        self.assertTrue(self.runtime.condition('${input.code} = 200', self.ctx))
        self.assertFalse(self.runtime.condition('${input.code} != 200', self.ctx))
        self.assertFalse(self.runtime.condition('${input.n} > "text"', self.ctx))
        self.assertFalse(self.runtime.condition('${input.code} = "200.0"', self.ctx))

    def test_literals_keep_formatting(self):
        for text in ('00012345', '1.10', '+5', '5.', '0.1234567890123456789'):
            self.assertEqual(parse_literal(text), (text, False), text)
        self.assertEqual(parse_literal('12'), (12, True))
        self.assertEqual(parse_literal('-1.5'), (-1.5, True))
        self.assertEqual(parse_literal('0'), (0, True))


class DecimalTests(unittest.TestCase):
    def test_xsd_decimal_values_are_exact(self):
        shape = {'type': 'object', 'properties': {'a': {'type': 'number'}, 'b': {'type': 'number'}, 'c': {'type': 'number'}}}
        element = etree.fromstring('<r><a>12345678901234567.89</a><b>100</b><c>12.34</c></r>')
        value = json_from_xml(element, shape)
        self.assertEqual(value['a'], Decimal('12345678901234567.89'))
        self.assertEqual((value['b'], type(value['b'])), (100, int))
        self.assertEqual(value['c'], 12.34)
        content = DataFormats().serialize_json(value, {}, pretty_default=False)['content']
        self.assertEqual(content, '{"a":12345678901234567.89,"b":100,"c":12.34}')

    def test_script_arithmetic_is_exact(self):
        self.assertEqual(Parser('0.1 + 0.2', {}).parse(), 0.3)
        self.assertEqual(Parser('19.99 * 3', {}).parse(), 59.97)
        self.assertEqual(Parser('"12345678901234567.89" as Number', {}).parse(), Decimal('12345678901234567.89'))
        self.assertEqual(Parser('write({"a": "12345678901234567.89" as Number}, "application/json")', {}).parse(),
                         '{"a":12345678901234567.89}')
        self.assertEqual(Parser('-7.5 % 2', {}).parse(), 0.5)


class DecimalPublishTests(unittest.TestCase):
    """An xs:decimal read from XML reaches every publish path as an exact JSON number."""
    AMOUNT = '12345678901234567.89'
    EXPECTED = '{"order":{"amount":12345678901234567.89,"qty":3}}'

    def mapped(self):
        shape = {'type': 'object', 'properties': {'amount': {'type': 'number'}, 'qty': {'type': 'integer'}}}
        order = json_from_xml(etree.fromstring(f'<o><amount>{self.AMOUNT}</amount><qty>3</qty></o>'), shape)
        ctx = {'input': {'order': order}, 'last': {}, 'vars': {}, 'properties': {}, 'activities': {}, 'context': {}}
        value = WorkflowRuntime().resolve({'body': {'order': '${input.order}'}}, ctx)['body']
        self.assertEqual(value['order']['amount'], Decimal(self.AMOUNT))
        return value

    def test_kafka_value(self):
        from app.kafka_payload import encode_kafka_value
        for serializer in ('JSON', 'String'):
            self.assertEqual(encode_kafka_value(self.mapped(), serializer).decode(), self.EXPECTED)

    def test_http_request_body(self):
        import httpx
        from app import http_transport as transport
        seen = []
        with httpx.Client(transport=httpx.MockTransport(lambda request: seen.append(request.content) or httpx.Response(204))) as client:
            client._mina_lock = __import__('threading').Lock(); client._mina_routes = {}; client._mina_route_limit = 8
            with patch.object(transport, 'client_for', return_value=client):
                transport.request({'url': 'http://test', 'method': 'POST', 'body': self.mapped()})
        self.assertEqual(seen, [self.EXPECTED.encode()])

    def test_jms_body(self):
        from app import java_bridge
        with patch.object(java_bridge, 'invoke', return_value={}) as call:
            java_bridge.execute_jms({'provider': 'activemq'}, 'browse', 'orders', self.mapped())
        self.assertEqual(call.call_args.args[2]['body'].replace(' ', ''), self.EXPECTED)

    def test_pubsub_publish(self):
        client = MagicMock()
        client.topic_path.return_value = 'projects/qa/topics/t'
        future = MagicMock(); future.result.return_value = 'id-1'
        client.publish.return_value = future
        ctx = dict(last={}, properties={}, context={}, input={'order': self.mapped()['order']}, vars={}, activities={}, resources={
            'p': SharedResource(id='p', type='pubsub', name='PubSub', config={'projectId': 'qa', 'authenticationType': 'adc'})})
        with patch('app.runtime.create_pubsub_publisher', return_value=client, create=True), \
             patch('app.runtime.create_pubsub_client', return_value=client):
            asyncio.run(WorkflowRuntime().messaging('pubsub', dict(resourceId='p', operation='publish', topic='t',
                                                                   message=self.mapped()), ctx))
        self.assertEqual(client.publish.call_args.args[1].replace(b' ', b''), self.EXPECTED.encode())

    def test_studio_receiver_and_listener_responses(self):
        from app.http_listener import _response_json
        from app.main import JSONResponse
        self.assertEqual(JSONResponse(self.mapped()).body.decode(), self.EXPECTED)
        self.assertEqual(json.loads(_response_json(self.mapped()), parse_float=Decimal)['order']['amount'], Decimal(self.AMOUNT))

    def test_interpolated_decimal_keeps_its_digits(self):
        ctx = {'input': {'amount': Decimal(self.AMOUNT), 'obj': {'a': Decimal('1.10')}}, 'last': {}, 'vars': {},
               'properties': {}, 'activities': {}, 'context': {}}
        runtime = WorkflowRuntime()
        self.assertEqual(runtime.mapping_value('a=${input.amount} o=${input.obj}', ctx), f'a={self.AMOUNT} o={{"a":1.10}}')


class TokenConfigTests(unittest.TestCase):
    def test_token_keys_keep_quotes_but_header_expressions_resolve(self):
        ctx = {'input': {'name': 'Mina'}, 'last': {}, 'vars': {}, 'properties': {}, 'activities': {}, 'context': {}}
        resolved = WorkflowRuntime().resolve({'accessToken': '"abc"', 'sasKey': "'k'", 'apiToken': '"t"',
                                              'headers': {'token': '"literal"', 'X-Name': '${input.name}'}}, ctx)
        self.assertEqual(resolved['accessToken'], '"abc"')
        self.assertEqual(resolved['sasKey'], "'k'")
        self.assertEqual(resolved['apiToken'], '"t"')
        self.assertEqual(resolved['headers'], {'token': 'literal', 'X-Name': 'Mina'})


class ClosedBridgeWorkerTests(unittest.TestCase):
    def test_request_to_a_closed_worker_raises_bridge_error(self):
        from app.java_bridge import JavaBridgeError, SapJcoWorker
        worker = SapJcoWorker.__new__(SapJcoWorker)
        worker.connector_name = 'SAP JCo'
        worker._lock, worker._closed = __import__('threading').Lock(), __import__('threading').Event()
        worker.process = MagicMock(); worker.process.poll.return_value = None
        worker.process.stdin.closed = False
        worker.process.stdin.write.side_effect = ValueError('I/O operation on closed file.')
        with self.assertRaises(JavaBridgeError):
            worker.request('call', {'a': 1}, timeout=1)
        worker.process.stdin.write.side_effect = BrokenPipeError()
        with self.assertRaises(JavaBridgeError):
            worker.request('call', {'a': 1}, timeout=1)
        worker._closed.set()
        with self.assertRaisesRegex(JavaBridgeError, 'not running'):
            worker.request('call', {'a': 1}, timeout=1)

    def test_pool_skips_an_evicted_worker(self):
        from app.sap import _worker_alive
        import threading
        live = SimpleNamespace(_closed=threading.Event(), process=None)
        dead = SimpleNamespace(_closed=threading.Event(), process=None); dead._closed.set()
        self.assertTrue(_worker_alive(live))
        self.assertFalse(_worker_alive(dead))


class DeliveryLeaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_lost_lease_cancels_the_send(self):
        actions, cancelled = [], asyncio.Event()

        def transition(action, *_args):
            actions.append(action)
            if action == 'renew':
                raise MessageStateException('Delivery lease lost.')
            return True

        async def send(_activity, _ctx):
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                cancelled.set(); raise

        policy = {'retentionSeconds': 86400, 'batched': False, 'count': 1, 'ordinal': 0, 'stateBackend': ''}
        protected = activity('send', 'kafka', deliveryRecovery=policy)
        ctx = {'_deliveryIdentity': ('k', 'f'), 'vars': {}}
        with patch.object(delivery_recovery, '_LEASE', 0.03), patch.object(delivery_recovery, '_transition', transition):
            with self.assertRaises(delivery_recovery.DeliveryLeaseLost):
                await asyncio.wait_for(delivery_recovery.deliver(protected, ctx, send), 2)
        self.assertTrue(cancelled.is_set())
        self.assertNotIn('complete', actions)


class AggregateTests(unittest.TestCase):
    def test_late_message_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            config = {'stateFile': str(Path(directory) / 'state.sqlite'), 'namespace': 'orders',
                      'correlationKey': 'g', 'expectedCount': 1, 'messageId': 'a'}
            self.assertTrue(operate('aggregate_messages', config, {'part': 1})['ready'])
            with self.assertLogs('app.message_state', 'WARNING'):
                late = operate('aggregate_messages', {**config, 'messageId': 'b'}, {'part': 2})
            self.assertTrue(late['late'])
            self.assertFalse(late['appended'])
            self.assertFalse(operate('aggregate_messages', config, {'part': 1})['late'])  # duplicate, not late


if __name__ == '__main__':
    unittest.main()
