"""Servers that can disappear, and a TCP proxy that can cut, reset or silence a connection."""
import ctypes
import glob
import os
import socket
import socketserver
import struct
import threading
import time
from collections import deque
from pathlib import Path


class Proxy:
    """Forwards to a local port. `cut`: reset every connection. `down`/`up`: refuse and accept again.
    `freeze`: keep the connections open but pass nothing on, as a firewall that forgot them does."""

    def __init__(self, target):
        self.target, self.pairs, self.lock = target, [], threading.Lock()
        self.accepted, self.frozen, self.server = 0, False, None
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            self.port = probe.getsockname()[1]
        self.up()

    def up(self):
        self.frozen = False
        if self.server is None:
            server = socket.socket()
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind(('127.0.0.1', self.port))
            server.listen(128)
            self.server = server
            threading.Thread(target=self._accept, args=(server,), daemon=True).start()

    def down(self):
        server, self.server = self.server, None
        if server:
            try:
                server.shutdown(socket.SHUT_RDWR)  # Linux: a thread in accept() would keep it open
            except OSError:
                pass
            server.close()
        self.cut()

    def cut(self):
        with self.lock:
            pairs, self.pairs = self.pairs, []
        for pair in pairs:
            for sock in pair:
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('hh' if os.name == 'nt' else 'ii', 1, 0))  # RST
                    if os.name != 'nt':
                        sock.shutdown(socket.SHUT_RD)  # Linux: a thread in recv() would keep it open
                except OSError:
                    pass
                sock.close()

    def freeze(self):
        """Existing connections stay silent for ever; new ones work."""
        with self.lock:
            pairs, self.pairs = self.pairs, []
        for pair in pairs:
            pair.append(None)
        self.silent = getattr(self, 'silent', []) + pairs

    def _accept(self, server):
        while True:
            try:
                client, _ = server.accept()
            except OSError:
                return
            try:
                upstream = socket.create_connection(('127.0.0.1', self.target), timeout=5)
                upstream.settimeout(None)
            except OSError:
                client.close()
                continue
            pair = [client, upstream]
            with self.lock:
                self.accepted += 1
                self.pairs = [item for item in self.pairs if item[0].fileno() >= 0] + [pair]
            for source, target in ((client, upstream), (upstream, client)):
                threading.Thread(target=self._pump, args=(pair, source, target), daemon=True).start()

    @staticmethod
    def _pump(pair, source, target):
        try:
            while data := source.recv(65536):
                if len(pair) > 2:
                    continue  # frozen: swallow it and answer nothing
                target.sendall(data)
        except OSError:
            pass
        if len(pair) > 2:
            return
        for sock in (source, target):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()

    def close(self):
        self.down()
        for pair in getattr(self, 'silent', []):
            for sock in pair[:2]:
                sock.close()


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = allow_reuse_address = True

    def __init__(self, handler):
        super().__init__(('127.0.0.1', 0), handler)
        self.port = self.server_address[1]
        threading.Thread(target=self.serve_forever, kwargs={'poll_interval': .05}, daemon=True).start()

    def handle_error(self, request, client_address):
        pass

    def stop(self):
        self.shutdown()
        self.server_close()


def redis_server():
    """PING, GET, SET NX/PX, DEL, INCR and AUTH. `lose_reply`: run the next command, then drop the connection."""
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            server = self.server
            while line := self.rfile.readline():
                command = []
                for _ in range(int(line[1:])):
                    size = int(self.rfile.readline()[1:])
                    command.append(self.rfile.read(size + 2)[:-2])
                name = command[0].upper()
                server.commands.append(name)
                if name == b'GET':
                    value = server.data.get(command[1])
                    reply = b'$-1\r\n' if value is None else b'$%d\r\n%s\r\n' % (len(value), value)
                elif name == b'SET':
                    if b'NX' in [part.upper() for part in command] and command[1] in server.data:
                        reply = b'$-1\r\n'
                    else:
                        server.data[command[1]] = command[2]
                        reply = b'+OK\r\n'
                elif name == b'INCR':
                    server.data[command[1]] = b'%d' % (int(server.data.get(command[1], b'0')) + 1)
                    reply = b':%s\r\n' % server.data[command[1]]
                else:
                    reply = b'+PONG\r\n' if name == b'PING' else b'+OK\r\n'
                if server.lose_reply == name:
                    server.lose_reply = None
                    return
                self.wfile.write(reply)
    server = Server(Handler)
    server.data, server.commands, server.lose_reply = {}, [], None
    return server


