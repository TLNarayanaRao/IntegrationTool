"""Emoji and special characters through every connector: what is sent is what arrives.

The connectors talk to servers on this computer (sockets, a Kafka protocol broker, a gRPC
service, a Java process). Texts are compared exactly, code point by code point.
The data formats have their own matrix in test_r25_emoji_formats.py."""
import asyncio
import base64
import io
import json
import os
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent import futures
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from lxml import etree

from app.models import Activity, SharedResource
from app.runtime import WorkflowRuntime
from tests.test_r25_emoji_formats import SAMPLES

ROSE, HEART, SMILE = '\U0001F339', '\u2764\uFE0F\u200D\U0001F525', '\U0001F600'
FAMILY = SAMPLES['family']
MIXED = ROSE + '\n'.join(SAMPLES.values()) + HEART  # an emoji is the first and the last character
RUN = ROSE * 20000  # 80 kB: every buffer border cuts inside a character for one of the four shifts
DOCUMENT = {ROSE + 'name' + FAMILY: MIXED, 'list': [HEART, {SMILE: FAMILY}], 'quote"\\': '<' + ROSE + '&>'}
XML = '<\u0928\u092E id="' + ROSE + '">' + FAMILY + '<![CDATA[' + HEART + '<&]]></\u0928\u092E>'
BODIES = {'alone': HEART, 'mixed': MIXED, 'json text': json.dumps(DOCUMENT, ensure_ascii=False), 'xml text': XML,
          **{f'long run {shift}': 'a' * shift + RUN + SMILE for shift in range(4)}}
TEXT = {'a' + FAMILY: HEART + 'x', 'rose': ROSE, 'all': MIXED.replace('\n', ' ')}  # names and values


def resource(kind, **config):
    return SharedResource(id='c', name='C', type=kind, config=config)


async def activity(runtime, kind, connection, config, last=None, scope=None):
    context = {'resources': {'c': connection}, 'last': last, 'input': {}, 'properties': {}, 'vars': {}, 'context': {},
               'activities': {}, 'tasks': {}, '_deliveryScope': set() if scope is None else scope}
    return await runtime.messaging(kind, {'resourceId': 'c', **config}, context)


def basic(operation, **config):
    async def run():
        context = {'resources': {}, 'last': config.pop('last', None), 'input': {}, 'properties': {}, 'vars': {}, 'context': {},
                   'activities': {}, 'tasks': {}, 'logs': []}
        runtime = WorkflowRuntime()
        return await runtime.execute(Activity(id='a', type='basic', name='A', config={'operation': operation, **config}), context)
    return asyncio.run(run())


class Exact(unittest.TestCase):
    maxDiff = 2000

    def same(self, got, expected, where=''):
        if got != expected:
            if isinstance(got, str) and isinstance(expected, str):
                at = next((i for i, pair in enumerate(zip(got, expected)) if pair[0] != pair[1]), min(len(got), len(expected)))
                self.fail(f'{where}: differs at {at} (lengths {len(got)}, {len(expected)}): {ascii(got[at:at + 12])} is not {ascii(expected[at:at + 12])}')
            self.fail(f'{where}: {ascii(got)[:600]} is not {ascii(expected)[:600]}')


# ---------------------------------------------------------------------- brokers

class KafkaTests(Exact):
    @classmethod
    def setUpClass(cls):
        try:
            from confluent_kafka import Producer
        except ImportError:
            raise unittest.SkipTest('confluent-kafka is not installed') from None
        # librdkafka's own broker: the Kafka protocol on a loopback socket.
        cls.broker = Producer({'bootstrap.servers': 'unused', 'test.mock.num.brokers': 1})
        found = next(iter(cls.broker.list_topics(timeout=10).brokers.values()))
        cls.connection = resource('kafka', bootstrapServers=f'{found.host}:{found.port}')

    def exchange(self, topic, bodies, sending, receiving, **record):
        # The test broker lets only one consumer into a group: every body has a topic and a group of its own.
        async def every():
            return [record for part in await asyncio.gather(*(run(f'{topic}{number}', [body]) for number, body in enumerate(bodies))) for record in part]

        async def run(topic, bodies):
            runtime = WorkflowRuntime()
            try:
                for body in bodies:
                    await activity(runtime, 'kafka', self.connection, {'operation': 'send', 'topic': topic, 'message': body, 'waitForDelivery': True, **record, **sending}, body)
                got = []
                deadline = time.monotonic() + 90
                while len(got) < len(bodies) and time.monotonic() < deadline:
                    result = await activity(runtime, 'kafka', self.connection, {
                        'operation': 'receive', 'topic': topic, 'groupId': 'g-' + topic, 'autoOffsetReset': 'earliest', 'enableAutoCommit': True,
                        'maxMessages': len(bodies) - len(got), 'maxPollRecords': len(bodies) - len(got), 'timeout': 8, 'receiveTimeout': 8, **receiving})
                    got += result.get('messages') or ([result] if result.get('data') is not None else [])
                return got
            finally:
                runtime.close_publishers()
        return asyncio.run(every())

    def test_text_records_keys_and_headers(self):
        got = self.exchange('text', list(BODIES.values()), {}, {}, key=FAMILY + 'key' + HEART, headers=TEXT)
        self.assertEqual(len(got), len(BODIES))
        for (name, body), record in zip(BODIES.items(), got):
            self.same(record['data'], body, name)
            self.same(record['key'], FAMILY + 'key' + HEART, 'key')
            self.same({key: record['headers'].get(key) for key in TEXT}, TEXT, 'headers')

    def test_json_and_bytes(self):
        [record] = self.exchange('json', [DOCUMENT], {'valueSerializer': 'JSON'}, {'valueDeserializer': 'JSON'})
        self.same(record['data'], DOCUMENT)
        [record] = self.exchange('half', [{'a': 'x\ud83d'}], {'valueSerializer': 'JSON'}, {'valueDeserializer': 'JSON'})
        self.same(record['data'], {'a': 'x\ud83d'})  # half of an emoji survives as its JSON escape
        encoded = base64.b64encode(MIXED.encode()).decode()
        [record] = self.exchange('bytes', [encoded], {'valueSerializer': 'Byte Array'}, {'valueDeserializer': 'Byte Array'})
        self.same(base64.b64decode(record['data']).decode(), MIXED)

    def test_a_record_that_is_not_utf8_is_read_and_half_an_emoji_is_named(self):
        from app.faults import MinaFault
        from app.kafka_payload import decode_kafka_value, encode_kafka_value
        self.same(decode_kafka_value('5 \u20ac caf\u00e9'.encode('cp1252')), '5 \u20ac caf\u00e9')
        self.same(decode_kafka_value('{"a":"\u20ac"}'.encode('cp1252'), 'JSON'), {'a': '\u20ac'})
        with self.assertRaisesRegex((MinaFault, ValueError), 'U\\+D83D'):
            encode_kafka_value('ab\ud83dc')


