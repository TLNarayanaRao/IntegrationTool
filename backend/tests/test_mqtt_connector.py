import socket
import socketserver
import struct
import threading
import time
import unittest

from app import mqtt_connector as mqtt
from app.mqtt_connector import MqttFault, decode_remaining_length, encode_remaining_length, topic_matches


def _read_exact(sock, count):
    data = b''
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise ConnectionError('closed')
        data += chunk
    return data


def _read_packet(sock):
    first = _read_exact(sock, 1)[0]
    length, multiplier = 0, 1
    while True:
        byte = _read_exact(sock, 1)[0]
        length += (byte & 0x7F) * multiplier
        multiplier *= 128
        if not byte & 0x80:
            break
    return first >> 4, first & 0x0F, _read_exact(sock, length)


def _string(body, offset):
    (length,) = struct.unpack_from('!H', body, offset)
    return body[offset + 2:offset + 2 + length].decode('utf-8'), offset + 2 + length


def _packet(packet_type, flags, body):
    return bytes([(packet_type << 4) | flags]) + encode_remaining_length(len(body)) + body


class FakeBroker:
    """Tiny threaded MQTT 3.1.1 broker for tests."""

    def __init__(self, credentials=None, reject_prefix='reject/', silent=False):
        self.credentials = credentials
        self.reject_prefix = reject_prefix
        self.silent = silent
        self.retained = {}
        self.subscriptions = []  # (handler, filter, qos)
        self.lock = threading.Lock()
        self.pings = 0
        broker = self

        class Handler(socketserver.BaseRequestHandler):
            def setup(self):
                self.send_lock = threading.Lock()
                self.next_id = 0

            def send(self, data):
                with self.send_lock:
                    self.request.sendall(data)

            def deliver(self, topic, payload, qos, retain):
                body = struct.pack('!H', len(topic.encode())) + topic.encode()
                if qos:
                    self.next_id = self.next_id % 65535 + 1
                    body += struct.pack('!H', self.next_id)
                self.send(_packet(3, (qos << 1) | (1 if retain else 0), body + payload))

            def handle(self):
                try:
                    self.loop()
                except (ConnectionError, OSError):
                    pass
                finally:
                    with broker.lock:
                        broker.subscriptions = [s for s in broker.subscriptions if s[0] is not self]

            def loop(self):
                while True:
                    packet_type, flags, body = _read_packet(self.request)
                    if packet_type == 1:
                        if broker.silent:
                            time.sleep(2)
                            return
                        _, offset = _string(body, 0)
                        connect_flags = body[offset + 1]
                        offset += 4
                        _, offset = _string(body, offset)
                        user = password = None
                        if connect_flags & 0x80:
                            user, offset = _string(body, offset)
                        if connect_flags & 0x40:
                            password, offset = _string(body, offset)
                        if broker.credentials and (user, password) != broker.credentials:
                            self.send(_packet(2, 0, b'\x00\x05'))
                            return
                        self.send(_packet(2, 0, b'\x00\x00'))
                    elif packet_type == 3:
                        qos, retain = (flags >> 1) & 3, flags & 1
                        topic, offset = _string(body, 0)
                        if qos:
                            packet_id = body[offset:offset + 2]
                            offset += 2
                        payload = body[offset:]
                        if qos == 1:
                            self.send(_packet(4, 0, packet_id))
                        with broker.lock:
                            if retain:
                                if payload:
                                    broker.retained[topic] = (payload, qos)
                                else:
                                    broker.retained.pop(topic, None)
                            targets = [(h, min(q, qos)) for h, f, q in broker.subscriptions if topic_matches(f, topic)]
                        for handler, granted in targets:
                            handler.deliver(topic, payload, granted, False)
                    elif packet_type == 8:
                        packet_id = body[:2]
                        offset, filters = 2, []
                        while offset < len(body):
                            topic_filter, offset = _string(body, offset)
                            filters.append((topic_filter, body[offset]))
                            offset += 1
                        codes = bytes(0x80 if f.startswith(broker.reject_prefix) else q for f, q in filters)
                        self.send(_packet(9, 0, packet_id + codes))
                        for topic_filter, q in filters:
                            if topic_filter.startswith(broker.reject_prefix):
                                continue
                            with broker.lock:
                                broker.subscriptions.append((self, topic_filter, q))
                                retained = [(t, p, rq) for t, (p, rq) in broker.retained.items()
                                            if topic_matches(topic_filter, t)]
                            for topic, payload, rq in sorted(retained):
                                self.deliver(topic, payload, min(q, rq), True)
                    elif packet_type == 12:
                        broker.pings += 1
                        self.send(_packet(13, 0, b''))
                    elif packet_type == 14:
                        return

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = True

        self.server = Server(('127.0.0.1', 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class MqttConnectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.broker = FakeBroker()
        cls.secure = FakeBroker(credentials=('mina', 's3cret-pass'))

    @classmethod
    def tearDownClass(cls):
        cls.broker.stop()
        cls.secure.stop()

    def cfg(self, **extra):
        return {'host': '127.0.0.1', 'port': str(self.broker.port), 'timeoutSeconds': '3', **extra}

    def test_operations_exported(self):
        self.assertEqual(mqtt.OPERATIONS, frozenset({'mqtt_publish', 'mqtt_receive'}))

    def test_publish_qos0_and_qos1_then_receive_retained(self):
        out0 = mqtt.execute('mqtt_publish', self.cfg(topic='plant/a', retain='true'), 'hello')
        self.assertEqual(out0, {'topic': 'plant/a', 'qos': 0, 'retain': True, 'packetId': None, 'bytes': 5})
        out1 = mqtt.execute('mqtt_publish', self.cfg(topic='plant/b', qos='1', retain=True, message=b'\x01\x02'), None)
        self.assertEqual(out1['qos'], 1)
        self.assertTrue(1 <= out1['packetId'] <= 65535)
        self.assertEqual(out1['bytes'], 2)
        got = mqtt.execute('mqtt_receive', self.cfg(topicFilter='plant/+', maxMessages=2, waitSeconds=2, qos=1), None)
        self.assertEqual(got['count'], 2)
        by_topic = {m['topic']: m for m in got['messages']}
        self.assertEqual(by_topic['plant/a']['payload'], 'hello')
        self.assertEqual(by_topic['plant/a']['qos'], 0)
        self.assertTrue(by_topic['plant/a']['retain'])
        self.assertEqual(by_topic['plant/b']['qos'], 1)
        self.assertFalse(by_topic['plant/b']['duplicate'])

    def test_live_delivery_to_other_client_with_multilevel_wildcard(self):
        result = {}
        thread = threading.Thread(target=lambda: result.update(mqtt.execute(
            'mqtt_receive', self.cfg(topicFilter='live/#', qos=1, waitSeconds=3), None)))
        thread.start()
        time.sleep(0.3)
        mqtt.execute('mqtt_publish', self.cfg(topic='live/x/y', qos=1), {'n': 1})
        thread.join(5)
        self.assertEqual(result['count'], 1)
        self.assertEqual(result['messages'][0]['topic'], 'live/x/y')
        self.assertEqual(result['messages'][0]['payload'], '{"n":1}')
        self.assertEqual(result['messages'][0]['qos'], 1)
        self.assertFalse(result['messages'][0]['retain'])

    def test_json_parsing_and_base64(self):
        mqtt.execute('mqtt_publish', self.cfg(topic='json/obj', retain=True), {'a': [1, 2], 'b': 'x'})
        mqtt.execute('mqtt_publish', self.cfg(topic='json/text', retain=True, message='not json'), None)
        got = mqtt.execute('mqtt_receive', self.cfg(topicFilter='json/#', maxMessages=2, waitSeconds=2,
                                                    parseJson='true'), None)
        payloads = {m['topic']: m['payload'] for m in got['messages']}
        self.assertEqual(payloads, {'json/obj': {'a': [1, 2], 'b': 'x'}, 'json/text': 'not json'})
        got = mqtt.execute('mqtt_receive', self.cfg(topicFilter='json/text', encoding='base64', waitSeconds=1), None)
        self.assertEqual(got['messages'][0]['payload'], 'bm90IGpzb24=')

    def test_max_messages_stops_early(self):
        for index in range(3):
            mqtt.execute('mqtt_publish', self.cfg(topic=f'many/{index}', retain=True), str(index))
        started = time.monotonic()
        got = mqtt.execute('mqtt_receive', self.cfg(topicFilter='many/+', maxMessages='2', waitSeconds=5), None)
        self.assertEqual(got['count'], 2)
        self.assertLess(time.monotonic() - started, 2)

    def test_wait_seconds_returns_zero_messages(self):
        started = time.monotonic()
        got = mqtt.execute('mqtt_receive', self.cfg(topicFilter='nothing/here', maxMessages=5, waitSeconds='0.3'), None)
        self.assertEqual(got, {'count': 0, 'messages': []})
        self.assertLess(time.monotonic() - started, 2)

    def test_keepalive_pings_during_long_wait(self):
        before = self.broker.pings
        mqtt.execute('mqtt_receive', self.cfg(topicFilter='idle/t', waitSeconds=1.2, keepAliveSeconds=1), None)
        self.assertGreaterEqual(self.broker.pings - before, 1)

    def test_bad_credentials_connack_5(self):
        cfg = {'host': '127.0.0.1', 'port': self.secure.port, 'username': 'mina', 'password': 'wrong-pass',
               'timeoutSeconds': 3}
        with self.assertRaises(MqttFault) as ctx:
            mqtt.execute('mqtt_publish', {**cfg, 'topic': 't'}, 'x')
        self.assertEqual(ctx.exception.fault_type, 'MQTT_CONNECTION')
        self.assertIn('not authorized', str(ctx.exception))
        self.assertNotIn('wrong-pass', str(ctx.exception) + repr(ctx.exception.details))
        ok = mqtt.execute('mqtt_publish', {**cfg, 'password': 's3cret-pass', 'topic': 't'}, 'x')
        self.assertNotIn('s3cret-pass', repr(ok))

    def test_config_faults(self):
        cases = [
            ('mqtt_publish', self.cfg(topic='a/+/b'), 'MQTT_CONFIG'),
            ('mqtt_publish', self.cfg(topic='a/#'), 'MQTT_CONFIG'),
            ('mqtt_publish', self.cfg(topic='a', qos=2), 'MQTT_CONFIG'),
            ('mqtt_publish', {'topic': 'a'}, 'MQTT_CONFIG'),
            ('mqtt_receive', self.cfg(topicFilter='a/#/b'), 'MQTT_CONFIG'),
            ('mqtt_receive', self.cfg(topicFilter='a/b+'), 'MQTT_CONFIG'),
            ('mqtt_receive', self.cfg(topicFilter='a', maxMessages=0), 'MQTT_CONFIG'),
            ('mqtt_receive', self.cfg(topicFilter='a', encoding='nope'), 'MQTT_CONFIG'),
            ('mqtt_unknown', self.cfg(), 'MQTT_CONFIG'),
        ]
        for operation, cfg, fault_type in cases:
            with self.subTest(cfg=cfg), self.assertRaises(MqttFault) as ctx:
                mqtt.execute(operation, cfg, 'x')
            self.assertEqual(ctx.exception.fault_type, fault_type)

    def test_subscription_rejected(self):
        with self.assertRaises(MqttFault) as ctx:
            mqtt.execute('mqtt_receive', self.cfg(topicFilter='reject/me', waitSeconds=1), None)
        self.assertEqual(ctx.exception.fault_type, 'MQTT_SUBSCRIBE')

    def test_connack_timeout(self):
        silent = FakeBroker(silent=True)
        try:
            with self.assertRaises(MqttFault) as ctx:
                mqtt.execute('mqtt_publish', {'host': '127.0.0.1', 'port': silent.port, 'topic': 't',
                                              'timeoutSeconds': 0.3}, 'x')
            self.assertEqual(ctx.exception.fault_type, 'MQTT_TIMEOUT')
        finally:
            silent.stop()

    def test_connection_refused(self):
        probe = socket.socket()
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
        probe.close()
        with self.assertRaises(MqttFault) as ctx:
            mqtt.execute('mqtt_publish', {'host': '127.0.0.1', 'port': port, 'topic': 't', 'timeoutSeconds': 2}, 'x')
        self.assertIn(ctx.exception.fault_type, ('MQTT_CONNECTION', 'MQTT_TIMEOUT'))

    def test_remaining_length_round_trip(self):
        expected_sizes = {0: 1, 127: 1, 128: 2, 16383: 2, 16384: 3, 2097151: 3, 2097152: 4, 268435455: 4}
        for value, size in expected_sizes.items():
            encoded = encode_remaining_length(value)
            self.assertEqual(len(encoded), size, value)
            self.assertEqual(decode_remaining_length(encoded + b'\xff'), (value, size))
        for bad in (-1, 268435456):
            with self.assertRaises(MqttFault):
                encode_remaining_length(bad)
        with self.assertRaises(MqttFault) as ctx:
            decode_remaining_length(b'\xff\xff\xff\xff\x01')
        self.assertEqual(ctx.exception.fault_type, 'MQTT_PROTOCOL')

    def test_topic_matching(self):
        self.assertTrue(topic_matches('a/+/c', 'a/b/c'))
        self.assertTrue(topic_matches('a/#', 'a'))
        self.assertTrue(topic_matches('#', 'x/y'))
        self.assertFalse(topic_matches('a/+', 'a/b/c'))
        self.assertFalse(topic_matches('#', '$SYS/x'))


if __name__ == '__main__':
    unittest.main()