def rabbit_server():
    """AMQP 0-9-1 with one queue: basic.get, ack and nack; unsettled messages return when a connection ends."""
    from pika import frame, spec

    class Handler(socketserver.BaseRequestHandler):
        def send(self, channel, method):
            self.request.sendall(frame.Method(channel, method).marshal())

        def handle(self):
            server, buffer, header, open_tags, tag = self.server, b'', True, {}, 0
            try:
                while True:
                    try:
                        data = self.request.recv(65536)
                    except OSError:
                        return
                    if not data:
                        return
                    buffer += data
                    if header:
                        buffer, header = buffer[8:], False
                        self.send(0, spec.Connection.Start(server_properties={}, mechanisms='PLAIN', locales='en_US'))
                    while buffer:
                        used, item = frame.decode_frame(buffer)
                        if item is None:
                            break
                        buffer = buffer[used:]
                        method, channel = getattr(item, 'method', None), item.channel_number
                        if isinstance(item, frame.Heartbeat):
                            server.heartbeats += 1
                            self.request.sendall(frame.Heartbeat().marshal())
                        elif isinstance(method, spec.Connection.StartOk):
                            self.send(0, spec.Connection.Tune(channel_max=100, frame_max=131072, heartbeat=60))
                        elif isinstance(method, spec.Connection.Open):
                            server.connections += 1
                            self.send(0, spec.Connection.OpenOk())
                        elif isinstance(method, spec.Connection.Close):
                            self.send(0, spec.Connection.CloseOk())
                            return
                        elif isinstance(method, spec.Channel.Open):
                            self.send(channel, spec.Channel.OpenOk())
                        elif isinstance(method, spec.Channel.Close):
                            self.send(channel, spec.Channel.CloseOk())
                        elif isinstance(method, spec.Basic.Get):
                            try:
                                body = server.queue.popleft()
                            except IndexError:
                                self.send(channel, spec.Basic.GetEmpty())
                                continue
                            tag += 1
                            if not method.no_ack:
                                open_tags[tag] = body
                            self.send(channel, spec.Basic.GetOk(tag, False, '', 'q', 0))
                            self.request.sendall(frame.Header(channel, len(body), spec.BasicProperties(message_id=body.decode())).marshal()
                                                 + frame.Body(channel, body).marshal())
                        elif isinstance(method, spec.Basic.Ack):
                            server.acknowledged.append(open_tags.pop(method.delivery_tag))
                        elif isinstance(method, spec.Basic.Nack):
                            server.queue.appendleft(open_tags.pop(method.delivery_tag))
            except OSError:
                pass
            finally:
                server.queue.extendleft(reversed(list(open_tags.values())))
    server = Server(Handler)
    server.queue, server.acknowledged, server.connections, server.heartbeats = deque(), [], 0, 0
    return server


