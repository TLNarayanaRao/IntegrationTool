"""EMS and JMS send and receive against a real bridge JVM: every message type, acknowledge mode, topic and interruption."""
import asyncio
import time
import unittest
from unittest.mock import patch

from app import java_bridge
from app.models import Activity, Transition
from tests.test_r34_jms import JmsBroker

SPECIAL = 'caf\u00e9 \u20b9 \U0001f600 <a>&"q"</a>\n\tend'
MODES = ('Auto', 'After job succeeds', 'Transactional', 'Client', 'Explicit Client', 'Explicit Client Dups OK', 'Dups OK')
ON_RECEIPT = ('Auto', 'Dups OK')


class EmsInventory(JmsBroker):
    def exchange(self, send, receive=None):
        """Send one message and receive it again in the same runtime."""
        async def work(_runtime, act):
            sent = await act({'operation': 'send_message', 'destination': 'q', **send})
            return sent, await act({'operation': 'get_queue_message', 'queue': 'q', 'receiveTimeout': 8000, **(receive or {})})
        return self.in_job(work)

    def starter(self, mode, fail=False, confirm=False, workers=1, **config):
        listener = self.listen({'acknowledgeMode': mode, **config}, workers=workers)
        task = listener.item.tasks[0]
        middle = [Activity(id='confirm', name='Confirm', type='confirm', config={'inputMappings': {'ackId': '${activities.receive.output.ackId}'}, 'failIfMissing': True})] if confirm else []
        middle += [Activity(id='stop', name='Stop', type='throw', config={'message': 'refused'})] if fail else []
        task.activities[1:1] = middle
        order = [item.id for item in task.activities]
        task.transitions = [Transition(id=f't{index}', source=a, target=b) for index, (a, b) in enumerate(zip(order, order[1:]))]
        return listener

    # --- messages --------------------------------------------------------
    def test_every_message_type_keeps_its_content(self):
        cases = {
            'text': ({'messageType': 'Text', 'message': SPECIAL}, {}, SPECIAL),
            'empty text': ({'messageType': 'Text', 'message': ''}, {}, ''),
            'json object': ({'messageType': 'Text', 'message': {'name': SPECIAL, 'n': 12345678901234567890, 'list': [1, None, True]}}, {},
                            {'name': SPECIAL, 'n': 12345678901234567890, 'list': [1, None, True]}),
            'xml': ({'messageType': 'XML Text', 'message': '<o n="1">\u20b9</o>'}, {}, '<o n="1">\u20b9</o>'),
            'bytes': ({'messageType': 'Bytes', 'message': bytes(range(256))}, {'messageType': 'Bytes'}, bytes(range(256))),
            'map': ({'messageType': 'Map', 'message': {'s': SPECIAL, 'i': 7, 'big': 2 ** 40, 'd': 1.5, 'b': True}}, {}, {'s': SPECIAL, 'i': 7, 'big': 2 ** 40, 'd': 1.5, 'b': True}),
            'stream': ({'messageType': 'Stream', 'message': [SPECIAL, 7, False]}, {}, [SPECIAL, 7, False]),
            'large text': ({'messageType': 'Text', 'message': '\u20b9' * 700_000}, {}, '\u20b9' * 700_000),
        }
        for name, (send, receive, body) in cases.items():
            with self.subTest(name):
                sent, message = self.exchange(send, receive)
                self.assertTrue(sent['messageId'])
                self.assertTrue(message['received'])
                self.assertEqual(message['body'], body)
        with self.subTest('simple'):
            _, message = self.exchange({'messageType': 'Simple', 'message': 'not sent'})
            self.assertTrue(message['received'])
            self.assertFalse(message['body'])

    def test_headers_and_properties_arrive_with_their_types(self):
        _, message = self.exchange({'message': 'x', 'correlationId': SPECIAL.split('\n')[0], 'type': 'order', 'priority': 7, 'deliveryMode': 'Non-Persistent',
                                    'expiration': 60000, 'replyTo': 'answers', 'dynamicProperties': '{"qty": 5, "rate": 1.5, "ok": true, "city": "M\u00fcnchen \U0001f600"}',
                                    'headers': {'region': 'EU', 'JMSXGroupID': 'g1'}})
        headers = message['headers']
        self.assertEqual((headers['JMSCorrelationID'], headers['JMSType'], int(headers['JMSPriority'])), (SPECIAL.split('\n')[0], 'order', 7))
        self.assertGreater(int(headers['JMSExpiration']), 0)
        self.assertEqual(message['replyTo'], 'answers')
        self.assertEqual({key: message['properties'].get(key) for key in ('qty', 'rate', 'ok', 'city', 'region', 'JMSXGroupID')},
                         {'qty': 5, 'rate': 1.5, 'ok': True, 'city': 'M\u00fcnchen \U0001f600', 'region': 'EU', 'JMSXGroupID': 'g1'})

    def test_a_batch_receive_returns_every_message_in_order(self):
        for number in range(5):
            self.send(f'm{number}')
        async def work(_runtime, act):
            return await act({'operation': 'get_queue_message', 'queue': 'q', 'maxMessages': 5, 'receiveTimeout': 5000})
        batch = self.in_job(work)
        self.assertEqual((batch['count'], [item['data'] for item in batch['messages']]), (5, [f'm{number}' for number in range(5)]))

    # --- acknowledge modes of a starter ----------------------------------
    def test_every_acknowledge_mode_when_the_job_succeeds(self):
        for mode in MODES:
            with self.subTest(mode):
                before = len(self.broker.acked)
                self.send(mode)
                client = 'Client' in mode
                with self.starter(mode, confirm=client) as listener:
                    self.assertTrue(self.wait(lambda: len(self.broker.acked) == before + 1), listener.logs[-3:])
                    self.assertTrue(self.wait(lambda: listener.jobs))
                self.assertEqual(listener.jobs, [(mode, 'completed')])
                self.assertEqual(self.broker.depth('q:q'), 0)

    def test_every_acknowledge_mode_when_the_job_fails(self):
        for mode in MODES:
            with self.subTest(mode):
                self.send(mode)
                with self.starter(mode, fail=True) as listener:
                    if mode in ON_RECEIPT:
                        self.assertTrue(self.wait(lambda: listener.jobs))
                        time.sleep(.5)
                    else:
                        self.assertTrue(self.wait(lambda: len(listener.jobs) >= 2), 'the message did not come again')
                self.assertEqual({status for _, status in listener.jobs}, {'failed'})
                if mode in ON_RECEIPT:
                    self.assertEqual((len(listener.jobs), self.broker.depth('q:q')), (1, 0))
                else:
                    self.assertTrue(self.wait(lambda: self.broker.depth('q:q') == 1, 5), 'the message was lost')
                    self.broker.queues.clear()

    # --- topics ----------------------------------------------------------
    def test_every_topic_subscriber_gets_every_message(self):
        async def work(runtime, act):
            subscribe = {'operation': 'topic_subscriber', 'topic': 'T', 'maxMessages': 3, 'receiveTimeout': 8000}
            async def collect(mode, number):
                bodies = []
                while len(bodies) < 3:
                    batch = await act({**subscribe, 'acknowledgeMode': mode, 'messageSelector': f'{number} = {number}'})
                    self.assertTrue(batch['received'], bodies)
                    bodies += [item['data'] for item in batch['messages']] or [batch['body']]
                    if mode == 'Client':
                        await runtime.confirm_messages(batch.get('ackIds') or batch['ackId'])
                return bodies
            waiting = [asyncio.create_task(collect(mode, number)) for number, mode in enumerate(('Auto', 'Client'))]
            for _ in range(200):
                if len(self.broker.subs.get('t:T', ())) >= 2: break
                await asyncio.sleep(.05)
            for number in range(3):
                await act({'operation': 'publish', 'topic': 'T', 'message': f'n{number}'})
            return await asyncio.gather(*waiting)
        for bodies in self.in_job(work):
            self.assertEqual(bodies, ['n0', 'n1', 'n2'])

    def test_a_topic_starter_collects_a_batch_like_a_queue_starter(self):
        for mode in ('Auto', 'After job succeeds'):
            with self.subTest(mode), self.starter(mode, operation='topic_subscriber', queue='', topic='T', messagingStyle='Topic', maxMessages=3) as listener:
                self.broker.subs.clear()
                self.assertTrue(self.wait(lambda: self.broker.subs.get('t:T')))
                sizes, run = [], listener.runtime.run
                async def count(task, output, *args, **kwargs):
                    sizes.append(output['count'])
                    return await run(task, output, *args, **kwargs)
                with patch.object(listener.runtime, 'run', count):
                    for number in range(3):
                        self.send(f'n{number}', 'T', topic=True)
                    self.assertTrue(self.wait(lambda: sum(sizes) == 3), sizes)
                if mode == 'Auto':
                    self.assertEqual(sizes, [3])

    def test_a_durable_subscriber_gets_what_was_published_while_it_was_away(self):
        options = {'operation': 'topic_subscriber', 'queue': '', 'topic': 'T', 'durable': True, 'subscriptionName': 'orders', 'messagingStyle': 'Topic'}
        def run(expected):
            with self.listen(options, clientId='app') as listener:
                self.assertTrue(self.wait(lambda: 'q:dur.orders' in self.broker.subs.get('t:T', ())))
                self.assertTrue(self.wait(lambda: len(listener.jobs) >= expected), listener.logs[-3:])
            return [body for body, _ in listener.jobs]
        self.assertEqual(run(0), [])
        self.send('away', 'T', topic=True)
        self.assertEqual(run(1), ['away'])

    # --- interruptions and load ------------------------------------------
    def test_no_message_is_lost_when_the_broker_drops_every_connection(self):
        total = 120
        with patch.dict('os.environ', {'MINA_JMS_PROBE_SECONDS': '1'}), self.starter('After job succeeds', workers=3, maxSessions=3) as listener:
            listener.pause = .02
            for number in range(total):
                if number in (40, 80):
                    self.broker.drop()
                    time.sleep(.3)
                try:
                    self.send(f'm{number}')
                except java_bridge.JavaBridgeError:  # a send that met the interruption is reported, never repeated on its own
                    self.send(f'm{number}')
            self.assertTrue(self.wait(lambda: len(set(listener.completed())) == total, 60), (len(set(listener.completed())), listener.logs[-3:]))
            self.assertTrue(self.wait(lambda: self.broker.depth('q:q') == 0, 10))
        self.assertEqual(set(listener.completed()), {f'm{number}' for number in range(total)})

    def test_throughput_of_send_and_receive(self):
        total = 400
        async def work(_runtime, act):
            await act({'operation': 'send_message', 'destination': 'warm', 'message': 'x'})
            started = time.perf_counter()
            gate = asyncio.Semaphore(16)
            async def send(number):
                async with gate:
                    await act({'operation': 'send_message', 'destination': 'q', 'message': f'm{number}'})
            await asyncio.gather(*map(send, range(total)))
            return time.perf_counter() - started
        sending = self.in_job(work)
        self.assertEqual(self.broker.depth('q:q'), total)
        started = time.perf_counter()
        with self.starter('Auto', workers=4, maxSessions=4) as listener:
            self.assertTrue(self.wait(lambda: len(listener.jobs) == total, 60), len(listener.jobs))
            receiving = time.perf_counter() - started
        self.assertEqual(len(set(listener.completed())), total)
        # Generous limits: they find a send or a receive that became many times slower, not a busy computer.
        self.assertLess(sending, 20)
        self.assertLess(receiving, 40)


if __name__ == '__main__':
    unittest.main()
