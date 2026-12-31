"""HL7 v2 receiver over MLLP: the MLLP Receive starter and MLLP Reply.

One listening socket per starter accepts any number of senders. A sender keeps
its connection open and waits for the acknowledgement before its next message,
so each connection has at most one message in work and keeps its order.

The acknowledgement tells the truth about the flow: AA (or CA) once the job has
succeeded, AE (or CE) when it failed, AR (or CR) for a message that never became
a job. When the runtime stops in the middle of a job the connection is closed
without an answer, which makes the sender deliver the message again.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import socket
import ssl
import threading
import time
from collections import deque

from .hl7 import (ACCEPT_CODES, ACK_CODES, ERROR_CODES, HL7Fault, MAX_BYTES, MLLP_START, _bool, _decode, _frame, _number,
                  ack, parse)
from .retry_policy import keep_alive

LOG = logging.getLogger(__name__)
ACK_MODES = {'after job succeeds': 'after', '': 'after', 'on receive': 'receipt', 'by the flow': 'flow'}
HANDSHAKE_SECONDS = 10.0
FAILURE_TEXT = 'The receiving application could not process the message'


def _fault(message, fault_type='MLLP_CONFIGURATION', **extra):
    return HL7Fault(message, fault_type=fault_type, **extra)


def _networks(value):
    result = []
    for item in str(value or '').replace(';', ',').replace('\n', ',').split(','):
        if item.strip():
            try:
                result.append(ipaddress.ip_network(item.strip(), strict=False))
            except ValueError:
                raise _fault(f'Allowed senders must be IP addresses or networks such as 10.1.0.0/16, got {item.strip()[:60]!r}') from None
    return tuple(result)


def _message_types(value):
    result = []
    for item in str(value or '').replace(';', ',').replace('\n', ',').split(','):
        name = item.strip().upper().replace('_', '^')
        if name:
            kind, _, event = name.partition('^')
            result.append((kind, event.split('^')[0]))
    return tuple(result)


def settings(cfg):
    mode = ACK_MODES.get(str(cfg.get('acknowledgeMode') or '').strip().lower())
    if mode is None:
        raise _fault('Acknowledge must be After job succeeds, On receive or By the flow')
    result = {
        'host': str(cfg.get('host') or os.environ.get('MINA_DEFAULT_LISTENER_HOST') or '0.0.0.0').strip(),
        'port': _number(cfg.get('port'), 0, 'port', 'MLLP_CONFIGURATION', 1, 65535, int),
        'mode': mode,
        'types': _message_types(cfg.get('messageTypes')),
        'allowed': _networks(cfg.get('allowedClients')),
        'connections': _number(cfg.get('maxConnections'), 100, 'maxConnections', 'MLLP_CONFIGURATION', 1, 2000, int),
        'idle': _number(cfg.get('idleTimeoutSeconds'), 0.0, 'idleTimeoutSeconds', 'MLLP_CONFIGURATION', 0, 604800),
        'timeout': _number(cfg.get('timeoutSeconds'), 30.0, 'timeoutSeconds', 'MLLP_CONFIGURATION', 0.1, 3600),
        'tls': _bool(cfg.get('tls'), False),
        'certificate': str(cfg.get('certificateFile') or '').strip(), 'key': str(cfg.get('privateKeyFile') or '').strip(),
        'keyPassword': cfg.get('privateKeyPassword') or None,
        'clientCa': str(cfg.get('certificateAuthorityFile') or '').strip(),
    }
    if not result['port']:
        raise _fault('MLLP Receive needs a port, usually 2575')
    if result['tls'] and not result['certificate']:
        raise _fault('TLS needs a server certificate file (PEM)')
    return result


def _tls_context(options):
    if not options['tls']:
        return None
    try:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        # A callable that never prompts: without it an encrypted key would ask for its password on the console.
        context.load_cert_chain(options['certificate'], options['key'] or None, lambda: options['keyPassword'] or '')
        if options['clientCa']:
            context.load_verify_locations(options['clientCa'])
            context.verify_mode = ssl.CERT_REQUIRED
        return context
    except (OSError, ssl.SSLError, ValueError) as exc:
        raise _fault(f'The TLS certificate or key cannot be used: {exc}') from None


def _reply_code(header, code):
    """The code to answer with, or None when the sender asked for no answer (MSH-15 and MSH-16)."""
    accept, application = header.get('MSH-15', '').strip().upper(), header.get('MSH-16', '').strip().upper()
    if not accept and not application:
        return code
    good = code in ACCEPT_CODES

    def wanted(condition):
        return condition == 'AL' or condition == 'SU' and good or condition == 'ER' and not good
    if wanted(application):
        return 'A' + code[1]
    return 'C' + code[1] if wanted(accept) else None


def _rejection(text, code, error_code, reason):
    try:
        return ack({'ackCode': code, 'errorCode': error_code, 'ackText': reason}, text)['message']
    except HL7Fault:  # not even the header can be read: answer in the default notation
        stamp = time.strftime('%Y%m%d%H%M%S')
        clean = ''.join(char if char not in '|^~\\&\r\n' else ' ' for char in reason)
        return (f'MSH|^~\\&|||||{stamp}||ACK|NAK{time.time_ns()}|P|2.5\rMSA|{code}||{clean}\r'
                f'ERR|||{error_code}^{ERROR_CODES.get(error_code, "Application error")}^HL70357|E\r')


class _Delivery:
    """One received message until its acknowledgement is written."""

    def __init__(self, server, connection, text, parsed):
        self.server, self.connection, self.text, self.parsed = server, connection, text, parsed
        self.settled = threading.Event()
        self._lock = threading.Lock()

    def _finish(self, action):
        with self._lock:
            if self.settled.is_set():
                return
            try:
                action()
            finally:
                self.settled.set()

    def answer(self, code, reason=''):
        code = _reply_code(self.parsed['values'], code)
        if code is None:
            return self._finish(lambda: None)
        config = {'ackCode': code, 'ackText': reason} if reason else {'ackCode': code}
        self.send(ack(config, self.text)['message'])

    def send(self, message):
        self._finish(lambda: self.connection.write(message))

    def drop(self):
        """No answer and a closed connection: the sender delivers the message again."""
        self._finish(self.connection.close)


class _Connection:
    def __init__(self, server, sock, peer):
        self.server, self.sock, self.peer = server, sock, peer
        self.buffer = bytearray()
        self.closed = False

    def close(self):
        self.closed = True
        for action in (lambda: self.sock.shutdown(socket.SHUT_RDWR), self.sock.close):
            try:
                action()
            except OSError:
                pass

    def write(self, message):
        if self.closed:
            raise _fault(f'The sender {self.peer} closed the connection before the acknowledgement was sent; '
                         'it will probably deliver the message again', 'MLLP_CONNECTION')
        try:
            self.sock.settimeout(self.server.options['timeout'])
            self.sock.sendall(_frame(message))
        except OSError as exc:
            self.close()
            raise _fault(f'The acknowledgement could not be sent to {self.peer}: {exc}', 'MLLP_CONNECTION') from None

    def read(self):
        """The next message, or None when the sender is done."""
        options, deadline = self.server.options, None
        while True:
            if not self.buffer.startswith(MLLP_START):
                # Some senders put line ends between frames.
                self.buffer[:] = self.buffer.lstrip(b' \t\r\n')
                if self.buffer and not self.buffer.startswith(MLLP_START):
                    raise _fault('data does not start with the MLLP start block (0x0B)', 'MLLP_PROTOCOL')
            if self.buffer:
                end = self.buffer.find(b'\x1c', 1)
                if end >= 0 and end + 1 < len(self.buffer):
                    if self.buffer[end + 1] != 0x0D:
                        raise _fault('the MLLP end block (0x1C) is not followed by a carriage return', 'MLLP_PROTOCOL')
                    message = bytes(self.buffer[1:end])
                    del self.buffer[:end + 2]
                    return message
                if len(self.buffer) > MAX_BYTES:
                    raise _fault(f'the message is larger than {MAX_BYTES // (1024 * 1024)} MB', 'MLLP_PROTOCOL')
                deadline = deadline or time.monotonic() + options['timeout']
            remaining = deadline - time.monotonic() if deadline else options['idle'] or None
            if remaining is not None and remaining <= 0:
                raise _fault(f'the message was not complete within {options["timeout"]:g} seconds', 'MLLP_PROTOCOL')
            self.sock.settimeout(remaining)
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                if deadline:
                    continue
                return None  # idle limit
            if not chunk:
                if self.buffer:
                    raise _fault('the connection closed in the middle of a message', 'MLLP_PROTOCOL')
                return None
            self.buffer += chunk


class Server:
    def __init__(self, options, owner):
        self.options, self.owner, self.users = options, owner, 0
        self.closed = False
        self._lock = threading.Lock()
        self._waiting, self._waiters, self._notes = deque(), set(), deque(maxlen=50)
        self._connections = set()
        self._context = _tls_context(options)
        host, port = options['host'], options['port']
        try:
            family, _, _, _, address = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE)[0]
            self._socket = socket.socket(family, socket.SOCK_STREAM)
        except OSError as exc:
            raise _fault(f'MLLP Receive cannot listen on {host}:{port}: {exc}', 'MLLP_CONNECTION') from None
        try:
            # Windows would let a second program share the port and take messages.
            self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE if os.name == 'nt' else socket.SO_REUSEADDR, 1)
            self._socket.bind(address)
            self._socket.listen(128)
            self._socket.settimeout(.25)  # a blocked accept would not notice close() on Linux
        except OSError as exc:
            self._socket.close()
            raise _fault(f'MLLP Receive cannot listen on {host}:{port}: {exc}. '
                         'Check that no other program uses the port.', 'MLLP_CONNECTION') from None
        self._thread = threading.Thread(target=self._accept, name=f'mina-mllp-{port}', daemon=True)
        self._thread.start()

    def note(self, message, level='WARNING'):
        LOG.warning('MLLP port %s: %s', self.options['port'], message)
        with self._lock:
            self._notes.append({'connector': 'MLLP', 'level': level, 'message': message})
        self._wake()

    def notes(self):
        with self._lock:
            result = list(self._notes)
            self._notes.clear()
        return result

    def take(self):
        with self._lock:
            while self._waiting:
                delivery = self._waiting.popleft()
                if not delivery.settled.is_set() and not delivery.connection.closed:
                    return delivery
        return None

    def add_waiter(self, wake):
        with self._lock:
            self._waiters.add(wake)

    def remove_waiter(self, wake):
        with self._lock:
            self._waiters.discard(wake)

    def _wake(self):
        with self._lock:
            waiters = list(self._waiters)
        for wake in waiters:
            wake()

    def _accept(self):
        while not self.closed:
            try:
                sock, address = self._socket.accept()
            except socket.timeout:
                continue
            except OSError:
                if self.closed:
                    return
                time.sleep(.1)  # for example too many open files
                continue
            peer = f'{address[0]}:{address[1]}'
            connection = _Connection(self, sock, peer)
            with self._lock:
                full = len(self._connections) >= self.options['connections']
                if not full and not self.closed:
                    self._connections.add(connection)
            if self.closed:
                connection.close()
                return
            if full:
                connection.close()
                self.note(f'{peer} was refused: {self.options["connections"]} senders are already connected')
                continue
            threading.Thread(target=self._serve, args=(connection, address[0]), name=f'mina-mllp-{peer}', daemon=True).start()

    def _serve(self, connection, address):
        try:
            if self.options['allowed']:
                source = ipaddress.ip_address(address.split('%')[0])
                source = getattr(source, 'ipv4_mapped', None) or source
                if not any(source in network for network in self.options['allowed']):
                    self.note(f'{connection.peer} was refused: it is not in Allowed senders')
                    return
            # A sender that vanished must free its place: it connects again, and the number of senders is limited.
            keep_alive(connection.sock)
            if self._context:
                connection.sock.settimeout(HANDSHAKE_SECONDS)
                try:
                    connection.sock = self._context.wrap_socket(connection.sock, server_side=True)
                except (OSError, ValueError) as exc:
                    self.note(f'TLS with {connection.peer} failed: {exc}')
                    return
            while not self.closed and not connection.closed:
                data = connection.read()
                if data is None:
                    return
                self._admit(connection, data)
        except HL7Fault as exc:
            if not self.closed and not connection.closed:
                self.note(f'{connection.peer} was disconnected: {exc}')
        except OSError:
            pass  # the sender went away between messages
        except Exception:
            LOG.exception('MLLP connection %s failed', connection.peer)
        finally:
            connection.close()
            with self._lock:
                self._connections.discard(connection)

    def _admit(self, connection, data):
        text = _decode(data)
        try:
            parsed = parse(text, decode=False)
            problem = self._unsupported(parsed)
        except HL7Fault as exc:
            parsed, problem = None, ('100', str(exc))
        if problem:
            code = _reply_code(parsed['values'], 'AR') if parsed else 'AR'
            self.note(f'{connection.peer}: message {(parsed or {}).get("controlId") or "without control id"} was rejected: {problem[1]}')
            if code:
                connection.write(_rejection(text, code, problem[0], problem[1]))
            return
        delivery = _Delivery(self, connection, text, parsed)
        with self._lock:
            if self.closed:
                return
            self._waiting.append(delivery)
        self._wake()
        while not delivery.settled.wait(1):
            if self.closed:
                return

    def _unsupported(self, parsed):
        if not self.options['types']:
            return None
        kind, event = parsed['messageType'].upper(), parsed['triggerEvent'].upper()
        accepted = [item for item in self.options['types'] if item[0] == kind]
        if not accepted:
            return '200', f'Message type {kind or "(empty)"} is not accepted here'
        if not any(item[1] in ('', '*', event) for item in accepted):
            return '201', f'Event {kind}^{event} is not accepted here'
        return None

    def close(self):
        with self._lock:
            if self.closed:
                return
            self.closed = True
            connections = list(self._connections)
        try:
            self._socket.close()
        except OSError:
            pass
        for connection in connections:
            connection.close()
        self._wake()
        self._thread.join(2)


_servers: dict[tuple, Server] = {}
_servers_lock = threading.Lock()


class Handle:
    """One worker's use of the listening socket; the last one to close it stops the server."""

    def __init__(self, server, key):
        self.server, self._key, self._open = server, key, True

    @property
    def closed(self):
        return not self._open or self.server.closed

    def close(self):
        with _servers_lock:
            if not self._open:
                return
            self._open = False
            self.server.users -= 1
            last = self.server.users <= 0
            if last and _servers.get(self._key) is self.server:
                _servers.pop(self._key)
        if last:
            self.server.close()


