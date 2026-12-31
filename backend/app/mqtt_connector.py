"""MQTT activities: publish and receive over a minimal MQTT 3.1.1 client.

No third-party MQTT library is used: the client speaks MQTT 3.1.1 (protocol
level 4) over blocking ``socket``/``ssl`` connections with timeouts. It is
called synchronously from a worker thread.

Faults (``MqttFault``, a ``RuntimeFault``):
  MQTT_CONFIG      invalid activity configuration
  MQTT_CONNECTION  socket/TLS failures, closed connections, CONNACK refusals
  MQTT_TIMEOUT     no CONNACK/PUBACK/SUBACK within ``timeoutSeconds``
  MQTT_PROTOCOL    malformed or unexpected packets from the broker
  MQTT_SUBSCRIBE   the broker rejected a subscription (SUBACK 0x80)

MQTT Receive acknowledges each message on receipt ("Auto"). "After job succeeds"
and "Client" keep the connection open and acknowledge when the job ends or when
Confirm Message runs (see ``receive``).

The password is never logged, returned or copied into fault messages/details.
"""
from __future__ import annotations

import asyncio
import base64
import codecs
import json
import logging
import socket
import ssl
import struct
import threading
import time
import uuid

from .faults import RuntimeFault
from .json_exact import dumps_exact
from .text_safety import decode_received, utf8_bytes

OPERATIONS = frozenset({'mqtt_publish', 'mqtt_receive'})
_STOP_CHECK_SECONDS = .25

MAX_REMAINING_LENGTH = 268_435_455
PROTOCOL_LEVEL = 4  # MQTT 3.1.1

CONNECT, CONNACK, PUBLISH, PUBACK, PUBREC, PUBREL, PUBCOMP = 1, 2, 3, 4, 5, 6, 7
SUBSCRIBE, SUBACK, UNSUBSCRIBE, UNSUBACK, PINGREQ, PINGRESP, DISCONNECT = 8, 9, 10, 11, 12, 13, 14

CONNACK_REASONS = {
    1: 'connection refused: unacceptable protocol version',
    2: 'connection refused: client identifier rejected',
    3: 'connection refused: server unavailable',
    4: 'connection refused: bad user name or password',
    5: 'connection refused: not authorized',
}


class MqttFault(RuntimeFault):
    """Typed MQTT activity fault."""


def _fault(message, fault_type, code='', details=None, cause=None):
    return MqttFault(message, fault_type=fault_type, code=code, details=details or {}, cause=cause)


def _config(message, code='INVALID_CONFIG'):
    return _fault(message, 'MQTT_CONFIG', code)


# ---------------------------------------------------------------- encoding

def encode_remaining_length(value: int) -> bytes:
    """Encode an MQTT remaining length (variable byte integer)."""
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_REMAINING_LENGTH:
        raise _fault(f'Remaining length {value!r} is outside 0..{MAX_REMAINING_LENGTH}', 'MQTT_PROTOCOL',
                     'REMAINING_LENGTH')
    out = bytearray()
    while True:
        byte = value % 128
        value //= 128
        if value:
            byte |= 0x80
        out.append(byte)
        if not value:
            return bytes(out)


def decode_remaining_length(data: bytes, offset: int = 0):
    """Decode a remaining length from ``data``; returns ``(value, bytes_consumed)``."""
    multiplier, value = 1, 0
    for index in range(4):
        if offset + index >= len(data):
            raise _fault('Truncated remaining length', 'MQTT_PROTOCOL', 'REMAINING_LENGTH')
        byte = data[offset + index]
        value += (byte & 0x7F) * multiplier
        if not byte & 0x80:
            return value, index + 1
        multiplier *= 128
    raise _fault('Malformed remaining length (more than 4 bytes)', 'MQTT_PROTOCOL', 'REMAINING_LENGTH')


def _utf8(text: str) -> bytes:
    raw = text.encode('utf-8')
    if len(raw) > 65535:
        raise _config('MQTT string field is longer than 65535 bytes')
    return struct.pack('!H', len(raw)) + raw


