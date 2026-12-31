"""Kafka and Pub/Sub with the real clients: records without a value, lost positions, bad records, leases and options."""
import asyncio
import logging
import time
import unittest
import unittest.mock

from app.models import Project
from app.runtime import WorkflowRuntime
from tests import reconnect_fixtures as fixtures
from tests.test_r25_reconnect import Listener

try:
    from confluent_kafka import Consumer, Producer, TopicPartition
except ImportError:
    Producer = None
try:
    from tests import pubsub_fixture
except ImportError:
    pubsub_fixture = None

GET = {'topic': 'orders', 'groupId': 'g', 'acknowledgeMode': 'Auto', 'enableAutoCommit': True, 'autoOffsetReset': 'earliest', 'maxMessages': 1,
       'timeout': 3, 'sessionTimeoutMs': 6000}


async def job(runtime, kind, connection, operation, config):
    """Start -> activity -> End, run like Studio Run; returns the status and the output or the first error."""
    project = Project.model_validate({'id': 'p', 'name': 'p', 'resources': [{'id': 'link', 'name': 'L', 'type': kind, 'config': connection}],
        'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': [
            {'id': 'start', 'name': 'Start', 'type': 'start', 'config': {}},
            {'id': 'a', 'name': 'A', 'type': kind, 'config': {'operation': operation, 'resourceId': 'link', **config}},
            {'id': 'end', 'name': 'End', 'type': 'end', 'config': {}}],
            'transitions': [{'id': 't', 'source': 'start', 'target': 'a'}, {'id': 'u', 'source': 'a', 'target': 'end'}]}]})
    result = await runtime.run(project.tasks[0], {}, {item.id: item for item in project.resources}, {}, None, project, environment='local')
    output = (result.activity_outputs or {}).get('a')
    if isinstance(output, dict) and 'output' in output:
        output = output['output']
    return result.status, output if result.status == 'completed' else next(line['message'] for line in result.logs if line.get('level') == 'ERROR')