class PubSubTests(Exact):
    @classmethod
    def setUpClass(cls):
        try:
            import grpc
            from google.pubsub_v1.types import (AcknowledgeRequest, ModifyAckDeadlineRequest, PublishRequest, PublishResponse,
                                                PullRequest, PullResponse, ReceivedMessage)
            from google.protobuf.empty_pb2 import Empty
        except ImportError:
            raise unittest.SkipTest('google-cloud-pubsub is not installed') from None
        cls.queue = []

        def publish(request, _context):
            for message in request.messages:
                message.message_id = str(len(cls.queue) + 1)
                cls.queue.append(message)
            return PublishResponse(message_ids=[message.message_id for message in request.messages])

        def pull(request, _context):
            taken, cls.queue[:] = cls.queue[:request.max_messages], cls.queue[request.max_messages:]
            return PullResponse(received_messages=[ReceivedMessage(ack_id=item.message_id, message=item) for item in taken])

        def method(function, request, response):
            return grpc.unary_unary_rpc_method_handler(function, request.deserialize, response.serialize)

        def empty(request):
            return grpc.unary_unary_rpc_method_handler(lambda *_: Empty(), request.deserialize, Empty.SerializeToString)
        size = [('grpc.max_receive_message_length', -1), ('grpc.max_send_message_length', -1)]
        cls.server = grpc.server(futures.ThreadPoolExecutor(4), options=size)
        cls.server.add_generic_rpc_handlers((
            grpc.method_handlers_generic_handler('google.pubsub.v1.Publisher', {'Publish': method(publish, PublishRequest, PublishResponse)}),
            grpc.method_handlers_generic_handler('google.pubsub.v1.Subscriber', {
                'Pull': method(pull, PullRequest, PullResponse), 'Acknowledge': empty(AcknowledgeRequest),
                'ModifyAckDeadline': empty(ModifyAckDeadlineRequest)})))
        port = cls.server.add_insecure_port('127.0.0.1:0')
        cls.server.start()
        cls.connection = resource('pubsub', projectId='qa', emulatorHost=f'127.0.0.1:{port}')

    @classmethod
    def tearDownClass(cls):
        cls.server.stop(0)

    def exchange(self, body, sending=None, receiving=None):
        async def run():
            runtime, scope = WorkflowRuntime(), set()
            try:
                await activity(runtime, 'pubsub', self.connection, {'operation': 'publish', 'topic': 't', 'waitForDelivery': True, 'message': body, 'attributes': TEXT, **(sending or {})}, body)
                got = await activity(runtime, 'pubsub', self.connection, {'operation': 'receive', 'subscription': 's', 'topic': 's', 'maxMessages': 1, **(receiving or {})}, scope=scope)
                await runtime.release_delivery_scope(scope)
                return (got.get('messages') or [got])[0]
            finally:
                runtime.close_publishers()
        return asyncio.run(run())

    def test_text_json_bytes_and_attributes(self):
        for name, body in BODIES.items():
            with self.subTest(name):
                record = self.exchange(body)
                self.same(record['data'], body, name)
                self.same({key: record['attributes'].get(key) for key in TEXT}, TEXT, 'attributes')
        self.same(self.exchange(DOCUMENT, {'valueSerializer': 'JSON'}, {'valueDeserializer': 'JSON'})['data'], DOCUMENT)
        encoded = base64.b64encode(MIXED.encode()).decode()
        self.same(self.exchange(encoded, {'valueSerializer': 'Byte Array'}, {'valueDeserializer': 'Byte Array'})['data'], encoded)


class MqttTests(Exact):
    def test_topics_text_bytes_and_json(self):
        from app import mqtt_connector as mqtt
        from tests.test_mqtt_connector import FakeBroker
        broker = FakeBroker()
        self.addCleanup(broker.stop)
        connection = {'host': '127.0.0.1', 'port': str(broker.port), 'timeoutSeconds': '5'}

        def exchange(number, body, **receiving):
            topic = f'{ROSE}{number}/{FAMILY}/end{HEART}'
            mqtt.execute('mqtt_publish', {**connection, 'topic': topic, 'retain': True, 'qos': 1}, body)
            [record] = mqtt.execute('mqtt_receive', {**connection, 'topicFilter': f'{ROSE}{number}/#', 'waitSeconds': 5, 'maxMessages': 1, **receiving}, None)['messages']
            self.same(record['topic'], topic, 'topic')
            return record['payload']
        for number, (name, body) in enumerate(BODIES.items()):
            self.same(exchange(number, body), body, name)
        self.same(exchange(20, MIXED.encode()), MIXED, 'bytes')
        self.same(exchange(21, DOCUMENT, parseJson='true'), DOCUMENT, 'JSON')
        self.same(exchange(22, '\u20ac caf\u00e9'.encode('cp1252')), '\u20ac caf\u00e9', 'Windows-1252 device')
        with self.assertRaisesRegex(Exception, 'U\\+D83D'):
            exchange(23, 'a\ud83d')


class RabbitTests(Exact):
    """AMQP 0-9-1 frames on a socket, answered by a small queue server built on pika's own codec."""

    @classmethod
    def setUpClass(cls):
        try:
            import pika  # noqa: F401
        except ImportError:
            raise unittest.SkipTest('pika is not installed') from None
        cls.queues = {}
        cls.server = socketserver.ThreadingTCPServer(('127.0.0.1', 0), cls.handler())
        cls.server.daemon_threads = True
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.config = {'brokerType': 'RabbitMQ', 'host': '127.0.0.1', 'port': cls.server.server_address[1], 'username': 'u', 'password': 'p',
                      'hostName': '127.0.0.1', 'portNumber': cls.server.server_address[1], 'hostPort': f'127.0.0.1:{cls.server.server_address[1]}'}

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    @classmethod
    def handler(cls):
        from pika import frame, spec
        queues = cls.queues

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                self.buffer, number, tag = b'', 0, 0
                while len(self.buffer) < 8:
                    self.buffer += self.request.recv(8)
                self.buffer = self.buffer[8:]
                self.reply(0, spec.Connection.Start(server_properties={'capabilities': {'publisher_confirms': True, 'basic.nack': True}}, mechanisms='PLAIN', locales='en_US'))
                while item := self.frame():
                    method = getattr(item, 'method', None)
                    if isinstance(method, spec.Connection.StartOk): self.reply(0, spec.Connection.Tune(10, 131072, 0))
                    elif isinstance(method, spec.Connection.Open): self.reply(0, spec.Connection.OpenOk())
                    elif isinstance(method, spec.Channel.Open): self.reply(item.channel_number, spec.Channel.OpenOk())
                    elif isinstance(method, spec.Queue.Declare):
                        queues.setdefault(method.queue, [])
                        self.reply(item.channel_number, spec.Queue.DeclareOk(method.queue, len(queues[method.queue]), 0))
                    elif isinstance(method, spec.Confirm.Select): self.reply(item.channel_number, spec.Confirm.SelectOk())
                    elif isinstance(method, spec.Basic.Qos): self.reply(item.channel_number, spec.Basic.QosOk())
                    elif isinstance(method, spec.Basic.Publish):
                        header, body = self.frame(), b''
                        while len(body) < header.body_size: body += self.frame().fragment
                        queues.setdefault(method.routing_key, []).append((method.routing_key, header.properties, body))
                        number += 1
                        self.reply(item.channel_number, spec.Basic.Ack(number))
                    elif isinstance(method, spec.Basic.Get):
                        if not queues.get(method.queue): self.reply(item.channel_number, spec.Basic.GetEmpty()); continue
                        key, properties, body = queues[method.queue].pop(0)
                        tag += 1
                        self.reply(item.channel_number, spec.Basic.GetOk(tag, False, '', key, 0))
                        self.request.sendall(frame.Header(item.channel_number, len(body), properties).marshal())
                        for start in range(0, len(body), 100001):  # borders inside a character
                            self.request.sendall(frame.Body(item.channel_number, body[start:start + 100001]).marshal())
                    elif isinstance(method, spec.Channel.Close): self.reply(item.channel_number, spec.Channel.CloseOk())
                    elif isinstance(method, spec.Connection.Close):
                        self.reply(0, spec.Connection.CloseOk())
                        return

            def reply(self, channel, method):
                self.request.sendall(frame.Method(channel, method).marshal())

            def frame(self):
                while True:
                    used, item = frame.decode_frame(self.buffer)
                    if item is not None:
                        self.buffer = self.buffer[used:]
                        return item
                    if not (chunk := self.request.recv(1 << 20)): return None
                    self.buffer += chunk
        return Handler

    def exchange(self, body, sending=None, receiving=None):
        from app import amqp
        queue = f'orders-{ROSE}-{FAMILY}'
        amqp.send(self.config, {'queueName': queue, 'body': body, 'message': body, 'correlationID': HEART, 'type': ROSE,
                                'dynamicProperties': TEXT, 'properties': TEXT, 'messageProperties': TEXT, 'userProperties': TEXT, **(sending or {})})
        message, _settle = amqp.get(self.config, {'queueName': queue, 'acknowledgeMode': 'Auto', 'timeout': 5, **(receiving or {})})
        return message

    def test_text_bytes_json_and_properties(self):
        for name, body in BODIES.items():
            message = self.exchange(body)
            self.same(message['body'], body, name)
            self.same((message['MessageProperties']['correlationID'], message['MessageProperties']['type']), (HEART, ROSE), 'properties')
        self.same(json.loads(self.exchange(DOCUMENT)['body']), DOCUMENT)
        self.same(bytes(self.exchange(MIXED.encode(), receiving={'messageType': 'BytesMessage'})['body']), MIXED.encode())
        self.same(self.exchange('\u20ac caf\u00e9', {'contentType': 'text/plain; charset=windows-1252'})['body'], '\u20ac caf\u00e9', 'declared character set')
        self.same(self.exchange('\u20ac caf\u00e9'.encode('cp1252'))['body'], '\u20ac caf\u00e9', 'undeclared Windows-1252')