def _binary(raw: bytes) -> bytes:
    if len(raw) > 65535:
        raise _config('MQTT binary field is longer than 65535 bytes')
    return struct.pack('!H', len(raw)) + raw


def _packet(packet_type: int, flags: int, body: bytes) -> bytes:
    return bytes([(packet_type << 4) | flags]) + encode_remaining_length(len(body)) + body


def _read_string(body: bytes, offset: int):
    if offset + 2 > len(body):
        raise _fault('Truncated string field', 'MQTT_PROTOCOL', 'MALFORMED_PACKET')
    (length,) = struct.unpack_from('!H', body, offset)
    end = offset + 2 + length
    if end > len(body):
        raise _fault('Truncated string field', 'MQTT_PROTOCOL', 'MALFORMED_PACKET')
    try:
        return body[offset + 2:end].decode('utf-8'), end
    except UnicodeDecodeError:
        raise _fault('String field is not valid UTF-8', 'MQTT_PROTOCOL', 'MALFORMED_PACKET') from None


# ---------------------------------------------------------------- config helpers

def _flag(value, default=False, key='value'):
    if value is None or value == '':
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    text = str(value).strip().lower()
    if text in ('true', '1', 'yes', 'on'):
        return True
    if text in ('false', '0', 'no', 'off'):
        return False
    raise _config(f'{key} must be true or false')


def _number(cfg, key, default, minimum, maximum, *, integer=True):
    raw = cfg.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return default
    if isinstance(raw, bool):
        raise _config(f'{key} must be a number')
    try:
        value = float(str(raw).strip()) if isinstance(raw, str) else float(raw)
    except (TypeError, ValueError):
        raise _config(f'{key} must be a number') from None
    if integer:
        if not value.is_integer():
            raise _config(f'{key} must be a whole number')
        value = int(value)
    if not minimum <= value <= maximum:
        raise _config(f'{key} must be between {minimum} and {maximum}')
    return value


def _qos(cfg):
    qos = _number(cfg, 'qos', 0, 0, 2)
    if qos == 2:
        raise _config('QoS 2 is not supported; use 0 or 1', 'UNSUPPORTED_QOS')
    return qos


def validate_topic_name(topic) -> str:
    if not isinstance(topic, str) or not topic:
        raise _config('topic is required', 'MISSING_TOPIC')
    if '+' in topic or '#' in topic:
        raise _config('Publish topic must not contain wildcards (+ or #)', 'INVALID_TOPIC')
    if '\x00' in topic:
        raise _config('Topic must not contain NUL characters', 'INVALID_TOPIC')
    if len(topic.encode('utf-8')) > 65535:
        raise _config('Topic is longer than 65535 bytes', 'INVALID_TOPIC')
    return topic


def validate_topic_filter(topic_filter) -> str:
    if not isinstance(topic_filter, str) or not topic_filter:
        raise _config('topicFilter is required', 'MISSING_TOPIC')
    if '\x00' in topic_filter or len(topic_filter.encode('utf-8')) > 65535:
        raise _config('topicFilter is not a valid MQTT topic filter', 'INVALID_TOPIC')
    levels = topic_filter.split('/')
    for index, level in enumerate(levels):
        if '#' in level and (level != '#' or index != len(levels) - 1):
            raise _config("'#' must occupy a whole level and be the last level of topicFilter", 'INVALID_TOPIC')
        if '+' in level and level != '+':
            raise _config("'+' must occupy a whole level of topicFilter", 'INVALID_TOPIC')
    return topic_filter


def topic_matches(topic_filter: str, topic: str) -> bool:
    """MQTT topic filter matching (``$`` topics are not matched by leading wildcards)."""
    if topic.startswith('$') and topic_filter[:1] in ('+', '#'):
        return False
    f_levels, t_levels = topic_filter.split('/'), topic.split('/')
    for index, level in enumerate(f_levels):
        if level == '#':
            return True
        if index >= len(t_levels):
            return False
        if level != '+' and level != t_levels[index]:
            return False
    return len(f_levels) == len(t_levels)