class KafkaCluster:
    """The mock brokers inside librdkafka, driven through its C interface: real client, real protocol."""

    def __init__(self, brokers=2, topic='orders', partitions=2):
        import confluent_kafka
        root = Path(confluent_kafka.__file__).parent
        names = [name for folder in (root.parent / 'confluent_kafka.libs', root) for pattern in ('librdkafka*.dll', 'librdkafka*.so*')
                 for name in glob.glob(str(folder / pattern))]
        if not names:
            raise RuntimeError('librdkafka is not part of this confluent-kafka package')
        self.lib = ctypes.CDLL(names[0])
        for name, result, arguments in (
                ('rd_kafka_conf_new', ctypes.c_void_p, []),
                ('rd_kafka_new', ctypes.c_void_p, [ctypes.c_int, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]),
                ('rd_kafka_mock_cluster_new', ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_int]),
                ('rd_kafka_mock_cluster_bootstraps', ctypes.c_char_p, [ctypes.c_void_p]),
                ('rd_kafka_mock_topic_create', ctypes.c_int, [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_int]),
                ('rd_kafka_mock_broker_set_down', ctypes.c_int, [ctypes.c_void_p, ctypes.c_int32]),
                ('rd_kafka_mock_broker_set_up', ctypes.c_int, [ctypes.c_void_p, ctypes.c_int32]),
                ('rd_kafka_mock_partition_set_leader', ctypes.c_int, [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int32, ctypes.c_int32]),
                ('rd_kafka_mock_push_request_errors_array', None, [ctypes.c_void_p, ctypes.c_int16, ctypes.c_size_t, ctypes.POINTER(ctypes.c_int)]),
                ('rd_kafka_mock_cluster_destroy', None, [ctypes.c_void_p]),
                ('rd_kafka_destroy', None, [ctypes.c_void_p])):
            function = getattr(self.lib, name)
            function.restype, function.argtypes = result, arguments
        error = ctypes.create_string_buffer(512)
        self.handle = self.lib.rd_kafka_new(0, self.lib.rd_kafka_conf_new(), error, 512)
        self.cluster = self.lib.rd_kafka_mock_cluster_new(self.handle, brokers)
        self.brokers, self.topic = range(1, brokers + 1), topic
        self.lib.rd_kafka_mock_topic_create(self.cluster, topic.encode(), partitions, min(2, brokers))
        self.servers = self.lib.rd_kafka_mock_cluster_bootstraps(self.cluster).decode()

    def down(self):
        for broker in self.brokers:
            self.lib.rd_kafka_mock_broker_set_down(self.cluster, broker)

    def up(self):
        for broker in self.brokers:
            self.lib.rd_kafka_mock_broker_set_up(self.cluster, broker)

    def leader(self, partition, broker):
        self.lib.rd_kafka_mock_partition_set_leader(self.cluster, self.topic.encode(), partition, broker)

    def fail_requests(self, api, *errors):
        self.lib.rd_kafka_mock_push_request_errors_array(self.cluster, api, len(errors), (ctypes.c_int * len(errors))(*errors))

    def close(self):
        self.lib.rd_kafka_mock_cluster_destroy(self.cluster)
        self.lib.rd_kafka_destroy(self.handle)


