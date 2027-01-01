"""Kafka connection settings and the long-lived consumer of a Kafka starter.

Shared by Studio Run/Debug and the exported Engine Python.
"""
import base64
import json
import logging
import threading
from collections import deque
from time import monotonic, sleep

_LOG = logging.getLogger(__name__)
_MECHANISMS = {'plain': 'PLAIN', 'scram-sha-256': 'SCRAM-SHA-256', 'scram-sha-512': 'SCRAM-SHA-512',
               'gssapi': 'GSSAPI', 'oauthbearer': 'OAUTHBEARER', 'api key / secret': 'PLAIN'}


def _flag(value) -> bool:
    return str(value).strip().lower() in ('true', '1', 'yes', 'on')


def kafka_connection_settings(config: dict, client_id: str = 'mina') -> dict:
    """The librdkafka properties of a shared Kafka connection.

    The connection test, consumers and producers use this one function, so a
    connection that tests successfully is the connection the activities use.
    """
    settings = {'bootstrap.servers': config['bootstrapServers'], 'client.id': config.get('clientId') or client_id}
    authentication = _MECHANISMS.get(str(config.get('authenticationType') or '').strip().lower(), '')
    mechanism = str(config.get('saslMechanism') or '').strip()
    # PLAIN is the preset of the separate mechanism field; the selected
    # authentication type decides when the two disagree.
    if authentication and (not mechanism or mechanism.upper() == 'PLAIN'):
        mechanism = authentication
    if mechanism:
        settings['sasl.mechanism'] = mechanism
    for field, name in (('securityProtocol', 'security.protocol'), ('username', 'sasl.username'), ('password', 'sasl.password'),
                        ('sslCaLocation', 'ssl.ca.location'), ('sslCertificateLocation', 'ssl.certificate.location'),
                        ('sslKeyLocation', 'ssl.key.location'), ('sslKeyPassword', 'ssl.key.password'),
                        ('principalName', 'sasl.kerberos.principal')):
        if config.get(field):
            settings[name] = config[field]
    if mechanism.upper() == 'GSSAPI' and config.get('keytabFile') and not _flag(config.get('useTicketCache')):
        settings['sasl.kerberos.keytab'] = config['keytabFile']
    if mechanism.upper() == 'OAUTHBEARER' and config.get('oauthTokenUrl'):
        # OpenID Connect client credentials: the client ID and secret are not a SASL user.
        settings.update({'sasl.oauthbearer.method': 'oidc', 'sasl.oauthbearer.token.endpoint.url': config['oauthTokenUrl']})
        for name, target in (('sasl.username', 'sasl.oauthbearer.client.id'), ('sasl.password', 'sasl.oauthbearer.client.secret')):
            if name in settings:
                settings[target] = settings.pop(name)
        if config.get('oauthScope'):
            settings['sasl.oauthbearer.scope'] = config['oauthScope']
    if config.get('connectionTimeoutMilliseconds'):
        settings['socket.connection.setup.timeout.ms'] = max(1000, int(float(config['connectionTimeoutMilliseconds'])))
    return settings


def kafka_headers(native) -> dict:
    """Header values as text; bytes that are not UTF-8 become base64 text."""
    headers = {}
    for name, value in native or ():
        if isinstance(value, (bytes, bytearray)):
            try:
                value = bytes(value).decode('utf-8')
            except UnicodeDecodeError:
                value = base64.b64encode(value).decode('ascii')
        headers[name] = value
    return headers


class KafkaUnavailable(ConnectionError):
    """No broker answers. The client keeps connecting by itself, so ask it again soon."""
    reconnect_seconds = 5.0


class BrokerErrors:
    """The `error_cb` of a consumer. Without it an unreachable cluster looks like an empty topic."""
    def __init__(self):
        self.lost = self.refused = None

    def __call__(self, error):
        name = error.name()
        if name == '_ALL_BROKERS_DOWN':
            self.lost = str(error)
        elif name in ('_AUTHENTICATION', '_SSL'):
            self.refused = str(error)


def require_broker(consumer, errors: BrokerErrors, timeout: float = 5) -> None:
    """Raise unless a broker answers, so that an unreachable cluster never looks like an empty topic."""
    try:
        consumer.list_topics(timeout=timeout)
    except Exception as error:
        if errors.refused:
            # A new consumer reads renewed certificate and keytab files.
            raise RuntimeError(errors.refused) from error
        raise KafkaUnavailable(f'No Kafka broker answers: {errors.lost or error}') from error
    errors.lost = errors.refused = None


def store_offsets(consumer, messages) -> None:
    """Let auto commit pass these records, now that the receive hands them over."""
    for message in {(item.topic(), item.partition()): item for item in messages}.values():  # the last one of each partition
        try:
            consumer.store_offsets(message=message)
        except Exception as error:  # e.g. the partition moved to another consumer, which reads the records again
            _LOG.warning('Kafka offset %s of %s was not stored: %s', message.offset(), message.topic(), error)