def _payload_bytes(value) -> bytes:
    if value is None:
        return b''
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value)
    if isinstance(value, str):
        return utf8_bytes(value, 'The MQTT message')
    try:
        return dumps_exact(value, separators=(',', ':'), ensure_ascii=False, default=str).encode('utf-8')
    except (TypeError, ValueError) as exc:
        raise _config(f'message cannot be serialised: {exc}') from None


def _connection_settings(cfg):
    host = str(cfg.get('host') or '').strip()
    if not host:
        raise _config('host is required', 'MISSING_HOST')
    tls = _flag(cfg.get('tls'), False, 'tls')
    port = _number(cfg, 'port', 8883 if tls else 1883, 1, 65535)
    client_id = cfg.get('clientId')
    client_id = str(client_id).strip() if client_id not in (None, '') else 'mina-' + uuid.uuid4().hex[:12]
    if len(client_id.encode('utf-8')) > 65535:
        raise _config('clientId is too long')
    username = cfg.get('username')
    username = None if username in (None, '') else str(username)
    password = cfg.get('password')
    password = None if password in (None, '') else password
    if password is not None and username is None:
        raise _config('password requires username in MQTT 3.1.1', 'PASSWORD_WITHOUT_USERNAME')
    ca_file = cfg.get('caFile')
    return {
        'host': host, 'port': port, 'tls': tls,
        'tlsVerify': _flag(cfg.get('tlsVerify'), True, 'tlsVerify'),
        'caFile': str(ca_file).strip() if ca_file not in (None, '') else None,
        'clientId': client_id, 'username': username, 'password': password,
        'keepAlive': _number(cfg, 'keepAliveSeconds', 30, 0, 65535),
        'timeout': _number(cfg, 'timeoutSeconds', 30, 0.05, 3600, integer=False),
        'cleanSession': _flag(cfg.get('cleanSession'), True, 'cleanSession'),
    }


# ---------------------------------------------------------------- client

class _PacketTimeout(Exception):
    """No complete packet header arrived before the deadline."""