def pubsub_server(port=0):
    """google.pubsub.v1.Subscriber with one subscription; unacknowledged messages return after `lease` seconds."""
    import grpc
    from concurrent.futures import ThreadPoolExecutor
    from google.protobuf import empty_pb2
    from google.pubsub_v1.types import AcknowledgeRequest, ModifyAckDeadlineRequest, PubsubMessage, PullRequest, PullResponse, ReceivedMessage

    class State:
        queue, leased, acknowledged, lock, lease = deque(), {}, [], threading.Lock(), 3.0
    state = State()
    state.queue, state.leased, state.acknowledged, sequence = deque(), {}, [], iter(range(10 ** 9))

    def pull(request, context):
        while context.is_active() and context.time_remaining() > .1:
            with state.lock:
                for key, (body, until) in list(state.leased.items()):
                    if until < time.monotonic():
                        del state.leased[key]
                        state.queue.append(body)
                if state.queue:
                    body, key = state.queue.popleft(), f'ack-{next(sequence)}'
                    state.leased[key] = (body, time.monotonic() + state.lease)
                    return PullResponse(received_messages=[ReceivedMessage(ack_id=key, message=PubsubMessage(data=body, message_id=body.decode()))])
            time.sleep(.02)
        context.abort(grpc.StatusCode.DEADLINE_EXCEEDED, 'nothing')

    def acknowledge(request, _context):
        with state.lock:
            for key in request.ack_ids:
                if key in state.leased:
                    state.acknowledged.append(state.leased.pop(key)[0])
        return empty_pb2.Empty()

    def modify(request, _context):
        with state.lock:
            for key in request.ack_ids:
                if key in state.leased:
                    body, _ = state.leased.pop(key)
                    if request.ack_deadline_seconds:
                        state.leased[key] = (body, time.monotonic() + state.lease)
                    else:
                        state.queue.appendleft(body)
        return empty_pb2.Empty()

    def handler(function, request, response):
        return grpc.unary_unary_rpc_method_handler(function, request.deserialize, response)
    server = grpc.server(ThreadPoolExecutor(32))
    empty = empty_pb2.Empty.SerializeToString
    server.add_generic_rpc_handlers((grpc.method_handlers_generic_handler('google.pubsub.v1.Subscriber', {
        'Pull': handler(pull, PullRequest, PullResponse.serialize), 'Acknowledge': handler(acknowledge, AcknowledgeRequest, empty),
        'ModifyAckDeadline': handler(modify, ModifyAckDeadlineRequest, empty)}),))
    state.port = server.add_insecure_port(f'127.0.0.1:{port}')
    server.start()
    state.stop = lambda: server.stop(0)
    return state


def postgres_server():
    """Just enough of the PostgreSQL protocol for a sign-in and for simple statements."""
    class Handler(socketserver.BaseRequestHandler):
        def read(self, count):
            data = b''
            while len(data) < count:
                chunk = self.request.recv(count - len(data))
                if not chunk:
                    raise ConnectionError
                data += chunk
            return data

        def handle(self):
            try:
                while True:
                    size, code = struct.unpack('!II', self.read(8))
                    self.read(size - 8)
                    if code == 196608:
                        break
                    self.request.sendall(b'N')
                ready = b'Z\0\0\0\x05I'
                self.request.sendall(b'R\0\0\0\x08\0\0\0\0' + b''.join(
                    b'S' + struct.pack('!I', len(text) + 4) + text for text in (b'client_encoding\0UTF8\0', b'server_version\x0016.0\0')) + ready)
                while True:
                    kind, size = self.read(1), struct.unpack('!I', self.read(4))[0]
                    text = self.read(size - 4)
                    if kind == b'X':
                        return
                    self.server.queries.append(text)
                    self.request.sendall((b'I\0\0\0\x04' if text == b'\0' else b'C\0\0\0\x08SET\0') + ready)
            except OSError:
                pass
    server = Server(Handler)
    server.queries = []
    return server