class KafkaSession:
    """One consumer that stays in its group for as long as the starter runs.

    Opening a consumer per record makes every record pay for a group rebalance
    (seconds) and moves the partitions of all other members each time. The
    session keeps the consumer and tracks each delivered record instead:

    * a confirmed record is committed only when every earlier record of its
      partition is confirmed;
    * a released record rewinds its partition, so it is read again;
    * while a job runs longer than a second the partitions are paused and the
      client is still polled, so the group does not evict a busy starter.
    """
    TICK_SECONDS = 1.0
    IDLE_SECONDS = 90.0

    def __init__(self, consumer, topics, assignment=None, topic_partition=None, tracked=True, errors=None,
                 stores_offsets=False):
        self._consumer = consumer
        self._stores_offsets = stores_offsets  # auto commit passes only the records given to hand_over()
        self._errors = errors or BrokerErrors()
        self._topic_partition = topic_partition
        self._tracked = tracked
        self._lock = threading.RLock()
        self._closed = threading.Event()
        self._ledger: dict[tuple, dict] = {}  # partition -> {offset: 'open' | 'confirmed' | 'released'}
        self._lost: set[tuple] = set()        # (topic, partition, offset) delivered before a rebalance took the partition
        self._backlog: deque = deque()
        self._error = None
        self._paused = False
        self._assigned = assignment is not None
        self._last_poll = self._last_receive = monotonic()
        try:
            if assignment is not None:
                consumer.assign(assignment)
            else:
                consumer.subscribe(topics, on_revoke=self._revoked, on_lost=self._revoked)
        except BaseException:
            consumer.close()
            raise
        self._keeper = threading.Thread(target=self._keep_alive, name='mina-kafka-session', daemon=True)
        self._keeper.start()

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    # --- polling -------------------------------------------------------
    def _revoked(self, consumer, partitions):
        # Runs inside poll()/close(), so the lock is already held by this thread.
        for part in partitions:
            key = (part.topic, part.partition)
            for offset, state in (self._ledger.pop(key, None) or {}).items():
                if state == 'open':
                    self._lost.add((*key, offset))
        if partitions:
            # The client remembers the pause of a long job. Without this, a partition that
            # comes back later stays silent until the application restarts.
            try:
                consumer.resume(partitions)
            except Exception:
                _LOG.warning('Could not resume Kafka partitions before they moved', exc_info=True)
        gone = {(part.topic, part.partition) for part in partitions}
        self._backlog = deque(item for item in self._backlog if (item.topic(), item.partition()) not in gone)

    def _poll(self, timeout):
        self._last_poll = monotonic()
        return self._consumer.poll(timeout)

    def _next(self, wait):
        with self._lock:
            if self.closed:
                raise RuntimeError('The Kafka consumer is closed')
            if self._error is not None:
                error, self._error = self._error, None
                return error
            if self._backlog:
                return self._backlog.popleft()
            if self._paused:
                self._paused = False
                parts = self._consumer.assignment()
                if parts:
                    self._consumer.resume(parts)
            return self._poll(wait)

    def _rewinding(self, message) -> bool:
        return 'released' in self._ledger.get((message.topic(), message.partition()), {}).values()

    def receive(self, maximum: int, timeout: float, assignment_wait: float) -> list:
        """Up to `maximum` records; waits at most `timeout` for the first one."""
        self._last_receive = monotonic()
        try:
            messages: list = []
            deadline = monotonic() + (timeout if self._assigned else max(timeout, assignment_wait))
            while len(messages) < maximum:
                remaining = 0.0 if messages else max(0.0, deadline - monotonic())
                message = self._next(min(.1, remaining))
                if not self._assigned:
                    with self._lock:
                        self._assigned = bool(message is not None or self._consumer.assignment())
                    if self._assigned:
                        deadline = monotonic() + timeout  # the receive timeout starts once partitions are assigned
                if message is None:
                    if messages or remaining <= 0:
                        break
                    continue
                error = message.error()
                if error:
                    from confluent_kafka import KafkaError
                    if error.code() == KafkaError._PARTITION_EOF:
                        continue
                    if messages:
                        with self._lock:
                            self._error = message  # deliver what was read; report the error next time
                        break
                    raise RuntimeError(str(error))
                if self._tracked:
                    with self._lock:
                        if self._rewinding(message):
                            continue  # read again after the rewind
                        self._ledger.setdefault((message.topic(), message.partition()), {})[message.offset()] = 'open'
                messages.append(message)
            if not messages:
                self._check_brokers()
            return messages
        except KafkaUnavailable:
            raise  # keeps the consumer: it returns to its group when a broker answers
        except BaseException:
            self.close()
            raise
        finally:
            self._last_receive = monotonic()

    def hand_over(self, messages, rest=()) -> None:
        """Auto commit: the job gets `messages`; `rest` stays for the next receive."""
        with self._lock:
            if self.closed:
                return
            self._backlog.extendleft(reversed(rest))
            if self._stores_offsets:
                store_offsets(self._consumer, messages)

    def _check_brokers(self):
        """Nothing was received: is the topic empty, or did the client report lost brokers?"""
        if self._errors.lost or self._errors.refused:
            require_broker(self._consumer, self._errors)

    # --- settlement ----------------------------------------------------
    def settle(self, message, confirm: bool) -> None:
        key, offset = (message.topic(), message.partition()), message.offset()
        with self._lock:
            if (*key, offset) in self._lost:
                self._lost.discard((*key, offset))
                if confirm:
                    raise RuntimeError(f'Kafka moved partition {key[1]} of {key[0]} to another consumer before offset '
                                       f'{offset} was confirmed; the record will be delivered again')
                return
            entries = self._ledger.get(key)
            if self.closed or entries is None or entries.get(offset) != 'open':
                if confirm and self.closed:
                    raise RuntimeError('The Kafka consumer closed before the record was confirmed; it will be delivered again')
                return
            entries[offset] = 'confirmed' if confirm else 'released'
            try:
                if confirm:
                    self._commit(key, entries)
            finally:
                self._rewind(key, entries)

    def _commit(self, key, entries):
        done = []
        for offset in sorted(entries):
            if entries[offset] != 'confirmed':
                break
            done.append(offset)
        if not done:
            return
        try:
            result = self._consumer.commit(offsets=[self._topic_partition(*key, done[-1] + 1)], asynchronous=False)
            if any(part.error for part in result or ()):
                raise RuntimeError('Kafka offset commit was rejected by the broker')
        except Exception:
            # Never advance past a failed commit: read these records again.
            for offset in done:
                entries[offset] = 'released'
            raise
        for offset in done:
            entries.pop(offset)

    def _rewind(self, key, entries):
        if 'released' not in entries.values() or 'open' in entries.values():
            return
        first = min(offset for offset, state in entries.items() if state == 'released')
        self._ledger.pop(key, None)
        self._backlog = deque(item for item in self._backlog if (item.topic(), item.partition()) != key)
        try:
            self._consumer.seek(self._topic_partition(*key, first))
        except Exception:
            # A new consumer starts at the committed offset, which is never past the released record.
            _LOG.warning('Could not rewind Kafka partition %s of %s; reopening the consumer', key[1], key[0], exc_info=True)
            self.close()

    # --- lifetime ------------------------------------------------------
    def _keep_alive(self):
        while not self._closed.wait(self.TICK_SECONDS):
            if monotonic() - self._last_poll < self.TICK_SECONDS or not self._lock.acquire(blocking=False):
                continue
            try:
                if self.closed:
                    return
                if not self._ledger and monotonic() - self._last_receive > self.IDLE_SECONDS:
                    self.close()  # e.g. a paused application: let the other members take the partitions
                    return
                parts = self._consumer.assignment()
                if parts:
                    self._consumer.pause(parts)
                    self._paused = True
                message = self._poll(0)
                if message is not None:
                    if message.error():
                        self._error = message
                    elif not self._tracked or not self._rewinding(message):
                        self._backlog.append(message)
            except Exception:
                _LOG.warning('Kafka consumer keep-alive failed; reopening the consumer', exc_info=True)
                self.close()
                return
            finally:
                self._lock.release()

    def close(self) -> None:
        if self._closed.is_set():
            return
        with self._lock:
            if self._closed.is_set():
                return
            self._closed.set()
            self._backlog.clear()
            try:
                self._consumer.close()
            except Exception:
                _LOG.warning('Kafka consumer did not close cleanly', exc_info=True)


