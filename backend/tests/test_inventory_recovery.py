"""Kafka in to Pub/Sub out and Pub/Sub in to Kafka out through a broker outage and a restart: every message arrives.

The same application runs as a Control Plane worker and as the exported engine.
"""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from confluent_kafka import Consumer, Producer

from app.models import Project, SharedResource
from tests import inventory_cases as cases, pubsub_fixture
from tests.reconnect_fixtures import KafkaCluster
from tests.test_execution_parity_matrix import TIMER, act, chain, task
from tests.test_inventory_worker import Deployed

TOTAL = 1500


def project(cluster, cloud):
    quick = dict(sessionTimeoutMs=6000, heartbeatIntervalMs=1000)  # the test broker keeps a lost member until its session ends
    flows = [
        task('k2p', [act('in', 'kafka', operation='receive', resourceId='k', topic='orders', groupId='g', consumerCount=3, acknowledgeMode='Auto', valueDeserializer='JSON',
                         maxMessages=1, timeout=1, autoOffsetReset='earliest', enableAutoCommit=False, **quick),
                     act('out', 'pubsub', operation='publish', resourceId='p', topic='t', waitForDelivery=True, publishTimeout=10, inputMappings={'data': '${last}'}), act('end', 'end')], chain('in', 'out', 'end')),
        task('p2k', [act('in', 'pubsub', operation='subscribe', resourceId='p', subscription='sub', acknowledgeMode='Auto', maxConcurrentMessages=4, maxMessages=1, receiveTimeout=2),
                     act('out', 'kafka', operation='send', resourceId='k', topic='out', waitForDelivery=True, publishTimeout=4, inputMappings={'message': '${last.Data}'}), act('end', 'end')], chain('in', 'out', 'end')),
        task('tick', [act('start', 'timer', **{**TIMER, 'repeatEnabled': True, 'interval': 1, 'unit': 'seconds'}),
                      act('w', 'file', operation='write', createDirectories=True, append=True, inputMappings={'filePath': '"out/tick.txt"', 'textContent': '"x"'}), act('end', 'end')], chain('start', 'w', 'end'))]
    return Project(id='soak', name='Soak', tasks=flows, active_environment='local', properties={'local': []}, resources=[
        SharedResource(id='k', name='K', type='kafka', config={'bootstrapServers': cluster.servers}), SharedResource(id='p', name='P', type='pubsub', config=pubsub_fixture.conn(cloud))])


class BrokerRecovery(unittest.TestCase):
    def test_control_plane_worker(self):
        self.recovers('worker')

    def test_exported_application(self):
        self.recovers('export')

    def recovers(self, kind):
        cluster, cloud = KafkaCluster(brokers=2, partitions=4), pubsub_fixture.Server(10)
        self.addCleanup(cluster.close)
        self.addCleanup(lambda: cloud.srv.stop(0))
        producer = Producer({'bootstrap.servers': cluster.servers})
        for number in range(TOTAL):
            producer.produce('orders', json.dumps({'n': number}).encode(), key=str(number))
        producer.flush(20)
        cloud.q.extend(f'm{number}'.encode() for number in range(TOTAL))
        received, reading = [], threading.Event()

        def read():
            consumer = Consumer({'bootstrap.servers': cluster.servers, 'group.id': 'check', 'auto.offset.reset': 'earliest'})
            consumer.subscribe(['out'])
            while not reading.is_set():
                message = consumer.poll(.2)
                if message is not None and not message.error():
                    received.append(message.value().decode())
            consumer.close()
        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        self.addCleanup(lambda: (reading.set(), reader.join(10)))
        published = lambda: [json.loads(body)['messages'][0]['data']['n'] for body, *_ in list(cloud.published)]
        more = lambda count: len(cloud.published) > count[0] and len(received) > count[1]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as first, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as second:
            application = Deployed(kind, project(cluster, cloud), Path(first))
            self.addCleanup(application.kill)
            self.assertTrue(application.until(lambda: more((100, 100)), 60), ''.join(application.lines[-20:]))
            cluster.down()
            time.sleep(3)
            cluster.up()
            before = len(cloud.published), len(received)
            self.assertTrue(application.until(lambda: more((before[0] + 20, before[1] + 20)) or len(set(published())) == len(set(received)) == TOTAL, 60), 'no message after the outage')
            self.assertEqual(application.stop(), 0, ''.join(application.lines[-20:]))
            self.assertGreaterEqual(len((Path(first) / 'out/tick.txt').read_text()), 3, 'the timer stood still during the outage')
            application = Deployed(kind, project(cluster, cloud), Path(second))
            self.addCleanup(application.kill)
            application.until(lambda: len(set(published())) == TOTAL and len(set(received)) == TOTAL, 90)
            sent, got = published(), list(received)
            self.assertEqual((len(set(sent)), len(set(got))), (TOTAL, TOTAL))
            # At least once: an interruption may repeat what was in flight, not whole batches.
            self.assertLess(len(sent) + len(got) - 2 * TOTAL, 100)
            self.assertEqual(application.stop(), 0)


if __name__ == '__main__':
    unittest.main()