def wait(check, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not check():
        time.sleep(.05)
    return check()


class RuntimeCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.runtime = WorkflowRuntime()

    async def asyncTearDown(self):
        await asyncio.to_thread(self.runtime.close_publishers)


@unittest.skipIf(Producer is None, 'confluent-kafka is not installed')
class KafkaTests(RuntimeCase):
    def cluster(self, *values):
        cluster = fixtures.KafkaCluster(brokers=1, partitions=1)
        self.addCleanup(cluster.close if hasattr(cluster, 'close') else lambda: None)
        producer = Producer({'bootstrap.servers': cluster.servers})
        for value in values:
            producer.produce('orders', value, key=b'k')
        producer.flush(10)
        return cluster, {'bootstrapServers': cluster.servers}, producer

    @staticmethod
    def committed(cluster, group='g'):
        consumer = Consumer({'bootstrap.servers': cluster.servers, 'group.id': group})
        try:
            return consumer.committed([TopicPartition('orders', 0)], timeout=10)[0].offset
        finally:
            consumer.close()

    async def test_a_record_without_a_value_is_received(self):
        cluster, connection, _ = self.cluster(None, b'order-1')
        status, output = await job(self.runtime, 'kafka', connection, 'get', {**GET, 'maxMessages': 10})
        self.assertEqual((status, [item['data'] for item in output['messages']]), ('completed', [None, 'order-1']))
        self.assertEqual(await asyncio.to_thread(self.committed, cluster), 2)

    async def test_get_in_auto_mode_commits_with_auto_commit_off(self):
        cluster, connection, _ = self.cluster(b'order-1')
        await job(self.runtime, 'kafka', connection, 'get', {**GET, 'enableAutoCommit': False})
        self.assertEqual(await asyncio.to_thread(self.committed, cluster), 1)

    async def test_get_of_a_chosen_position_leaves_the_committed_offset(self):
        cluster, connection, _ = self.cluster(b'order-1')
        status, output = await job(self.runtime, 'kafka', connection, 'get', {**GET, 'enableAutoCommit': False, 'partition': 0, 'offset': 0})
        self.assertEqual((status, output['count']), ('completed', 1))
        self.assertLess(await asyncio.to_thread(self.committed, cluster), 0)

    def starter(self, connection, **config):
        return Listener('kafka', connection, {'operation': 'receive', **GET, 'enableAutoCommit': False, 'timeout': 1, **config})

    async def test_custom_partitions_continue_after_a_stop(self):
        _, connection, producer = self.cluster(b'one')
        def run():
            with self.starter(connection, assignCustomPartition=True, partitionIds='0') as first:
                wait(lambda: first.jobs)
            producer.produce('orders', b'while stopped'); producer.flush(10)
            with self.starter(connection, assignCustomPartition=True, partitionIds='0') as second:
                wait(lambda: second.jobs)
            return [item[0] for item in first.jobs + second.jobs]
        self.assertEqual(await asyncio.to_thread(run), ['one', 'while stopped'])

    async def test_records_before_an_unreadable_one_get_their_job(self):
        cluster, connection, _ = self.cluster(b'{"id":1}', b'not json')
        def run():
            with self.starter(connection, maxMessages=10, valueDeserializer='JSON') as starter:
                wait(lambda: starter.jobs)
                time.sleep(.5)
            return starter.jobs
        self.assertEqual(await asyncio.to_thread(run), [({'id': 1}, 'completed')])
        self.assertEqual(await asyncio.to_thread(self.committed, cluster), 1)

    async def test_a_transaction_respects_the_publish_timeout_and_blocks_nobody(self):
        _, connection, _ = self.cluster(b'x')
        dead = {'bootstrapServers': '127.0.0.1:9'}
        started = time.monotonic()
        sends = [asyncio.create_task(job(self.runtime, 'kafka', dead, 'send', {'topic': 'orders', 'message': 'x', 'transactionalId': f't{index}', 'publishTimeout': 2}))
                 for index in range(4)]
        await asyncio.sleep(.3)
        status, _ = await job(self.runtime, 'kafka', connection, 'send', {'topic': 'orders', 'message': 'healthy'})
        self.assertEqual(status, 'completed')
        self.assertLess(time.monotonic() - started, 1.9)
        self.assertEqual({status for status, _ in await asyncio.gather(*sends)}, {'failed'})
        self.assertLess(time.monotonic() - started, 8)

    async def test_a_rejected_buffered_send_is_logged_without_another_send(self):
        cluster, connection, _ = self.cluster(b'x')
        cluster.fail_requests(0, 29)
        with self.assertLogs('app.runtime', logging.ERROR):
            await job(self.runtime, 'kafka', connection, 'send', {'topic': 'orders', 'message': 'lost'})
            for _ in range(200):
                if self.runtime.kafka_delivery_failures: break
                await asyncio.sleep(.05)
        self.assertEqual(self.runtime.kafka_delivery_failures, 1)

    async def test_options_that_are_not_json_are_refused(self):
        _, connection, _ = self.cluster(b'x')
        for more, config in (({'clientProperties': '{"security.protocol": "SSL",}'}, {}), ({}, {'additionalProperties': '{"a": 1,}'}), ({}, {'headers': '{"a": 1,}'})):
            with self.subTest(more or config):
                status, problem = await job(self.runtime, 'kafka', {**connection, **more}, 'send', {'topic': 'orders', 'message': 'x', **config})
                self.assertEqual(status, 'failed')
                self.assertIn('must be a JSON object', problem)

    async def test_header_values_keep_their_meaning(self):
        _, connection, _ = self.cluster()
        await job(self.runtime, 'kafka', connection, 'send', {'topic': 'orders', 'message': 'x', 'waitForDelivery': True, 'headers': {'n': None, 'b': True, 'o': {'a': 1}, 'i': 7}})
        _, output = await job(self.runtime, 'kafka', connection, 'get', GET)
        headers = output['messages'][0]['headers']
        self.assertEqual({key: headers.get(key) for key in 'nboi'}, {'n': None, 'b': 'true', 'o': '{"a": 1}', 'i': '7'})
        self.assertNotIn('n', headers)


@unittest.skipIf(pubsub_fixture is None, 'google-cloud-pubsub is not installed')
class PubSubTests(RuntimeCase):
    def server(self, deadline, *messages):
        server = pubsub_fixture.Server(deadline)
        self.addCleanup(server.srv.stop, 0)
        server.q.extend(messages)
        return server

    def starter(self, server, **config):
        return Listener('pubsub', pubsub_fixture.conn(server), {'operation': 'subscribe', 'subscription': 'sub', 'acknowledgeMode': 'Auto', 'receiveTimeout': 2, 'maxMessages': 1, **config})

    async def test_the_first_extension_comes_before_the_subscription_deadline(self):
        server, real = self.server(4.5, b'order-1'), WorkflowRuntime.run
        async def slow(runtime, *arguments, **named):
            await asyncio.sleep(5.5)
            return await real(runtime, *arguments, **named)
        def run():
            with self.starter(server) as starter:
                wait(lambda: server.acked)
            return starter.jobs
        with unittest.mock.patch.object(WorkflowRuntime, 'run', slow):
            self.assertEqual(await asyncio.to_thread(run), [('order-1', 'completed')])
        self.assertEqual(server.acked, [b'order-1'])
        self.assertNotIn('lease expired', [entry[1] for entry in server.log])

    async def test_an_unreadable_message_does_not_hold_up_its_batch(self):
        server = self.server(10, b'{"id":1}', b'not json', b'{"id":3}')
        def run():
            with self.starter(server, maxMessages=10, valueDeserializer='JSON'):
                return wait(lambda: len(server.acked) == 2)
        self.assertTrue(await asyncio.to_thread(run))
        self.assertCountEqual(server.acked, [b'{"id":1}', b'{"id":3}'])
        self.assertIn(('modify', 0, b'not json'), [entry[1:] for entry in server.log])

    async def test_published_bytes_and_attributes(self):
        server = self.server(10)
        async def publish(**config):
            server.published.clear()
            status, output = await job(self.runtime, 'pubsub', pubsub_fixture.conn(server), 'publish', {'topic': 't', 'waitForDelivery': True, 'publishTimeout': 5, **config})
            return server.published[0][:2] if status == 'completed' else output
        self.assertEqual(await publish(data='x', attributes={'n': None, 'b': True, 'o': {'a': 1}}), (b'x', {'b': 'true', 'o': '{"a": 1}'}))
        self.assertEqual((await publish(data='AAEC\n', valueSerializer='Byte Array'))[0], b'\x00\x01\x02')
        self.assertEqual((await publish(data=[0, 255], valueSerializer='Byte Array'))[0], b'\x00\xff')
        self.assertIn('Byte Array', await publish(data={'a': 1}, valueSerializer='Byte Array'))
        self.assertIn('must be a JSON object', await publish(data='x', attributes='{"a": 1,}'))
        self.assertIn('named self', await publish(data='x', attributes={'self': '1'}))


if __name__ == '__main__':
    unittest.main()