class DeliveryPoller:
    """Serves the delivery reports of one producer while sends wait for them.

    librdkafka calls the report callback only inside poll(). One thread per
    producer does that for every waiting send (`with poller:`), so a slow broker
    does not occupy the threads that put new records in the buffer.
    """
    IDLE_SECONDS = 5.0

    def __init__(self, producer):
        self._producer = producer
        self._changed = threading.Condition()
        self._waiting = 0
        self._running = self._closed = False

    def __enter__(self):
        with self._changed:
            self._waiting += 1
            if not self._running:
                self._running = True
                threading.Thread(target=self._run, name='mina-kafka-confirm', daemon=True).start()
            self._changed.notify()

    def __exit__(self, *_error):
        with self._changed:
            self._waiting -= 1

    def watch(self):
        """Serve the reports of buffered sends too: a rejected record is logged at once, not with the next send."""
        with self:
            pass

    def _buffered(self) -> bool:
        try:
            return not self._closed and len(self._producer) > 0
        except TypeError:
            return False

    def _run(self):
        while True:
            with self._changed:
                if not self._waiting and not self._closed and not self._buffered():
                    self._changed.wait(self.IDLE_SECONDS)
                if not self._waiting and not self._buffered():
                    self._running = False
                    return
            try:
                self._producer.poll(.05)
            except Exception:
                _LOG.warning('Could not read Kafka delivery reports', exc_info=True)
                sleep(.05)

    def close(self):
        with self._changed:
            self._closed = True
            self._changed.notify()


def client_properties(value) -> dict:
    if isinstance(value, str):
        value = json.loads(value) if value.strip() else {}
    if value is not None and not isinstance(value, dict):
        raise ValueError('Advanced client properties must be a JSON object')
    return value or {}