def acquire(options, owner):
    key = (options['host'], options['port'])
    with _servers_lock:
        server = _servers.get(key)
        if server is not None and (server.closed or server.owner != owner or server.options != options):
            if not server.closed:
                raise _fault(f'Port {options["port"]} is already used by another MLLP Receive starter', 'MLLP_CONNECTION')
            server = None
        if server is None:
            server = _servers[key] = Server(options, owner)
        server.users += 1
        return Handle(server, key)


async def _next(server, seconds):
    """The next message, or None after `seconds` or when there is something to report."""
    loop, ready = asyncio.get_running_loop(), asyncio.Event()

    def wake():
        try:
            loop.call_soon_threadsafe(ready.set)
        except RuntimeError:
            pass  # the loop has ended
    server.add_waiter(wake)
    try:
        deadline = loop.time() + seconds
        while True:
            ready.clear()
            delivery = server.take()
            if delivery is not None:
                return delivery
            remaining = deadline - loop.time()
            if remaining <= 0 or server.closed or server._notes:
                return None
            try:
                await asyncio.wait_for(ready.wait(), remaining)
            except asyncio.TimeoutError:
                return None
    finally:
        server.remove_waiter(wake)


async def receive(runtime, cfg, ctx, activity_id=None):
    options = settings(cfg)
    metadata = ctx.get('context') or {}
    owner = (getattr(ctx.get('project'), 'id', '') or 'standalone', metadata.get('debugSessionId'), metadata.get('taskId'),
             activity_id)
    listening = bool(ctx.get('_listenerLoop'))
    if listening:
        handle = runtime._listener_client(ctx, 'mllp', options, lambda: acquire(options, owner))
    else:
        handle = acquire(options, owner)  # a single test of the activity
    delivery = None
    try:
        delivery = await _next(handle.server, 5.0 if listening else options['timeout'])
        if delivery is None:
            notes = handle.server.notes()
            return {'received': False, **({'jcoDiagnostics': notes} if notes else {})}
    finally:
        if delivery is None and not listening:
            await asyncio.shield(asyncio.to_thread(handle.close))

    # No await between taking the message and registering it: a stop cannot lose it.
    parsed, pending = delivery.parsed, {}

    async def settle(action, *args):
        try:
            await asyncio.to_thread(action, *args)
        finally:
            if not listening:
                await asyncio.to_thread(handle.close)

    async def release():
        if pending.get('jobEnded'):
            await settle(delivery.answer, 'AE', FAILURE_TEXT)
        else:
            await settle(delivery.drop)
    token = runtime.register_acknowledgement('mllp', parsed['controlId'], lambda: settle(delivery.answer, 'AA'), release)
    pending = runtime.acknowledgements[token]
    pending.update(workflowManaged=True, autoConfirm=options['mode'] == 'after', original=delivery.text,
                   mllpReply=lambda message: settle(delivery.send, message))
    result = {'received': True, 'message': delivery.text,
              **{key: parsed[key] for key in ('messageType', 'triggerEvent', 'messageStructure', 'controlId', 'processingId', 'version',
                                              'sendingApplication', 'sendingFacility', 'receivingApplication', 'receivingFacility',
                                              'timestamp', 'values')},
              'remoteAddress': delivery.connection.peer, 'ackId': token}
    if options['mode'] == 'receipt':
        await runtime.confirm_messages(token)
        result['ackId'] = None
    return result