class MqttClient:
    def __init__(self, settings):
        self.s = settings
        self.sock = None
        self._next_id = 0
        self._buffer = bytearray()
        self.last_sent = time.monotonic()
        self.pending = []  # PUBLISH packets received while waiting for an ack
        self.pongs_due = 0  # keep-alive requests the broker has not answered yet

    @property
    def _where(self):
        return {'host': self.s['host'], 'port': self.s['port'], 'clientId': self.s['clientId']}

    def next_packet_id(self):
        self._next_id = self._next_id % 65535 + 1
        return self._next_id

    # -- transport
    def open(self):
        s = self.s
        try:
            raw = socket.create_connection((s['host'], s['port']), timeout=s['timeout'])
        except socket.timeout as exc:
            raise _fault(f"Timed out connecting to MQTT broker {s['host']}:{s['port']}", 'MQTT_TIMEOUT',
                         'CONNECT_TIMEOUT', self._where, exc) from None
        except OSError as exc:
            raise _fault(f"Cannot connect to MQTT broker {s['host']}:{s['port']}: {exc.strerror or exc}",
                         'MQTT_CONNECTION', 'CONNECT_FAILED', self._where, exc) from None
        if s['tls']:
            try:
                context = ssl.create_default_context(cafile=s['caFile'])
                if not s['tlsVerify']:
                    context.check_hostname = False
                    context.verify_mode = ssl.CERT_NONE
                raw = context.wrap_socket(raw, server_hostname=s['host'])
            except (ssl.SSLError, OSError) as exc:
                raw.close()
                raise _fault(f'TLS handshake with MQTT broker failed: {exc}', 'MQTT_CONNECTION', 'TLS_FAILED',
                             self._where, exc) from None
        self.sock = raw

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def send(self, data: bytes):
        try:
            self.sock.settimeout(self.s['timeout'])
            self.sock.sendall(data)
        except socket.timeout as exc:
            raise _fault('Timed out sending to MQTT broker', 'MQTT_TIMEOUT', 'SEND_TIMEOUT', self._where, exc) from None
        except OSError as exc:
            raise _fault(f'MQTT connection failed while sending: {exc}', 'MQTT_CONNECTION', 'SEND_FAILED',
                         self._where, exc) from None
        self.last_sent = time.monotonic()

    def _fill(self, count, deadline, started):
        while len(self._buffer) < count:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if started or self._buffer:
                    raise _fault('Timed out reading an MQTT packet', 'MQTT_TIMEOUT', 'READ_TIMEOUT', self._where)
                raise _PacketTimeout()
            try:
                self.sock.settimeout(remaining)
                chunk = self.sock.recv(65536)
            except socket.timeout:
                continue
            except OSError as exc:
                raise _fault(f'MQTT connection failed while reading: {exc}', 'MQTT_CONNECTION', 'READ_FAILED',
                             self._where, exc) from None
            if not chunk:
                raise _fault('MQTT broker closed the connection', 'MQTT_CONNECTION', 'CONNECTION_CLOSED', self._where)
            self._buffer.extend(chunk)

    def read_packet(self, deadline):
        """Return ``(type, flags, body)``; raises ``_PacketTimeout`` if nothing arrived by ``deadline``."""
        self._fill(2, deadline, False)
        header_len = None
        while header_len is None:
            try:
                length, used = decode_remaining_length(bytes(self._buffer[1:5]))
                header_len = 1 + used
            except MqttFault:
                if len(self._buffer) >= 5:
                    raise
                # Header still incomplete: once a byte is in, a partial packet must finish in time.
                self._fill(len(self._buffer) + 1, max(deadline, time.monotonic() + self.s['timeout']), True)
        total = header_len + length
        self._fill(total, max(deadline, time.monotonic() + self.s['timeout']), True)
        first = self._buffer[0]
        body = bytes(self._buffer[header_len:total])
        del self._buffer[:total]
        if first >> 4 == PINGRESP:
            self.pongs_due = max(0, self.pongs_due - 1)
        return first >> 4, first & 0x0F, body

    # -- protocol
    def connect(self):
        s = self.s
        flags = 0x02 if s['cleanSession'] else 0
        payload = _utf8(s['clientId'])
        if s['username'] is not None:
            flags |= 0x80
            payload += _utf8(s['username'])
        if s['password'] is not None:
            flags |= 0x40
            password = s['password']
            payload += _binary(password if isinstance(password, (bytes, bytearray)) else str(password).encode('utf-8'))
        body = _utf8('MQTT') + bytes([PROTOCOL_LEVEL, flags]) + struct.pack('!H', s['keepAlive']) + payload
        self.open()
        self.send(_packet(CONNECT, 0, body))
        packet_type, _, body = self._await('CONNACK', lambda t, f, b: t == CONNACK)
        if len(body) != 2:
            raise _fault('Malformed CONNACK packet', 'MQTT_PROTOCOL', 'MALFORMED_PACKET', self._where)
        code = body[1]
        if code:
            reason = CONNACK_REASONS.get(code, f'connection refused (return code {code})')
            raise _fault(f'MQTT broker {reason}', 'MQTT_CONNECTION', f'CONNACK_{code}',
                         {**self._where, 'returnCode': code})

    def _await(self, label, predicate):
        deadline = time.monotonic() + self.s['timeout']
        while True:
            try:
                packet = self.read_packet(deadline)
            except _PacketTimeout:
                raise _fault(f'Timed out waiting for {label} from MQTT broker', 'MQTT_TIMEOUT',
                             f'{label}_TIMEOUT', self._where) from None
            if predicate(*packet):
                return packet
            self._handle_unsolicited(packet, label)

    def _handle_unsolicited(self, packet, waiting_for):
        packet_type, _, _ = packet
        if packet_type == PUBLISH:
            self.pending.append(packet)
        elif packet_type in (PINGRESP, PUBACK, SUBACK, UNSUBACK, PUBCOMP):
            pass  # stale acknowledgement or keep-alive answer
        elif packet_type == PUBREL:
            self.send(_packet(PUBCOMP, 0, packet[2][:2]))
        elif packet_type == PINGREQ:
            self.send(_packet(PINGRESP, 0, b''))
        else:
            raise _fault(f'Unexpected MQTT packet type {packet_type} while waiting for {waiting_for}',
                         'MQTT_PROTOCOL', 'UNEXPECTED_PACKET', self._where)

    def publish(self, topic, payload: bytes, qos, retain):
        packet_id = self.next_packet_id() if qos else None
        body = _utf8(topic) + (struct.pack('!H', packet_id) if packet_id else b'') + payload
        if len(body) > MAX_REMAINING_LENGTH:
            raise _config('message is too large for MQTT', 'MESSAGE_TOO_LARGE')
        self.send(_packet(PUBLISH, (qos << 1) | (1 if retain else 0), body))
        if qos == 1:
            self._await('PUBACK', lambda t, f, b: t == PUBACK and len(b) >= 2
                        and struct.unpack_from('!H', b)[0] == packet_id)
        return packet_id

    def subscribe(self, topic_filter, qos):
        packet_id = self.next_packet_id()
        self.send(_packet(SUBSCRIBE, 0x02, struct.pack('!H', packet_id) + _utf8(topic_filter) + bytes([qos])))
        _, _, body = self._await('SUBACK', lambda t, f, b: t == SUBACK and len(b) >= 2
                                 and struct.unpack_from('!H', b)[0] == packet_id)
        if len(body) < 3:
            raise _fault('Malformed SUBACK packet', 'MQTT_PROTOCOL', 'MALFORMED_PACKET', self._where)
        granted = body[2]
        if granted == 0x80:
            raise _fault(f'MQTT broker rejected the subscription to {topic_filter!r}', 'MQTT_SUBSCRIBE',
                         'SUBSCRIPTION_REJECTED', {**self._where, 'topicFilter': topic_filter})
        if granted > 2:
            raise _fault(f'Invalid SUBACK return code {granted}', 'MQTT_PROTOCOL', 'MALFORMED_PACKET', self._where)
        return granted

    def acknowledge(self, qos, packet_id):
        if qos:
            self.send(_packet(PUBREC if qos == 2 else PUBACK, 0, struct.pack('!H', packet_id)))

    def confirm_sent(self):
        """Wait until the broker has read everything sent so far: it answers in order."""
        self.ping()
        self._await('PINGRESP', lambda t, f, b: t == PINGRESP and not self.pongs_due)

    def parse_publish(self, flags, body, *, hold=False):
        qos = (flags >> 1) & 0x03
        if qos == 3:
            raise _fault('PUBLISH packet with invalid QoS 3', 'MQTT_PROTOCOL', 'MALFORMED_PACKET', self._where)
        topic, offset = _read_string(body, 0)
        packet_id = None
        if qos:
            if offset + 2 > len(body):
                raise _fault('PUBLISH packet is missing its packet id', 'MQTT_PROTOCOL', 'MALFORMED_PACKET',
                             self._where)
            (packet_id,) = struct.unpack_from('!H', body, offset)
            offset += 2
        if not hold:
            self.acknowledge(qos, packet_id)
        return {'topic': topic, 'payload': body[offset:], 'qos': qos, 'retain': bool(flags & 0x01),
                'duplicate': bool(flags & 0x08), **({'packetId': packet_id} if hold else {})}

    def ping(self):
        self.send(_packet(PINGREQ, 0, b''))
        self.pongs_due += 1

    def disconnect(self):
        if self.sock is not None:
            try:
                self.sock.settimeout(min(self.s['timeout'], 2))
                self.sock.sendall(_packet(DISCONNECT, 0, b''))
            except OSError:
                pass
        self.close()