JMS_PROVIDER = r'''package fixture;
import java.io.*; import java.util.*;
/** A JMS provider that keeps its queues in files; the connector's JVMs share it. */
public class LoopJms {
    interface TextMessage { String getText(); }
    interface BytesMessage { long getBodyLength(); int readBytes(byte[] data); void writeBytes(byte[] data); }
    interface MapMessage { Enumeration<String> getMapNames(); Object getObject(String name); }
    interface StreamMessage { Object readObject() throws EOFException; }
    static class EOFException extends Exception { }
    final String folder;
    public LoopJms(String url) { folder = url; }
    public Connection createConnection(String user, String password) { return new Connection(); }
    public class Connection {
        public void start() {} public void stop() {} public void close() {} public void setClientID(String id) {}
        public Session createSession(boolean transacted, int mode) { return new Session(); }
    }
    public class Session {
        public String createQueue(String name) { return name; } public String createTopic(String name) { return name; }
        public Producer createProducer(Object destination) { return new Producer((String) destination); }
        public Consumer createConsumer(Object destination) { return new Consumer((String) destination); }
        public Consumer createConsumer(Object destination, String selector) { return new Consumer((String) destination); }
        public Text createTextMessage(String body) { Text m = new Text(); m.values.put("", body); return m; }
        public Bytes createBytesMessage() { return new Bytes(); } public MapBody createMapMessage() { return new MapBody(); }
        public Stream createStreamMessage() { return new Stream(); }
        public void close() {} public void commit() {} public void recover() {}
    }
    public static class Message implements Serializable {
        LinkedHashMap<String, Object> properties = new LinkedHashMap<>(), values = new LinkedHashMap<>(); String id, correlation, type; int read;
        public void setJMSCorrelationID(String v) { correlation = v; } public String getJMSCorrelationID() { return correlation; }
        public void setJMSType(String v) { type = v; } public String getJMSType() { return type; } public String getJMSMessageID() { return id; }
        public void setStringProperty(String n, String v) { properties.put(n, v); }
        public Object getObjectProperty(String n) { return properties.get(n); }
        public Enumeration<String> getPropertyNames() { return Collections.enumeration(properties.keySet()); }
        public void acknowledge() {}
    }
    public static class Text extends Message implements TextMessage { public String getText() { return (String) values.get(""); } }
    public static class Bytes extends Message implements BytesMessage {
        public long getBodyLength() { return ((byte[]) values.get("")).length; }
        public int readBytes(byte[] d) { byte[] b = (byte[]) values.get(""); System.arraycopy(b, 0, d, 0, d.length); return d.length; }
        public void writeBytes(byte[] d) { values.put("", d); }
    }
    public static class MapBody extends Message implements MapMessage {
        public Enumeration<String> getMapNames() { return Collections.enumeration(values.keySet()); }
        public Object getObject(String n) { return values.get(n); }
        public void setString(String n, String v) { values.put(n, v); }
    }
    public static class Stream extends Message implements StreamMessage {
        public void writeString(String v) { values.put("" + values.size(), v); }
        public Object readObject() throws EOFException { if (read >= values.size()) throw new EOFException(); return values.get("" + read++); }
    }
    File file(String destination) throws Exception {
        StringBuilder name = new StringBuilder(); for (char c : destination.toCharArray()) name.append(Integer.toHexString(c)).append('-');
        return new File(folder, name.toString());
    }
    public class Producer {
        final String destination; Producer(String d) { destination = d; }
        public void setDeliveryMode(int v) {} public void setPriority(int v) {} public void setTimeToLive(long v) {} public void close() {}
        public void send(Message message) throws Exception {
            message.id = "ID:" + System.nanoTime();
            File part = new File(folder, "part" + message.id.substring(3));
            try (ObjectOutputStream out = new ObjectOutputStream(new FileOutputStream(part))) { out.writeObject(message); }
            if (!part.renameTo(file(destination))) throw new IOException("The queue still holds a message");
        }
    }
    public class Consumer {
        final String destination; Consumer(String d) { destination = d; }
        public Message receiveNoWait() throws Exception { return receive(1); }
        public Message receive(long timeout) throws Exception {
            File file = file(destination); long end = System.currentTimeMillis() + timeout;
            while (!file.exists()) { if (System.currentTimeMillis() > end) return null; Thread.sleep(20); }
            Message message; try (ObjectInputStream in = new ObjectInputStream(new FileInputStream(file))) { message = (Message) in.readObject(); }
            file.delete(); return message;
        }
        public void close() {}
    }
}
'''


@unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK required')
class JmsTests(Exact):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(cls.folder.name)
        cls.classes, cls.data = root / 'classes', root / 'data'
        cls.classes.mkdir()
        cls.data.mkdir()
        (root / 'LoopJms.java').write_text(JMS_PROVIDER, encoding='utf-8')
        bridge = Path(__file__).resolve().parents[2] / 'java-bridge/src/com/mina/bridge/MinaJavaBridge.java'
        subprocess.run(['javac', '-encoding', 'UTF-8', '-d', str(cls.classes), str(bridge), str(root / 'LoopJms.java')], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def setUp(self):
        from app import java_bridge
        self.bridge = java_bridge
        for item in (patch.object(java_bridge, '_classpath', return_value=(str(self.classes), [])),
                     patch.object(java_bridge, '_java_executable', return_value=shutil.which('java'))):
            item.start()
            self.addCleanup(item.stop)
        self.addCleanup(java_bridge.close_jms_senders, force=True)
        self.config = {'connectionFactoryClass': 'fixture.LoopJms', 'serverUrl': str(self.data), 'username': 'u', 'password': 'p', '_executionScope': 'chars'}

    def exchange(self, body, kind='Text'):
        queue = 'orders' + ROSE + FAMILY
        self.bridge.execute_jms(self.config, 'send', queue, body, {'messageType': kind, 'correlationId': HEART, 'type': ROSE, 'properties': TEXT})
        got = self.bridge.execute_jms(self.config, 'receive', queue, options={'receiveTimeout': 10000})
        self.same({key: got['properties'].get(key) for key in TEXT}, TEXT, 'properties')
        self.same((got['headers']['JMSCorrelationID'], got['headers']['JMSType']), (HEART, ROSE), 'headers')
        return got['body']

    def test_text_bytes_map_and_stream_messages(self):
        for name, body in BODIES.items():
            self.same(self.exchange(body), body, name)
        self.same(json.loads(self.exchange(DOCUMENT)), DOCUMENT)
        self.same(self.exchange(MIXED, 'Bytes'), MIXED)
        self.same(self.exchange(TEXT, 'Map'), TEXT)
        self.same(self.exchange(list(TEXT.values()), 'Stream'), list(TEXT.values()))
        # Line separators inside JSON and half of an emoji stay what they are.
        for odd in ('a\u2028b\u2029c\u0085d\x0be\x1cf', 'half \ud83d', 'end \ude00\ud83d'):
            self.same(self.exchange(odd), odd, 'odd')

    def test_listener(self):
        listener = self.bridge.start_jms_listener(self.config, 'events' + ROSE, {})
        try:
            for name, body in {**BODIES, 'half': 'a\ud83d'}.items():
                self.bridge.execute_jms(self.config, 'send', 'events' + ROSE, body, {'properties': TEXT})
                deadline = time.monotonic() + 20
                event = None
                while not (event and event.get('received')) and time.monotonic() < deadline:
                    event = asyncio.run(asyncio.wait_for(listener.next_event(), 20))
                listener.acknowledge(event['deliveryId'], True)
                self.same(event['body'], body, name)
                self.same({key: event['properties'].get(key) for key in TEXT}, TEXT, 'properties')
        finally:
            listener.close()


class HttpTests(Exact):
    def test_listener_and_client(self):
        """A real listener: body, form, multipart, query, path, headers and the reply."""
        from app import http_transport as transport
        from app.http_server import serve
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        seen, line = {}, MIXED.replace('\n', ' ')

        async def handler(_meta, payload):
            seen.clear()
            seen.update(payload)
            return {'statusCode': 200, 'body': payload['body'], 'headers': {
                'content-type': payload['headers'].get('content-type', 'text/plain'), **({'x-note': payload['headers']['x-note']} if 'x-note' in payload['headers'] else {})}}

        def exercise():
            url = f'http://127.0.0.1:{port}'

            def send(body=None, media='application/json', path='/t', **config):
                return transport.request({'url': url + path, 'method': 'POST', 'contentType': media, 'body': body, **config})
            for name, body in BODIES.items():
                self.same(send(body, 'text/plain')['body'], body, name)
                self.same(seen['body'], body, name)
                self.same(send({'a' + FAMILY: body})['body'], {'a' + FAMILY: body}, name)
            for media in ('application/xml', 'text/xml; charset=iso-8859-1', 'application/soap+xml; charset=utf-16'):
                answer = send('<a>' + FAMILY + '</a>', media)['body']  # a small character set carries it as references
                self.assertIn(answer, ('<a>' + FAMILY + '</a>', '<a>' + ''.join(f'&#{ord(char)};' for char in FAMILY) + '</a>'), media)
            send({ROSE + 'field': line, 'b': HEART}, 'application/x-www-form-urlencoded', raiseForStatus=False)
            self.same(seen['body'], {ROSE + 'field': line, 'b': HEART}, 'form')
            answer = send('x', 'text/plain', '/p/{id}', pathParameters={'id': FAMILY}, query={'q' + ROSE: line}, headers={'X-Note': FAMILY + ' note ' + HEART})
            self.same(seen['pathParameters'], {'id': FAMILY}, 'path')
            self.same(seen['query'], {'q' + ROSE: line}, 'query')
            self.same((seen['headers']['x-note'], answer['headers']['x-note']), (FAMILY + ' note ' + HEART,) * 2, 'header')
            for stream in (False, True):
                part = {'textContent': MIXED, 'mimeHeaders': {'Content-Disposition': f'form-data; name="{ROSE}"; filename="{FAMILY}.txt"', 'Content-Transfer-Encoding': '8bit'}}
                transport.request({'url': url + '/t', 'method': 'POST', 'contentType': 'multipart/form-data', 'streamRequest': stream,
                                   'RestInputRequest': {'Config': {}, 'mimeEnvelopeElement': {'mimePart': [part]}}})
                [part] = seen['mimeEnvelopeElement']['mimePart']
                self.same((part['textContent'], part['fileName']), (MIXED, FAMILY + '.txt'), 'multipart')
            # An old client that sends Windows-1252 without saying so.
            for data, media, expected in (('{"a":"5 \u20ac"}'.encode('cp1252'), 'application/json', {'a': '5 \u20ac'}),
                                          (('{"a":"' + ROSE + '"}').encode('utf-16'), 'application/json', {'a': ROSE})):
                with socket.create_connection(('127.0.0.1', port), 5) as client:
                    client.sendall(f'POST /t HTTP/1.1\r\nHost: x\r\nConnection: close\r\nContent-Type: {media}\r\nContent-Length: {len(data)}\r\n\r\n'.encode() + data)
                    while client.recv(65536): pass
                self.same(seen['body'], expected)

        async def run():
            ready, config = asyncio.Event(), {'host': '127.0.0.1', 'port': port}
            job = asyncio.create_task(serve([(None, config, {'path': path, 'methods': 'GET,POST'}) for path in ('/t', '/p/{id}')], handler, ready))
            await asyncio.wait_for(ready.wait(), 10)
            try:
                await asyncio.to_thread(exercise)
            finally:
                job.cancel()
                await asyncio.gather(job, return_exceptions=True)
        asyncio.run(run())


# ------------------------------------------------------------- files and transfer

class ArchiveTests(Exact):
    def test_zip_names_and_suite_names(self):
        from app import payload_codecs
        from app.models import Project
        names = [f'{ROSE}/{FAMILY} {HEART}.txt', '\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645.txt', SAMPLES['flag England'] + '.xml']
        entries = payload_codecs._ZipNames()
        for name in names:
            entries.add(name)
        with self.assertRaises(payload_codecs.PayloadCodecError):
            entries.add('invoice\u202etxt.exe')
        suite = {'cases': [{'name': FAMILY, 'input': {}, 'expected': {}}]}
        task = {'id': 'main', 'name': 'Main', 'activities': [{'id': 's', 'name': 'S', 'type': 'start'}], 'transitions': []}
        for name in (FAMILY, HEART + ' orders', ROSE):
            Project.model_validate({'id': 'p', 'name': 'P', 'tasks': [task], 'test_suites': {name: suite}})



class SmallFtp(socketserver.StreamRequestHandler):
    """Just enough RFC 959 and RFC 2640 for one folder; names travel as UTF-8 bytes."""

    def handle(self):
        root, passive, renamed = self.server.root, None, None

        def say(text): self.wfile.write(text.encode() + b'\r\n')
        say('220 ready')
        while line := self.rfile.readline():
            verb, _, argument = line.rstrip(b'\r\n').decode('utf-8').partition(' ')
            verb, path = verb.upper(), root / argument.lstrip('/')
            if verb in ('USER',): say('331 password')
            elif verb == 'PASS': say('230 welcome')
            elif verb in ('TYPE', 'NOOP', 'OPTS', 'CWD'): say('200 ok')
            elif verb == 'PWD': say('257 "/"')
            elif verb == 'FEAT': self.wfile.write(b'211-Features:\r\n UTF8\r\n SIZE\r\n211 End\r\n')
            elif verb in ('EPSV', 'PASV'):
                passive = socket.create_server(('127.0.0.1', 0))
                port = passive.getsockname()[1]
                say(f'229 Entering (|||{port}|)' if verb == 'EPSV' else f'227 ok (127,0,0,1,{port >> 8},{port & 255})')
            elif verb == 'SIZE': say(f'213 {path.stat().st_size}' if path.is_file() else '550 no such file')
            elif verb == 'DELE': path.unlink(); say('250 ok')
            elif verb == 'RNFR': renamed = path; say('350 to?')
            elif verb == 'RNTO': os.replace(renamed, path); say('250 ok')
            elif verb in ('STOR', 'RETR', 'NLST', 'LIST'):
                if verb == 'RETR' and not path.is_file(): say('550 no such file'); continue
                say('150 opening')
                data, _ = passive.accept()
                with data:
                    if verb == 'STOR':
                        with path.open('wb') as target:
                            while chunk := data.recv(8191): target.write(chunk)
                    elif verb == 'RETR': data.sendall(path.read_bytes())
                    else: data.sendall(''.join(item.name + '\r\n' for item in root.iterdir()).encode())
                passive.close()
                say('226 done')
            elif verb == 'QUIT': say('221 bye'); return
            else: say('502 not implemented')


class TransferTests(Exact):
    def verify(self, kind, connection, root):
        from app.transfer import transfer
        name = f'{ROSE} order {FAMILY} \u00e9 e\u0301{HEART}.txt'
        for label, body in BODIES.items():
            transfer(kind, 'put', {**connection, 'remotePath': name, 'content': body, 'overwrite': True})
            self.same((root / name).read_bytes(), body.encode(), label)
            got = transfer(kind, 'get', {**connection, 'remotePath': name})
            self.same(got['content'], body, label)
        entries = [entry if isinstance(entry, str) else entry['name'] for entry in transfer(kind, 'dir', connection)['entries']]
        self.assertIn(name, entries)
        transfer(kind, 'delete', {**connection, 'remotePath': name})
        self.assertFalse((root / name).exists())
        # The setting is the character set of the content; names stay UTF-8 when it cannot carry FTP commands.
        for encoding in ('utf-16', 'windows-1252'):
            transfer(kind, 'put', {**connection, 'remotePath': 'plain.txt', 'content': '\u20ac \u201cx\u201d', 'encoding': encoding, 'overwrite': True})
            self.same((root / 'plain.txt').read_bytes(), '\u20ac \u201cx\u201d'.encode(encoding), encoding)
            self.same(transfer(kind, 'get', {**connection, 'remotePath': 'plain.txt', 'encoding': encoding})['content'], '\u20ac \u201cx\u201d', encoding)
        self.same(transfer(kind, 'get', {**connection, 'remotePath': 'plain.txt'})['content'], '\u20ac \u201cx\u201d', 'undeclared Windows-1252')
        with self.assertRaisesRegex(ValueError, 'U\\+1F339'):
            transfer(kind, 'put', {**connection, 'remotePath': 'plain.txt', 'content': 'a' + ROSE, 'encoding': 'windows-1252', 'overwrite': True})

    def test_ftp(self):
        with tempfile.TemporaryDirectory() as folder:
            server = socketserver.ThreadingTCPServer(('127.0.0.1', 0), SmallFtp)
            server.daemon_threads, server.root = True, Path(folder)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                self.verify('ftp', {'host': '127.0.0.1', 'port': server.server_address[1], 'username': 'u', 'password': 'p', 'timeout': 5}, Path(folder))
            finally:
                server.shutdown()
                server.server_close()

    def test_sftp(self):
        from tests.test_transfer_network import sftp_server
        with tempfile.TemporaryDirectory() as folder, sftp_server(Path(folder).resolve()) as connection:
            self.verify('sftp', {**connection, 'timeout': 10}, Path(folder).resolve())


# ----------------------------------------------------------------------- mail

class MailTests(Exact):
    FILE = f'{ROSE} report {FAMILY} {HEART}.txt'

    def send(self, **config):
        from app import email_connectors
        from tests.test_new_connectivity_activities import SmtpStub
        with SmtpStub() as stub:
            email_connectors.execute('email_send', {'from': f'{ROSE} Sender {FAMILY} <orders@example.test>', 'to': [f'{HEART} Reader <reader@example.test>'], **config},
                                     None, 'smtp', {'host': '127.0.0.1', 'port': stub.port, 'security': 'none', 'timeoutSeconds': 5})
        return stub.sessions[-1]['data']

    def test_send_and_receive(self):
        from app import email_connectors
        from tests.test_new_connectivity_activities import PASSWORD, FakeImap
        subject = MIXED.replace('\n', ' ').replace('\u2028', '').replace('\u2029', '').replace('\u0085', '')
        for name, body in BODIES.items():
            raw = self.send(subject=subject, textBody=body, htmlBody=f'<p>{body}</p>', headers={'X-Note': FAMILY + ' note ' + HEART},
                            attachments=[{'name': self.FILE, 'contentType': 'text/plain', 'contentBase64': base64.b64encode(body.encode()).decode()}])
            FakeImap.instances, FakeImap.moved, FakeImap.fail = [], [], {}
            FakeImap.capabilities_list, FakeImap.mailbox = ('IMAP4REV1', 'UIDPLUS', 'MOVE'), {1: {'raw': raw, 'flags': set()}}
            with patch.object(email_connectors.imaplib, 'IMAP4_SSL', FakeImap):
                [message] = email_connectors.execute('email_receive', {'mailbox': 'Orders ' + ROSE, 'maxMessageBytes': 5000000}, None, 'imap', {
                    'host': 'imap.example.test', 'username': 'inbox', 'password': PASSWORD, 'timeoutSeconds': 5})['messages']
            for message in (message, email_connectors.execute('email_parse', {}, raw)):
                with self.subTest(name):
                    self.same(message['subject'], subject, 'subject')
                    self.same((message['from']['name'], message['to'][0]['name']), (f'{ROSE} Sender {FAMILY}', f'{HEART} Reader'), 'addresses')
                    self.same(message['text'].replace('\r\n', '\n').removesuffix('\n'), body, 'text')
                    self.same(message['html'].replace('\r\n', '\n').removesuffix('\n'), f'<p>{body}</p>', 'html')
                    [attached] = message['attachments']
                    self.same(attached.get('name') or attached.get('fileName') or attached.get('filename'), self.FILE, 'file name')
                    self.same(base64.b64decode(attached['contentBase64']).decode(), body, 'attachment')

    def test_mail_with_undeclared_bytes_is_read(self):
        from app import email_connectors
        raw = 'From: a@example.test\nTo: b@example.test\nSubject: plain\nContent-Type: text/plain\nContent-Transfer-Encoding: 8bit\n\n5 \u20ac caf\u00e9'.encode('cp1252')
        self.same(email_connectors.execute('email_parse', {}, raw)['text'].strip(), '5 \u20ac caf\u00e9')


class MllpTests(Exact):
    def test_send_receive_and_acknowledge(self):
        from app import hl7, main  # noqa: F401
        from tests.test_mllp_listener import MllpStudioTests, Sender, free_port, message, project
        port, texts = free_port(), [MIXED.replace('\n', ' '), FAMILY, HEART + 'x' + ROSE, 'abc' + RUN]

        def exercise():
            Sender(port).sock.close()  # waits until the listener is open
            replies = []
            for text in texts:
                body = message('A', 'SMITH', 'ADT^A01', '', '', '', '', '', 'UNICODE UTF-8') + 'NTE|1||' + text + '\r'
                replies.append(hl7.mllp_send({'host': '127.0.0.1', 'port': port, 'message': body}, None))
            return replies
        helper = MllpStudioTests()
        flow = project(port)
        next(item for item in flow.tasks[0].activities if item.id == 'log').config['message'] = '${activities.parse.output.values.NTE-3}'
        for item in helper.studio(flow, exercise):
            self.assertEqual(item['ackCode'], 'AA')
        received = helper.messages()
        for text in texts:
            self.assertIn(text, received, ascii(text[:40]))
        for text in texts:
            parsed = hl7.parse(message('A') + 'NTE|1||' + text + '\r')
            self.same(parsed['values']['NTE-3'], text)


# ----------------------------------------------------------------- cloud services

class AwsTests(Exact):
    def test_s3_objects_and_sqs_messages(self):
        try:
            import boto3
        except ImportError:
            raise unittest.SkipTest('boto3 is not installed') from None
        from urllib.parse import unquote, urlsplit
        from app import platform_connectors as platform
        objects, messages = {}, []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            def log_message(self, *_): pass

            def body(self):
                if self.headers.get('Transfer-Encoding') != 'chunked':
                    return self.rfile.read(int(self.headers.get('Content-Length') or 0))
                found = b''
                while size := int(self.rfile.readline().split(b';')[0], 16):
                    found += self.rfile.read(size)
                    self.rfile.readline()
                while self.rfile.readline().strip(): pass
                return found

            def answer(self, data, media='application/x-amz-json-1.0'):
                self.send_response(200)
                self.send_header('Content-Type', media)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_PUT(self):
                data = self.body()
                if 'aws-chunked' in (self.headers.get('Content-Encoding') or ''):
                    found = b''
                    stream = io.BytesIO(data)
                    while size := int(stream.readline().split(b';')[0], 16):
                        found += stream.read(size)
                        stream.readline()
                    data = found
                objects[unquote(urlsplit(self.path).path)] = data
                self.answer(b'')

            def do_GET(self):
                self.answer(objects[unquote(urlsplit(self.path).path)], 'text/plain')

            def do_POST(self):
                import hashlib
                request = json.loads(self.body())
                if self.headers['X-Amz-Target'].endswith('SendMessage'):
                    messages.append(request['MessageBody'])
                    result = {'MessageId': '1', 'MD5OfMessageBody': hashlib.md5(request['MessageBody'].encode()).hexdigest()}
                else:
                    body = messages.pop(0)
                    result = {'Messages': [{'MessageId': '1', 'ReceiptHandle': 'r', 'Body': body, 'MD5OfBody': hashlib.md5(body.encode()).hexdigest()}]}
                self.answer(json.dumps(result, ensure_ascii=False).encode())
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f'http://127.0.0.1:{server.server_address[1]}'

        def client(service, _config):
            from botocore.config import Config
            return boto3.session.Session().client(service, region_name='us-east-1', endpoint_url=url, aws_access_key_id='test', aws_secret_access_key='test',
                                                  config=Config(s3={'addressing_style': 'path'}))
        with patch.object(platform, '_aws', client):
            key = f'in/{ROSE} {FAMILY}/{HEART}.txt'
            for name, body in BODIES.items():
                platform.execute('s3_put', {'bucket': 'b', 'objectKey': key}, body)
                self.same(list(objects), [f'/b/{key}'], 'key')
                self.same(base64.b64decode(platform.execute('s3_get', {'bucket': 'b', 'objectKey': key}, None)['contentBase64']).decode(), body, name)
                platform.execute('sqs_send', {'queueUrl': url + '/1/q'}, body)
                self.same(platform.execute('sqs_receive', {'queueUrl': url + '/1/q'}, None)['body'], body, name)
            document = {**DOCUMENT, 'control': 'a\x01b\ud83d'}
            platform.execute('sqs_send', {'queueUrl': url + '/1/q'}, document)
            self.same(json.loads(platform.execute('sqs_receive', {'queueUrl': url + '/1/q'}, None)['body']), document)
            with self.assertRaisesRegex(Exception, 'U\\+0001'):
                platform.execute('sqs_send', {'queueUrl': url + '/1/q'}, 'a\x01')


class StoreTests(Exact):
    def test_redis_cache(self):
        """The Redis protocol on a socket: keys and values are bytes and come back as they were."""
        from app import integration_patterns as patterns
        values = {}

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                queued = None  # the answers inside MULTI ... EXEC
                while line := self.rfile.readline():
                    parts = [self.rfile.read(int(self.rfile.readline()[1:]) + 2)[:-2] for _ in range(int(line[1:]))]
                    command = parts[0].upper()
                    if command == b'SET':
                        values[parts[1]] = parts[2]
                        answer = b'+OK\r\n'
                    elif command == b'GET':
                        found = values.get(parts[1])
                        answer = b'$-1\r\n' if found is None else b'$%d\r\n%s\r\n' % (len(found), found)
                    elif command in (b'PTTL', b'DEL'): answer = b':-1\r\n'
                    elif command == b'HELLO': answer = b'-ERR unknown command\r\n'
                    else: answer = b'+OK\r\n'
                    if command == b'MULTI': queued = []
                    elif command == b'EXEC': answer, queued = b'*%d\r\n' % len(queued) + b''.join(queued), None
                    elif queued is not None: answer = (queued.append(answer), b'+QUEUED\r\n')[1]
                    self.wfile.write(answer)
        server = socketserver.ThreadingTCPServer(('127.0.0.1', 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        config = {'store': 'redis', 'cacheStore': 'redis', 'redisUrl': f'redis://127.0.0.1:{server.server_address[1]}/0', 'cacheKey': ROSE + FAMILY, '_applicationId': 'a'}
        for name, body in {**BODIES, 'document': DOCUMENT, 'half': 'a\ud83d'}.items():
            asyncio.run(patterns.execute('cache_put', {**config, 'value': body}, None))
            self.assertTrue(values, 'the value did not reach the server')
            self.same(asyncio.run(patterns.execute('cache_get', config, None))['value'], body, name)

    def test_ldap_names_values_and_filters(self):
        """Against ldap3's own in-memory directory, not a socket."""
        try:
            from tests.test_new_connectivity_activities import LdapTests
        except ImportError:
            raise unittest.SkipTest('ldap3 is not installed') from None
        helper = LdapTests()
        helper.setUp()
        try:
            dn = f'uid={ROSE}{FAMILY},ou=People,dc=example,dc=com'
            helper.run_ldap('ldap_modify', changeType='add', dn=dn, attributes={'objectClass': ['inetOrgPerson'], 'uid': ROSE + FAMILY, 'cn': MIXED, 'sn': HEART})
            [entry] = helper.run_ldap('ldap_search', filter='(sn={name})', filterParameters={'name': HEART}, attributes='uid, cn, sn')['entries']
            self.same((entry['dn'], entry['attributes']['cn'], entry['attributes']['sn']), (dn, [MIXED], [HEART]))
        finally:
            helper.doCleanups()


class DatabaseTests(Exact):
    def test_sqlite(self):
        from app.jdbc import execute
        with tempfile.TemporaryDirectory() as folder:
            self.exercise({'driver': 'sqlite', 'url': str(Path(folder) / f'{ROSE}.db')}, 'TEXT', execute)

    @unittest.skipUnless(os.environ.get('MINA_TEST_MYSQLD'), 'Set MINA_TEST_MYSQLD to run disposable real MySQL integration tests')
    def test_mysql(self):
        from app.jdbc import execute
        from tests.test_mysql_live import MySQLLiveTests

        class Server(MySQLLiveTests): pass
        Server.setUpClass()
        try:
            self.exercise(Server.config, 'LONGTEXT', execute)
        finally:
            Server.tearDownClass()

    def exercise(self, connection, kind, execute):
        quote = '`' if connection['driver'] == 'mysql' else '"'
        table, column = f'{quote}orders{quote}', f'{quote}note_\u0928{quote}'
        execute(connection, {'operation': 'dynamic', 'sql': f'CREATE TABLE {table} (id INTEGER, {column} {kind})'})
        values = [*BODIES.values(), *SAMPLES.values()]
        for number, body in enumerate(values[:8]):
            execute(connection, {'operation': 'insert', 'sql': f'INSERT INTO {table} VALUES (:id, :note)', 'parameters': {'id': number, 'note': body}})
        execute(connection, {'operation': 'insert', 'sql': f'INSERT INTO {table} VALUES (:id, :note)', 'batchUpdate': True,
                             'records': [{'id': number + 8, 'note': body} for number, body in enumerate(values[8:])]})
        rows = execute(connection, {'operation': 'query', 'sql': f'SELECT * FROM {table} ORDER BY id', 'maxRows': 1000})['rows']
        self.assertEqual(len(rows), len(values))
        for body, row in zip(values, rows):
            self.same(row['note_\u0928'], body)
        # In the statement text and as a search value.
        [row] = execute(connection, {'operation': 'query', 'sql': f"SELECT '{FAMILY}{ROSE}' AS found, id FROM {table} WHERE {column} = :note", 'parameters': {'note': HEART}})['rows'][:1]
        self.same(row['found'], FAMILY + ROSE)


# --------------------------------------------------------------- code and commands

class CodeTests(Exact):
    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK required')
    def test_java_invoke(self):
        source = ('public class Echo { public static String echo(String a) { return "' + ROSE + '" + a + "' + HEART + '"; }'
                  ' public static String fail(String a) { throw new IllegalStateException(a); } }')
        runtime = WorkflowRuntime()
        for body in (FAMILY, MIXED, 'a' + RUN):
            result = asyncio.run(runtime.java_worker({'className': 'Echo', 'method': 'echo', 'sourceCode': source, 'parameters': [body]}, None))
            self.same(result['methodReturnValue'], ROSE + body + HEART)
        with self.assertRaisesRegex(Exception, ROSE + FAMILY):
            asyncio.run(runtime.java_worker({'className': 'Echo', 'method': 'fail', 'sourceCode': source, 'parameters': [ROSE + FAMILY]}, None))

    def test_python_invoke(self):
        source = f'def echo(value):\n    print(value)\n    return "{ROSE}" + value\n'
        got = asyncio.run(WorkflowRuntime().python_worker({'function': 'echo', 'sourceCode': source, 'parameters': [MIXED]}, None))
        self.same(got['result'], ROSE + MIXED)

    def test_external_command(self):
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / 'echo.py'
            script.write_text('import os, sys\nsys.stdout.buffer.write(sys.stdin.buffer.read() + sys.argv[1].encode() + os.environ["NOTE"].encode())\n'
                              'sys.stderr.buffer.write("\u20ac caf\u00e9".encode("cp1252"))\n', encoding='utf-8')
            for body in BODIES.values():
                output = Path(folder) / (ROSE + '.out')
                result = basic('external_command', command=f'"{sys.executable}" "{script}" "{FAMILY}"', input=body, environment={'NOTE': HEART}, outputFile=str(output))
                self.same(result['output'], body + FAMILY + HEART)
                self.same(result['error'], '\u20ac caf\u00e9', 'output in the Windows code page')
                self.same(output.read_bytes(), (body + FAMILY + HEART + '\u20ac caf\u00e9').encode(), 'output file')
            lines = basic('external_command', command=f'"{sys.executable}" "{script}" x', input='a\u2028b\u0085c\nd', environment={'NOTE': ''},
                          outputLineSplitting='AtOperatingSystemLineEnd')['output']
            self.same(lines, ['a\u2028b\u0085c', 'dx'])  # only line feeds end a line


class IdocTests(Exact):
    def test_an_emoji_takes_two_positions_like_in_sap(self):
        from app import sap
        self.same(sap._units('a' + ROSE + 'b'), 'a\ud83c\udf39b')
        self.same(sap._characters(sap._units(MIXED)), MIXED)
        self.assertIs(sap._units('plain'), sap._units('plain'))


class OperationsTests(Exact):
    def test_a_failed_job_keeps_its_input(self):
        """The input is stored for replay from the Control Plane."""
        from tests.test_cp_engine_hooks import RuntimeOps
        payload = {**DOCUMENT, 'half': 'a\ud83db', 'controls': '\x00\x01\x1a\u2028\u0085\ufeff'}
        record = json.loads(json.dumps(RuntimeOps.encode_input(payload), ensure_ascii=False).encode('utf-8', 'backslashreplace'))
        self.same(record['input'], payload)
        self.assertNotIn('inputLossy', record)

    def test_exported_engine_run_debug_command_line_and_log(self):
        from tests.test_python_mapper_parity import PythonMapperParityTests, engine_python_files
        helper = PythonMapperParityTests()
        project = helper.project([{'target': 'copy', 'source': '${input.text}'}, {'target': HEART, 'source': f'concat("{ROSE}", ${{input.{SMILE}}})'}], {'result.value': '${last}'})
        nodes = project['tasks'][0]['activities']
        nodes.insert(1, {'id': 'Log', 'name': 'Log ' + ROSE, 'type': 'log', 'config': {'message': 'job ${input.text}'}})
        project['tasks'][0]['transitions'] = [{'id': str(i), 'source': a['id'], 'target': b['id']} for i, (a, b) in enumerate(zip(nodes, nodes[1:]))]
        payload = {'text': MIXED, SMILE: FAMILY}
        expected = {'value': {'copy': MIXED, HEART: ROSE + FAMILY}}
        helper.assert_studio(project, payload, expected)
        helper.assert_exports(project, payload, expected, test_zip=True)
        # A Windows console in code page 1252 must not stop a job, with the input typed as it is.
        with tempfile.TemporaryDirectory() as folder:
            for name, data in engine_python_files(project, {'local': []}).items():
                path = Path(folder) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            payload['text'] = MIXED.replace('\n', ' ')
            run = subprocess.run([sys.executable, '-B', '-m', 'application.main', '--task', 'main', '--input', json.dumps(payload, ensure_ascii=False)],
                                 cwd=folder, capture_output=True, timeout=60, env={**os.environ, 'PYTHONIOENCODING': 'cp1252', 'PYTHONUTF8': '0'})
            self.assertEqual(run.returncode, 0, run.stderr[-2000:])
            self.same(json.loads(run.stdout.decode('cp1252'))['value']['copy'], payload['text'])


class ExportedToolTests(Exact):
    def test_saved_cases_and_json_lines_in_a_windows_console(self):
        from tests.test_python_mapper_parity import PythonMapperParityTests, engine_python_files
        project = PythonMapperParityTests().project([{'target': HEART, 'source': '${input.text}'}])
        project['tasks'][0]['activities'][1]['config']['testCases'] = [
            {'id': 'case', 'name': FAMILY, 'input': {'text': MIXED}, 'expected': {HEART: MIXED}}]
        environment = {**os.environ, 'PYTHONIOENCODING': 'cp1252', 'PYTHONUTF8': '0'}
        with tempfile.TemporaryDirectory() as folder:
            for name, data in engine_python_files(project, {'local': []}).items():
                path = Path(folder) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            run = subprocess.run([sys.executable, '-B', 'run_tests.py'], cwd=folder, capture_output=True, timeout=60, env=environment)
            self.assertEqual(run.returncode, 0, run.stderr[-1500:] + run.stdout[-1500:])
            self.assertTrue(json.loads(run.stdout.decode('utf-8'))['main/DataCompose']['passed'])
            lines = [json.dumps({'text': text}, ensure_ascii=False) for text in (MIXED, FAMILY, 'a\u2028b\u0085c')]
            run = subprocess.run([sys.executable, '-B', 'transform_jsonl.py', '--activity', 'main/DataCompose'], cwd=folder, capture_output=True, timeout=60,
                                 env=environment, input='\n'.join(lines).encode())
            self.assertEqual(run.returncode, 0, run.stderr[-1500:])
            answers = [json.loads(line)[HEART] for line in run.stdout.decode('utf-8').split('\n') if line.strip()]
            self.same(answers, [MIXED, FAMILY, 'a\u2028b\u0085c'])


class StudioTests(Exact):
    def test_project_run_debug_history_versions_and_package(self):
        from fastapi.testclient import TestClient
        from app import execution_history, main, store
        task = {'id': 'main', 'name': 'Orders ' + ROSE, 'kind': 'starter', 'activities': [
            {'id': 'start', 'name': 'Start ' + FAMILY, 'type': 'start'},
            {'id': 'log', 'name': 'Log', 'type': 'log', 'config': {'message': '${input.text}'}},
            {'id': 'end', 'name': 'End ' + HEART, 'type': 'end', 'config': {'inputMappings': {'result.value': '${input}'}}}],
            'transitions': [{'id': 'a', 'source': 'start', 'target': 'log', 'label': SMILE}, {'id': 'b', 'source': 'log', 'target': 'end'}]}
        project = {'id': 'characters', 'name': 'Project ' + ROSE + FAMILY, 'description': MIXED, 'active_task_id': 'main', 'tasks': [task],
                   'properties': {'local': [{'key': 'greeting', 'value': MIXED, 'data_type': 'string'}]}}
        payload = {**DOCUMENT, 'text': MIXED, 'half': 'a\ud83db', 'controls': '\x00\x01\u2028\u0085\ufeff\uffff'}

        def ok(response):
            self.assertLess(response.status_code, 300, response.text[:2000])
            return response.json()

        def post(client, url, value):  # JSON.stringify writes half of an emoji as an escape, like json.dumps
            return ok(client.post(url, content=json.dumps(value), headers={'Content-Type': 'application/json'}))
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, patch.object(store, 'DATA_DIR', Path(folder)), TestClient(main.app) as client:
            try:
                post(client, '/api/projects', project)
                saved = ok(client.get('/api/projects/characters'))
                self.same((saved['name'], saved['description'], saved['tasks'][0]['name'], saved['tasks'][0]['transitions'][0]['label']),
                          (project['name'], MIXED, task['name'], SMILE))
                self.same(saved['properties']['local'][0]['value'], MIXED)
                run = post(client, '/api/projects/characters/run', {'task_id': 'main', 'input': payload, 'retain_history_input': True})
                self.assertEqual(run['status'], 'completed', run.get('logs'))
                self.same(run['output'], {'value': payload}, 'run')
                self.assertTrue(any(MIXED in str(entry.get('message')) for entry in run['logs']), 'log message')
                session = post(client, '/api/projects/characters/debug', {'task_id': 'main', 'input': payload, 'pause_at_entry': True, 'retain_history_input': True})['sessionId']
                view = post(client, f'/api/debug/{session}/action', {'action': 'continue'})
                self.same(view['output'], {'value': payload}, 'debug')
                for summary in ok(client.get('/api/projects/characters/execution-history'))['executions']:
                    entry = ok(client.get(f"/api/projects/characters/execution-history/{summary['id']}"))
                    self.same(entry['replay']['input'], payload, 'history')
                logs = client.get('/api/projects/characters/logs')
                self.assertEqual(logs.status_code, 200, logs.text[:500])
                self.assertIn(FAMILY, logs.json() if isinstance(logs.json(), str) else json.dumps(logs.json(), ensure_ascii=False))
                exported = client.get('/api/projects/characters/json')
                self.assertEqual(exported.status_code, 200, exported.text[:500])
                self.same(json.loads(exported.content)['description'], MIXED, 'export')
                self.assertLess(client.delete('/api/projects/characters').status_code, 300)
                imported = client.post('/api/projects/import', files={'file': (ROSE + '.json', exported.content, 'application/json')})
                self.assertLess(imported.status_code, 300, imported.text[:500])
                self.same(ok(client.get('/api/projects/characters'))['description'], MIXED, 'import')
            finally:
                execution_history.close()


class XmlLimitTests(Exact):
    """XML 1.0 has no place for some control characters: a clear error or a reversible escape, never a silent loss."""
    VALUE = 'a\x01b\x0bc\ud83dd\uffff _x0041_ ' + ROSE

    def test_error_names_the_character_and_escape_is_reversible(self):
        from app.data_formats import execute_format
        source = {'order': {'note': self.VALUE}}
        with self.assertRaisesRegex(Exception, 'U\\+0001.*note|note.*U\\+0001'):
            execute_format('xml', 'render', {'rootElement': 'r', 'value': source}, None)
        option = {'invalidCharacters': 'Escape'}
        text = execute_format('xml', 'render', {'rootElement': 'r', 'value': source, **option}, None)['content']
        self.same(execute_format('xml', 'parse', option, text)['value'], source)

    def test_documents_other_systems_send_are_read(self):
        from app.data_formats import execute_format
        for document, expected in (('<a>x&#x1;y</a>', 'x\x01y'), ('<a>x\x0by</a>', 'x\x0by'), ('<a>&#55356;&#57145;</a>', ROSE),
                                   ('<a>caf\u00e9 \u20ac</a>'.encode('cp1252'), 'caf\u00e9 \u20ac')):
            self.same(execute_format('xml', 'parse', {'inputStyle': 'Binary'} if isinstance(document, bytes) else {}, document)['value'], expected)

    def test_schema_validation_counts_characters(self):
        from app.schema_validation import schema_errors
        self.assertEqual(list(schema_errors(ROSE * 3, {'type': 'string', 'maxLength': 3})), [])
        self.assertTrue(list(schema_errors(ROSE * 4, {'type': 'string', 'maxLength': 3})))
        xsd = etree.XMLSchema(etree.XML('<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:element name="a"><xs:simpleType>'
                                        '<xs:restriction base="xs:string"><xs:maxLength value="3"/></xs:restriction></xs:simpleType></xs:element></xs:schema>'))
        self.assertTrue(xsd.validate(etree.XML('<a>' + ROSE * 3 + '</a>')))


class ReceivedTextTests(Exact):
    def test_declared_undeclared_and_wrong_bytes(self):
        from app.text_safety import decode_received, split_lines, text_bytes, utf8_bytes
        self.same(decode_received(MIXED.encode()), MIXED)
        self.same(decode_received(MIXED.encode('utf-16')), MIXED)
        self.same(decode_received('\u20ac\u201cx\u201d'.encode('cp1252')), '\u20ac\u201cx\u201d')
        self.same(split_lines('a\u2028b\u0085c\x0bd\r\ne'), ['a\u2028b\u0085c\x0bd', 'e'])
        self.same(text_bytes('<a>' + ROSE + '</a>', 'application/xml; charset=iso-8859-1'), b'<a>&#127801;</a>')
        with self.assertRaisesRegex(ValueError, 'U\\+D83D.*position 2'):
            utf8_bytes('ab\ud83d')


if __name__ == '__main__':
    unittest.main()