async def reply(runtime, cfg, ctx):
    token = str(cfg.get('ackId') or '')
    if not token:
        open_tokens = [item for item in ctx.get('_deliveryScope') or ()
                       if (runtime.acknowledgements.get(item) or {}).get('mllpReply')]
        token = open_tokens[0] if len(open_tokens) == 1 else ''
    pending = runtime.acknowledgements.get(token) or {}
    if not pending.get('mllpReply'):
        raise _fault('No received HL7 message waits for a reply. Use MLLP Reply once, in a task that MLLP Receive started, '
                     'and set its Acknowledge option to By the flow or After job succeeds.', 'MLLP_REPLY')
    message = cfg.get('message')
    if message not in (None, ''):
        checked = parse(message, decode=False)
        code, message = checked['values'].get('MSA-1', ''), message if isinstance(message, str) else _decode(bytes(message))
        if code not in ACK_CODES:
            raise _fault('The reply message needs an MSA segment with an acknowledgement code such as AA', 'MLLP_REPLY')
        control_id = checked['controlId']
    else:
        built = ack({key: cfg.get(key) for key in ('ackCode', 'ackText', 'errorCode', 'errorSegment', 'errorField')},
                    pending['original'])
        code, message, control_id = built['ackCode'], built['message'], built['controlId']
    pending = runtime.take_acknowledgement(token) or {}
    if not pending:
        raise _fault('The received HL7 message was already answered', 'MLLP_REPLY')
    await pending['mllpReply'](message)
    return {'replied': True, 'ackCode': code, 'controlId': control_id, 'message': message}