# ---------------------------------------------------------------- operations

def _publish(cfg, payload):
    topic = validate_topic_name(cfg.get('topic'))
    qos = _qos(cfg)
    retain = _flag(cfg.get('retain'), False, 'retain')
    message = cfg.get('message')
    data = _payload_bytes(payload if message is None else message)
    client = MqttClient(_connection_settings(cfg))
    try:
        client.connect()
        packet_id = client.publish(topic, data, qos, retain)
        client.disconnect()
    finally:
        client.close()
    return {'topic': topic, 'qos': qos, 'retain': retain, 'packetId': packet_id, 'bytes': len(data)}


def _decode_payload(raw: bytes, encoding, parse_json):
    if encoding == 'base64':
        return base64.b64encode(raw).decode('ascii')
    text = decode_received(raw, encoding)
    if parse_json:
        try:
            return json.loads(text)
        except ValueError:
            return text
    return text


def _receive_options(cfg):
    options = {'topicFilter': validate_topic_filter(cfg.get('topicFilter')), 'qos': _qos(cfg),
               'maxMessages': _number(cfg, 'maxMessages', 1, 1, 10000),
               'waitSeconds': _number(cfg, 'waitSeconds', 10, 0, 86400, integer=False),
               'parseJson': _flag(cfg.get('parseJson'), False, 'parseJson')}
    encoding = str(cfg.get('encoding') or 'utf-8').strip().lower()
    if encoding != 'base64':
        try:
            encoding = codecs.lookup(encoding).name
        except LookupError:
            raise _config(f'Unsupported encoding {encoding!r}; use utf-8 or base64', 'INVALID_ENCODING') from None
    return {**options, 'encoding': encoding}