JMS_PROVIDER = '''
package fixture;
import java.nio.file.*;
import java.util.*;

/** A broker in a folder: queue/*.msg are messages, `down` refuses connections, a new text in `epoch` drops all of them.
 * With the file `silent` the loss is not reported to the client, as after a power failure of the broker. */
public class FolderJms {
    static Path root;
    public FolderJms(String url) { root = Path.of(url); }
    static String epoch() { try { return Files.readString(root.resolve("epoch")); } catch (Exception e) { return ""; } }
    public interface ExceptionListener { void onException(Exception error); }
    public Connection createConnection() throws Exception {
        if (Files.exists(root.resolve("hang"))) Thread.sleep(3600000);
        if (Files.exists(root.resolve("down"))) throw new java.net.ConnectException("the broker is down");
        if (Files.exists(root.resolve("refuse"))) throw new IllegalStateException("Authentication failed: invalid password");
        return new Connection();
    }
    public static class Connection {
        final String epoch = epoch();
        volatile ExceptionListener listener;
        boolean lost() { return !epoch.equals(epoch()); }
        public void setExceptionListener(ExceptionListener value) { listener = value; }
        public void start() {
            Thread watch = new Thread(() -> {
                try {
                    while (!lost()) Thread.sleep(20);
                    if (!Files.exists(root.resolve("silent")) && listener != null) listener.onException(new Exception("broker connection reset"));
                } catch (InterruptedException stopped) { }
            });
            watch.setDaemon(true); watch.start();
        }
        public Session createSession(boolean transacted, int mode) { return new Session(this); }
        public void close() {}
    }
    public static class Temporary { public void delete() {} }
    public static class Session {
        final Connection connection; final List<Path> delivered = new ArrayList<>();
        Session(Connection connection) { this.connection = connection; }
        void check() throws Exception {
            if (!connection.lost()) return;
            if (Files.exists(root.resolve("silent"))) Thread.sleep(3600000);
            throw new Exception("the connection is closed");
        }
        public Object createQueue(String name) { return name; }
        public Temporary createTemporaryQueue() throws Exception { check(); return new Temporary(); }
        public Consumer createConsumer(Object destination) { return new Consumer(this); }
        public Producer createProducer(Object destination) { return new Producer(this); }
        public Message createTextMessage(String text) { return new Message(this, null, text); }
        public void recover() { delivered.clear(); }
        public void close() {}
    }
    public static class Consumer {
        final Session session;
        Consumer(Session session) { this.session = session; }
        public Message receive(long timeout) throws Exception {
            long end = System.currentTimeMillis() + timeout;
            while (System.currentTimeMillis() < end) {
                if (!session.connection.lost()) try (var files = Files.list(root.resolve("queue"))) {
                    for (Path path : files.sorted().toList()) if (path.toString().endsWith(".msg") && !session.delivered.contains(path)) {
                        session.delivered.add(path);
                        return new Message(session, path, Files.readString(path));
                    }
                }
                Thread.sleep(10);
            }
            return null;
        }
        public Message receiveNoWait() throws Exception { return null; }
        public void close() {}
    }
    public static class Producer {
        final Session session;
        Producer(Session session) { this.session = session; }
        public void setDeliveryMode(int value) {}
        public void setPriority(int value) {}
        public void setTimeToLive(long value) {}
        public void send(Message message) throws Exception {
            session.check();
            Files.writeString(root.resolve("sent"), message.text + "\\n", StandardOpenOption.CREATE, StandardOpenOption.APPEND);
        }
        public void close() {}
    }
    public static class Message {
        final Session session; final Path path; final String text;
        Message(Session session, Path path, String text) { this.session = session; this.path = path; this.text = text; }
        public String getJMSMessageID() { return "ID:" + text; }
        public Object getJMSReplyTo() { return null; }
        public String getText() { return text; }
        public Enumeration<String> getPropertyNames() { return Collections.emptyEnumeration(); }
        public void setStringProperty(String name, String value) {}
        public void acknowledge() throws Exception {
            session.check();
            for (Path done : session.delivered) Files.deleteIfExists(done);
            session.delivered.clear();
        }
    }
}
'''