def _collect(client, options, *, hold=False, stopping=None):
    """Read up to ``maxMessages`` from an open subscription. ``hold`` leaves them unacknowledged.

    ``stopping`` is set when the job was stopped: nobody gets the result any more, so no further
    message may be acknowledged. The broker keeps it for the next receive.
    """
    stopped = stopping.is_set if stopping else lambda: False
    messages, max_messages = [], options['maxMessages']
    keep_alive = client.s['keepAlive']
    ping_after = keep_alive * 0.75 if keep_alive else None
    unanswered = False

    def take(flags, body):
        message = client.parse_publish(flags, body, hold=hold)  # QoS 2 PUBREL/PUBCOMP handled as unsolicited packets
        message['payload'] = _decode_payload(message['payload'], options['encoding'], options['parseJson'])
        messages.append(message)

    while client.pending and len(messages) < max_messages and not stopped():
        _, flags, body = client.pending.pop(0)
        take(flags, body)
    end = time.monotonic() + options['waitSeconds']
    while len(messages) < max_messages and not stopped():
        now = time.monotonic()
        if now >= end:
            break
        slice_end = end
        if ping_after:
            slice_end = min(end, client.last_sent + ping_after)
            if slice_end <= now:
                if unanswered:  # the broker vanished without closing the connection
                    if messages and not hold:
                        break
                    raise _fault('MQTT broker did not answer the keep-alive', 'MQTT_CONNECTION', 'KEEP_ALIVE_TIMEOUT', client._where)
                client.ping()
                unanswered = True
                continue
        if stopping:
            slice_end = min(slice_end, now + _STOP_CHECK_SECONDS)
        try:
            packet_type, flags, body = client.read_packet(slice_end)
        except _PacketTimeout:
            continue
        except MqttFault as error:
            if messages and not hold and error.fault_type in ('MQTT_CONNECTION', 'MQTT_TIMEOUT'):
                break  # these messages are acknowledged: the broker will not send them again
            raise
        unanswered = False
        if packet_type == PUBLISH:
            if not hold and stopped():
                break
            take(flags, body)
        else:
            client._handle_unsolicited((packet_type, flags, body), 'PUBLISH')
    return messages


def _receive(cfg, _payload, stopping=None):
    options = _receive_options(cfg)
    client = MqttClient(_connection_settings(cfg))
    try:
        client.connect()
        client.subscribe(options['topicFilter'], options['qos'])
        messages = _collect(client, options, stopping=stopping)
        client.disconnect()
    finally:
        client.close()
    return {'count': len(messages), 'messages': messages}