# The part of the SAP JCo interface that the bridge uses, with a gateway that a file switches off.
JCO = {
    'com/sap/conn/jco/ext/DestinationDataProvider': 'public interface DestinationDataProvider {}',
    'com/sap/conn/jco/ext/ServerDataProvider': 'public interface ServerDataProvider {}',
    'com/sap/conn/jco/ext/Environment': '''public class Environment {
        public static boolean isDestinationDataProviderRegistered() { return false; }
        public static void registerDestinationDataProvider(DestinationDataProvider value) {}
        public static boolean isServerDataProviderRegistered() { return false; }
        public static void registerServerDataProvider(ServerDataProvider value) {} }''',
    'com/sap/conn/jco/JCoDestination': '''public class JCoDestination {
        static java.nio.file.Path root = java.nio.file.Path.of(System.getenv("FAKE_SAP"));
        static void use() throws Exception { if (java.nio.file.Files.deleteIfExists(root.resolve("stale"))) throw new Exception("connection closed by SAP"); }
        public void ping() throws Exception { use(); }
        public JCoDestination getRepository() { return this; }
        public JCoFunction getFunction(String name) { return new JCoFunction(); } }''',
    'com/sap/conn/jco/JCoFunction': '''public class JCoFunction {
        public Object getExportParameterList() { return null; } public Object getChangingParameterList() { return null; }
        public Object getTableParameterList() { return null; } public Object getImportParameterList() { return null; }
        public void execute(JCoDestination destination) throws Exception { JCoDestination.use();
            java.nio.file.Files.writeString(JCoDestination.root.resolve("calls"), "x", java.nio.file.StandardOpenOption.CREATE, java.nio.file.StandardOpenOption.APPEND); } }''',
    'com/sap/conn/jco/JCoDestinationManager': 'public class JCoDestinationManager { public static JCoDestination getDestination(String name) { return new JCoDestination(); } }',
    'com/sap/conn/jco/server/JCoServerFunctionHandler': 'public interface JCoServerFunctionHandler {}',
    'com/sap/conn/jco/server/JCoServerState': 'public enum JCoServerState { STARTED, ALIVE, DEAD, STOPPED }',
    'com/sap/conn/jco/server/JCoServerStateChangedListener': 'public interface JCoServerStateChangedListener { void serverStateChangeOccurred(JCoServer server, JCoServerState before, JCoServerState after); }',
    'com/sap/conn/jco/server/JCoServerExceptionListener': 'public interface JCoServerExceptionListener { void serverExceptionOccurred(JCoServer server, String connection, Object context, Exception error); }',
    'com/sap/conn/jco/server/DefaultServerHandlerFactory': '''public class DefaultServerHandlerFactory { public static class FunctionHandlerFactory extends DefaultServerHandlerFactory {
        public void registerHandler(String name, JCoServerFunctionHandler handler) {} } }''',
    'com/sap/conn/jco/server/JCoServerFactory': 'public class JCoServerFactory { public static JCoServer getServer(String name) { return new JCoServer(); } }',
    'com/sap/conn/jco/server/JCoServer': '''public class JCoServer {
        JCoServerStateChangedListener state; JCoServerExceptionListener errors;
        public void setRepository(com.sap.conn.jco.JCoDestination value) {}
        public void setCallHandlerFactory(DefaultServerHandlerFactory value) {}
        public void addServerStateChangedListener(JCoServerStateChangedListener value) { state = value; }
        public void addServerExceptionListener(JCoServerExceptionListener value) { errors = value; }
        public void start() { Thread run = new Thread(() -> { try {
            JCoServerState now = JCoServerState.STARTED; java.nio.file.Path off = java.nio.file.Path.of(System.getenv("FAKE_SAP"), "gateway-down");
            while (true) {
                JCoServerState next = java.nio.file.Files.exists(off) ? JCoServerState.DEAD : JCoServerState.ALIVE;
                if (next != now) { state.serverStateChangeOccurred(this, now, next); now = next; }
                if (now == JCoServerState.DEAD) errors.serverExceptionOccurred(this, "1", null, new Exception("Connect to SAP gateway failed"));
                Thread.sleep(20); } } catch (InterruptedException stopped) {} }); run.setDaemon(true); run.start(); } }''',
}


def write_java(folder):
    """Write the provider sources below `folder` and return their paths."""
    paths = [Path(folder, 'fixture', 'FolderJms.java')]
    paths[0].parent.mkdir(parents=True, exist_ok=True)
    paths[0].write_text(JMS_PROVIDER, encoding='utf-8')
    for name, body in JCO.items():
        path = Path(folder, name + '.java')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"package {os.path.dirname(name).replace('/', '.')};\n{body}\n", encoding='utf-8')
        paths.append(path)
    return paths