# ---------------------------------------------------------------- acknowledgement after receipt

_held = {}  # (host, port, client id) -> the open session of the job that works on its messages
_held_lock = threading.Lock()


class _HeldSession:
    """One broker connection kept open while a job works on messages it has not acknowledged.

    MQTT acknowledges on the connection that delivered the message, and a second
    connection with the same client id closes the first. One job therefore owns
    a client id at a time; further receives of that job use the same connection.
    """

    def __init__(self, key, owner, settings):
        self.key, self.owner = key, owner
        self.client = MqttClient(settings)
        self.lock = threading.Lock()
        self.connected, self.filters = False, set()
        self.unsettled = self.acknowledged = 0
        self.users = 1  # receives in progress or waiting for the lock
        self.closed = threading.Event()

    def read(self, options, register, stopping=None):
        """Receive messages and let ``register(messages)`` return how many handles settle them."""
        with self.lock:
            try:
                if not self.connected:
                    self.client.connect()
                    self.connected = True
                    if self.client.s['keepAlive']:
                        threading.Thread(target=self._keep_alive, name='mina-mqtt-hold', daemon=True).start()
                subscription = (options['topicFilter'], options['qos'])
                if subscription not in self.filters:  # subscribing again would repeat retained messages
                    if not self.client.subscribe(*subscription):
                        raise _fault('The MQTT broker allows only quality of service 0 for this topic, so a message cannot '
                                     'wait for the job. Set Acknowledge mode to Auto, or allow quality of service 1 on the broker',
                                     'MQTT_SUBSCRIBE', 'QOS_NOT_GRANTED', {**self.client._where, 'topicFilter': options['topicFilter']})
                    self.filters.add(subscription)
                messages = _collect(self.client, options, hold=True, stopping=stopping)
                self.unsettled += register(messages)
                return {'count': len(messages), 'messages': messages}
            except BaseException:
                self.client.close()  # nothing was acknowledged: the broker sends these messages again
                raise
            finally:
                self.users -= 1
                self._close_if_done()

    def settle(self, packets, confirm):
        with self.lock:
            self.unsettled -= 1
            try:
                if confirm and packets:
                    if self.client.sock is None:
                        raise _fault('The MQTT connection was lost before the message was acknowledged; the broker will send it again',
                                     'MQTT_CONNECTION', 'CONNECTION_CLOSED', self.client._where)
                    try:
                        for qos, packet_id in packets:
                            self.client.acknowledge(qos, packet_id)
                        self.acknowledged += len(packets)
                        if not self.unsettled:
                            self.client.confirm_sent()
                            self.acknowledged = 0
                    except MqttFault:
                        self.client.close()
                        raise
            finally:
                self._close_if_done()

    def _close_if_done(self):
        with _held_lock:
            if self.unsettled or self.users:
                return
            _held.pop(self.key, None)
        self.closed.set()
        if self.acknowledged and self.client.sock is not None:
            try:
                self.client.confirm_sent()
            except MqttFault as error:
                logging.getLogger(__name__).warning('MQTT acknowledgement was not confirmed; messages may arrive again: %s', error)
        self.client.disconnect()

    def _keep_alive(self):
        after = self.client.s['keepAlive'] * 0.75
        while not self.closed.wait(min(after / 3, 10)):
            if not self.lock.acquire(blocking=False):
                continue  # a receive in progress sends its own keep-alive
            try:
                if self.client.sock is None:
                    return
                if time.monotonic() - self.client.last_sent >= after:
                    self.client.ping()
            except MqttFault:
                self.client.close()
                return
            finally:
                self.lock.release()


def _claim(key, owner, settings):
    with _held_lock:
        session = _held.get(key)
        if session is None:
            session = _held[key] = _HeldSession(key, owner, settings)
            return session
        if session.owner is owner:
            session.users += 1
            return session
    return None


def acknowledge_mode(cfg):
    """``auto`` (on receipt), ``job`` (after the job succeeds) or ``client`` (Confirm Message)."""
    mode = str(cfg.get('acknowledgeMode') or 'Auto').strip().lower()
    known = {'auto': 'auto', 'automatic': 'auto', 'after job succeeds': 'job', 'client': 'client', 'manual': 'client'}
    if mode not in known:
        raise _config('Acknowledge mode must be Auto, After job succeeds or Client', 'INVALID_ACKNOWLEDGE_MODE')
    return known[mode]


async def receive(runtime, cfg, ctx):
    """MQTT Receive inside a job, in Studio and in the exported engine."""
    stopping = threading.Event()
    try:
        return await _receive_in_job(runtime, cfg, ctx, stopping)
    except asyncio.CancelledError:
        # The worker thread cannot be cancelled. Left alone it would take and
        # acknowledge messages for the rest of its wait, for a job that is gone.
        stopping.set()
        raise


async def _receive_in_job(runtime, cfg, ctx, stopping):
    cfg, scope = dict(cfg or {}), ctx.get('_deliveryScope')
    mode = acknowledge_mode(cfg)
    debugging = bool((ctx.get('context') or {}).get('debugSessionId'))
    if mode == 'auto' or scope is None:
        return await asyncio.to_thread(_receive, cfg, None, stopping)
    options, settings = _receive_options(cfg), _connection_settings(cfg)
    if not options['qos']:
        raise _config('Set Quality of service to 1. With 0 the broker sends a message once and never again, so it cannot wait '
                      'for the job', 'ACKNOWLEDGE_QOS')
    if settings['cleanSession'] or cfg.get('clientId') in (None, ''):
        raise _config('To get a message again after a failed job, enter a Client ID and turn Clean session off. Otherwise the broker '
                      'forgets the message when the connection closes', 'ACKNOWLEDGE_SESSION')
    if mode == 'job' and debugging:  # as with the other brokers, Debug acknowledges on receipt
        return await asyncio.to_thread(_receive, cfg, None, stopping)
    key = (settings['host'].lower(), settings['port'], settings['clientId'])
    end = time.monotonic() + options['waitSeconds']
    while (session := _claim(key, scope, settings)) is None:
        remaining = end - time.monotonic()
        if remaining <= 0:  # another job still works on the messages of this client id
            return {'count': 0, 'messages': [], 'ackId': None, 'ackIds': []}
        await asyncio.sleep(min(.05, remaining))
    options['waitSeconds'] = max(0, end - time.monotonic())

    def register(messages):
        def handle(name, packets):
            token = runtime.register_acknowledgement('mqtt', name, lambda: asyncio.to_thread(session.settle, packets, True),
                                                     lambda: asyncio.to_thread(session.settle, packets, False))
            runtime.acknowledgements[token].update(workflowManaged=True, autoConfirm=mode == 'job')
            tokens.append(token)
            return token
        held = [(message, (message['qos'], message.pop('packetId'))) for message in messages]
        waiting = [(message, packet) for message, packet in held if packet[0]]
        if mode == 'job' and waiting:  # the job succeeds or fails as a whole: one decision for all its messages
            handle(waiting[0][0]['topic'], [packet for _, packet in waiting])
        for message, packet in held:
            message['ackId'] = None if not packet[0] else tokens[0] if mode == 'job' else handle(message['topic'], [packet])
        return len(tokens)

    tokens = []

    def read():
        output = session.read(options, register, stopping)
        return {**output, 'ackId': tokens[0] if tokens else None, 'ackIds': list(tokens)}

    return await runtime._receive_batch(read, ctx, True)


_HANDLERS = {'mqtt_publish': _publish, 'mqtt_receive': _receive}


def execute(operation: str, cfg: dict, payload):
    handler = _HANDLERS.get(operation)
    if handler is None:
        raise _config(f'Unsupported MQTT operation {operation!r}', 'UNSUPPORTED_OPERATION')
    return handler(dict(cfg or {}), payload)
