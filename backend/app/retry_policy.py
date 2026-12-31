"""Advanced activity settings and resilience shared by Studio and Python exports."""
import json
import math
import os
import random
import re
import socket
from contextlib import contextmanager
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from functools import lru_cache
from threading import Lock
from time import monotonic, sleep, time

from .json_exact import dumps_exact


class RetryConfigurationError(ValueError):
    fault_type = 'RetryConfigurationError'


def retry_boolean(value):
    return value if isinstance(value, bool) else str(value).strip().lower() in ('true', '1', 'yes', 'on')


# ------------------------------------------------------- listeners that lose their connection
# A user or password that the other system refuses. Trying these again every few
# seconds can lock the account.
_SIGN_IN = re.compile(
    r'authentication|not authori[sz]ed|unauthori[sz]ed|unauthenticated|access.?(?:is )?(?:denied|refused)|log[io]n (?:failed|denied|incorrect)|'
    r'sign-?in (?:failed|refused)|(?:invalid|bad|wrong|incorrect) (?:user|username|password|credential)|password is incorrect|'
    r'JMSSecurity|ORA-01017|ORA-28000|AccessDenied|InvalidClientTokenId|SignatureDoesNotMatch', re.IGNORECASE)


def sign_in_refused(error):
    """Whether this failure says that the other system refused the credentials."""
    seen = 0
    while error is not None and seen < 5:
        # A folder without permission is not an account that can be locked.
        if not isinstance(error, OSError) and _SIGN_IN.search(f'{type(error).__name__} {error}'):
            return True
        error, seen = error.__cause__, seen + 1
    return False


def _environment_seconds(name, default):
    try:
        value = float(os.environ.get(name) or default)
        return value if math.isfinite(value) and value > 0 else default
    except ValueError:
        return default


def _duration(seconds):
    seconds = int(seconds)
    parts = [f'{size} {unit}' for size, unit in ((seconds // 86400, 'd'), (seconds // 3600 % 24, 'h'), (seconds // 60 % 60, 'min'),
                                                 (seconds % 60, 's')) if size]
    return ' '.join(parts[:2]) or 'less than a second'


@dataclass
class LinkFailure:
    delay: float           # seconds until the next attempt
    level: str = ''        # ERROR when the connection was lost, WARNING for a progress note
    message: str = ''      # empty: nothing new to log


class ListenerLink:
    """The connection of one starter: how long to wait after a failure and what to log.

    A starter tries again for as long as it runs. The wait doubles up to
    MINA_RECONNECT_MAX_SECONDS (30); refused credentials wait
    MINA_RECONNECT_SIGNIN_SECONDS (30) up to ten times that. An outage writes one
    line when it starts, one every MINA_RECONNECT_LOG_SECONDS (300) and one when it
    is over, however many workers the starter has.
    """
    STABLE_SECONDS = 60  # a link that fails again sooner continues with the longer wait

    def __init__(self, name, clock=monotonic):
        self.name, self._clock, self._lock = name, clock, Lock()
        self._initial = _environment_seconds('MINA_RECONNECT_INITIAL_SECONDS', 1.0)
        self._maximum = max(self._initial, _environment_seconds('MINA_RECONNECT_MAX_SECONDS', 30.0))
        self._sign_in = _environment_seconds('MINA_RECONNECT_SIGNIN_SECONDS', 30.0)
        self._log_every = _environment_seconds('MINA_RECONNECT_LOG_SECONDS', 300.0)
        self._failures = {}  # worker -> (failures in a row, time of the last one)
        self._down = set()
        self._lost_lines = []
        self._since = self._logged = 0.0
        self._attempts = 0
        self._refused = self._announced = False

    @property
    def down(self):
        return bool(self._down)

    def failed(self, worker, error):
        """Note a failure of one worker. Returns a LinkFailure."""
        with self._lock:
            now, refused = self._clock(), sign_in_refused(error)
            count, last = self._failures.get(worker, (0, now))
            count = 1 if worker not in self._down and now - last >= self.STABLE_SECONDS else count + 1
            self._failures[worker] = (count, now)
            first, limit = (self._sign_in, self._sign_in * 10) if refused else (self._initial, self._maximum)
            delay = min(limit, first * 2 ** min(count - 1, 16))
            cause, seen = error, 0
            while cause is not None and seen < 5:  # a client that reconnects by itself only needs to be asked again
                delay = min(delay, getattr(cause, 'reconnect_seconds', delay))
                cause, seen = cause.__cause__, seen + 1
            # Many workers or applications must not return to a restarted system in the same instant.
            result = LinkFailure(round(delay * random.uniform(.75, 1), 2))
            started = not self._down
            if started:
                self._since, self._attempts = now, 0
            self._down.add(worker)
            self._attempts += 1
            reason = ' '.join(str(error).split())[:1000] or type(error).__name__
            due = now - self._logged >= self._log_every
            # A connection that breaks again and again writes at most two such lines in one interval.
            self._lost_lines = [line for line in self._lost_lines if now - line < self._log_every]
            if started and len(self._lost_lines) < 2 or refused and not self._refused:
                self._lost_lines.append(now)
                result.level = 'ERROR'
                result.message = (f'{self.name} listener error; reconnecting in {result.delay:g} seconds'
                                  + (' (the other system refused the credentials or permissions)' if refused else '') + f': {reason}')
            elif due:
                result.level = 'WARNING'
                result.message = (f'{self.name} listener still fails after {_duration(now - self._since)} ({self._attempts} attempts); '
                                  f'next attempt in {result.delay:g} seconds: {reason}')
            if result.message:
                self._logged, self._announced = now, True
            self._refused = refused
            return result

    def working(self, worker):
        """Note that one worker reaches the other system. Returns a line to log when an outage is over."""
        if worker not in self._down:
            return None
        with self._lock:
            self._down.discard(worker)
            count, _ = self._failures.get(worker, (0, 0))
            self._failures[worker] = (count, self._clock())
            if self._down or not self._announced:
                return None
            self._announced = self._refused = False
            return (f'{self.name} listener is connected again after {_duration(self._clock() - self._since)} '
                    f'({self._attempts} failed attempts)')


def keep_alive(sock, idle=60, interval=10, count=5):
    """Let the operating system notice within about two minutes that the peer of an idle connection is gone."""
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for name, value in (('TCP_KEEPIDLE', idle), ('TCP_KEEPINTVL', interval), ('TCP_KEEPCNT', count)):
            if hasattr(socket, name):
                sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), value)
    except (OSError, AttributeError, ValueError):
        pass  # not a TCP socket, or an option this system does not have


@lru_cache(maxsize=1)
def _redis_classes():
    import redis
    from redis.backoff import NoBackoff
    from redis.retry import Retry
    lost = (redis.exceptions.ConnectionError, redis.exceptions.TimeoutError, OSError)

    class Pool(redis.ConnectionPool):
        """Checks a connection that was idle and connects again before a command is sent."""
        def get_connection(self, *args, **kwargs):
            for pause in (.1, .4, None):
                try:
                    connection = super().get_connection(*args, **kwargs)
                    break
                except lost as error:
                    if pause is None or isinstance(error, (redis.exceptions.AuthenticationError, redis.exceptions.MaxConnectionsError)):
                        raise
                    sleep(pause)
            if monotonic() - getattr(connection, '_mina_used', monotonic()) >= 15:
                try:
                    try:
                        connection.send_command('PING', check_health=False)
                        connection.read_response()
                    except lost:
                        connection.disconnect()
                        connection.connect()
                except BaseException:
                    self.release(connection)
                    raise
            return connection

        def release(self, connection):
            connection._mina_used = monotonic()
            super().release(connection)

    class Client(redis.Redis):
        """redis-py repeats every command after a lost connection. A SET NX that Redis did
        run then reports "exists already", so only commands without that effect are repeated."""
        def execute_command(self, *args, **options):
            try:
                return super().execute_command(*args, **options)
            except lost:
                name = str(args[0]).upper()
                if name not in ('GET', 'TTL', 'PTTL', 'EXISTS', 'PING') and not (name == 'SET' and 'NX' not in args and b'NX' not in args):
                    raise
                return super().execute_command(*args, **options)

    return Pool, Client, lambda: Retry(NoBackoff(), 0)


def reconnecting_redis(url, timeout, clients, key):
    """The shared Redis client of `clients[key]`; the least recently used of 32 makes room for a new one."""
    client = clients.pop(key, None)
    if client is None:
        pool, client_type, retry = _redis_classes()
        client = client_type(connection_pool=pool.from_url(url, socket_connect_timeout=timeout, socket_timeout=timeout,
                                                           socket_keepalive=True, max_connections=32, retry=retry()))
        while len(clients) >= 32:
            clients.pop(next(iter(clients)))  # its connections close when the last command has ended
    clients[key] = client
    return client


def resolve_advanced_settings(config, properties, outbound, policy, resolve, *, inherit_enabled=True):
    settings = {'logPayload': properties.get('advanced.logPayload', False), **config}
    resolved = {key: resolve(value) for key, value in settings.items() if not key.startswith('retry')}
    if outbound and policy.get('action') != 'retry':
        inherited = properties.get('advanced.retryEnabled') if inherit_enabled else False
        enabled = resolve(config.get('retryEnabled', inherited))
        resolved['retryEnabled'] = enabled
        if retry_boolean(enabled):
            retry_settings = {
                key.removeprefix('advanced.'): value for key, value in properties.items()
                if key.startswith('advanced.retry') and key != 'advanced.retryEnabled'
            }
            retry_settings.update({key: value for key, value in config.items()
                                   if key.startswith('retry') and key != 'retryEnabled'})
            resolved.update({key: resolve(value) for key, value in retry_settings.items()})
    return resolved


def payload_text(value):
    # Preserve the canonical XML when a transport wraps it in a result object.
    if isinstance(value, dict):
        for key in ('IDocXML', 'xmlString', 'xml', 'payload'):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.lstrip().startswith('<'):
                return candidate
    if isinstance(value, str) and value.lstrip().startswith('<'):
        return value
    try:
        return dumps_exact(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def outbound_activity(kind, operation=''):
    if kind == 'http' and operation == 'write_precondition': return False
    if kind in ('http', 'jdbc', 'snowflake', 'ftp', 'sftp'): return True
    operations = {
        'amqp': {'send', 'get', 'dead_letter'},
        'ems': {'send', 'publish', 'queue_sender', 'topic_publisher', 'request_reply', 'reply'},
        'jms': {'send_message', 'get_queue_message', 'request_reply', 'reply_message'},
        'kafka': {'publish', 'send', 'get'}, 'pubsub': {'publish'},
        'rest': {'invoke'}, 'soap': {'request_reply'},
        'sap': {'idoc_acknowledgment', 'idoc_confirmation', 'post_idoc', 'invoke_rfc_bapi', 'reply_rfc_bapi', 'read_table'},
        'basic': {'s3_list', 's3_get', 's3_put', 'sqs_send', 'as2_send', 'as2_mdn_deliver'},
    }
    return operation in operations.get(kind, ())


def circuit_activity(kind, operation=''):
    # HTTP has its own transport breaker. Keep settlement and reply operations
    # outside this policy so a tripped circuit cannot withhold acknowledgements.
    return (kind not in ('http', 'rest', 'soap') and outbound_activity(kind, operation)
            and operation not in ('dead_letter', 'idoc_acknowledgment', 'idoc_confirmation', 'reply_rfc_bapi',
                                  'reply', 'reply_message', 'as2_mdn_deliver'))


def fault_names(value, label):
    names = value or []
    if isinstance(names, str):
        names = names.replace(',', ' ').split()
    if not isinstance(names, (list, tuple)) or len(names) > 100 or any(
            not isinstance(name, str) or len(name) > 200 for name in names):
        raise RetryConfigurationError(f'{label} must be a list or comma-separated names')
    return {name.strip() for name in names if name.strip()}


def matches_fault(names, error):
    if not names:
        return True
    codes = {
        type(error).__name__, str(getattr(error, 'fault_type', '')), str(getattr(error, 'code', '')),
        str(getattr(error, 'status', '')), str(getattr(error, 'status_code', '')),
    }
    # Activities that raise a documented fault type keep the original
    # exception class in `cause` (and as __cause__). Rules written with the
    # original class name, e.g. TimeoutError, must keep matching.
    if isinstance(getattr(error, 'cause', None), str):
        codes.add(error.cause)
    if error.__cause__ is not None:
        codes.add(type(error.__cause__).__name__)
    response = getattr(error, 'response', None)
    if isinstance(response, dict):
        # AWS SDK errors expose their service code and status through response metadata.
        for section, key in (('Error', 'Code'), ('ResponseMetadata', 'HTTPStatusCode')):
            metadata = response.get(section)
            if isinstance(metadata, dict) and metadata.get(key) is not None:
                codes.add(str(metadata[key]))
    return not names.isdisjoint(codes)


def retry_after_seconds(error):
    header = getattr(error, 'retry_after', None)
    if not header:
        return 0
    try:
        text = str(header).strip()
        if text.isascii() and text.isdecimal():
            return float(text)
        timestamp = parsedate_to_datetime(text)
        return max(0, timestamp.timestamp() - time()) if timestamp.tzinfo is not None else 0
    except (TypeError, ValueError, OverflowError, OSError):
        return 0


class RetryPlan:
    def __init__(self, outbound, advanced, policy):
        self.count = 0
        self.interval = 0
        self.maximum = 300
        self.elapsed_limit = 0
        self.backoff = 'fixed'
        self.jitter = False
        self.respect_retry_after = True
        self.simulated_elapsed = 0
        self.faults = set()
        if policy.get('action') == 'retry':
            settings = policy
            self.count = self.number(settings, 'retryCount', 0, 0, 100, integer=True)
            self.interval = self.number(settings, 'retryDelay', 0, 0, 86400000) / 1000
        elif outbound:
            enabled = advanced.get('retryEnabled')
            if enabled is None or str(enabled).strip().lower() in ('', 'false', '0', 'no', 'off'):
                return
            if not retry_boolean(enabled):
                raise RetryConfigurationError('Retry enabled must resolve to true or false')
            settings = advanced
            self.count = self.number(settings, 'retryCount', 3, 0, 100, integer=True)
            self.interval = self.number(settings, 'retryIntervalSeconds', 60, 0, 86400)
        else:
            return
        self.backoff = str(settings.get('retryBackoff') or 'fixed')
        if self.backoff not in ('fixed', 'exponential'):
            raise RetryConfigurationError('Retry backoff must be fixed or exponential')
        # Existing fixed-interval configurations retain their original interval.
        self.maximum = self.number(settings, 'retryMaxIntervalSeconds', max(300, self.interval), 0, 86400)
        self.elapsed_limit = self.number(settings, 'retryMaxElapsedSeconds', 0, 0, 604800)
        self.jitter = retry_boolean(settings.get('retryJitter', False))
        self.respect_retry_after = retry_boolean(settings.get('retryRespectRetryAfter', True))
        self.faults = fault_names(settings.get('retryFaultTypes'), 'Retry fault types')

    @staticmethod
    def number(settings, key, default, minimum, maximum, integer=False):
        raw = settings.get(key)
        if raw is None or raw == '': raw = default
        try:
            value = float(raw)
            if isinstance(raw, bool) or not math.isfinite(value) or not minimum <= value <= maximum or integer and value != int(value): raise ValueError()
        except (ValueError, TypeError, OverflowError):
            raise RetryConfigurationError(f'{key} must be {"an integer" if integer else "a number"} between {minimum} and {maximum}') from None
        return int(value) if integer else value

    def delay(self, attempt, error, elapsed):
        """None stops retries; zero is a valid immediate retry. Never swallows cancellation."""
        if attempt >= self.count or isinstance(error, (CircuitOpenError, RetryConfigurationError)) or not matches_fault(self.faults, error):
            return None
        wait = min(self.maximum, self.interval * (2 ** attempt if self.backoff == 'exponential' else 1))
        if self.jitter: wait = random.uniform(wait / 2, wait)
        if self.respect_retry_after:
            wait = max(wait, retry_after_seconds(error))
            if wait > self.maximum: return None
        if self.elapsed_limit and elapsed + self.simulated_elapsed + wait >= self.elapsed_limit: return None
        trace = getattr(error, '_mypyunit_retry_trace', None)
        if isinstance(trace, dict):
            trace['simulatedDelaySeconds'] = wait
            self.simulated_elapsed += wait
            return 0
        return wait


class CircuitOpenError(RuntimeError):
    fault_type = 'CircuitOpen'

    def __init__(self, retry_after, *, probing=False):
        message = ('Activity circuit is waiting for its recovery probe' if probing else
                   f'Activity circuit is open for another {retry_after:.3f} seconds')
        super().__init__(message)
        self.details = {'retryAfterSeconds': retry_after}


class CircuitCapacityError(CircuitOpenError):
    fault_type = 'CircuitBreakerCapacity'

    def __init__(self):
        RuntimeError.__init__(self, 'Activity circuit registry is full')


class CircuitPlan:
    def __init__(self, kind, operation, advanced):
        enabled = advanced.get('circuitEnabled')
        self.enabled = bool(enabled) and retry_boolean(enabled) and circuit_activity(kind, operation)
        if self.enabled:
            self.threshold = RetryPlan.number(advanced, 'circuitFailureThreshold', 5, 1, 1000, integer=True)
            self.cooldown = RetryPlan.number(advanced, 'circuitCooldownSeconds', 30, 1, 86400)
            self.faults = fault_names(advanced.get('circuitFaultTypes'), 'Circuit breaker fault types')


@dataclass
class _Circuit:
    failures: int = 0
    until: float = 0
    probe: bool = False
    generation: int = 0
    active: int = 0
    updated: float = 0


@dataclass
class _CircuitAttempt:
    state: _Circuit
    generation: int
    probe: bool
    stops_retry: bool = False


class ActivityCircuits:
    def __init__(self, capacity=4096, clock=monotonic):
        self._records = {}
        self._lock = Lock()
        self._capacity = capacity
        self._clock = clock

    def begin(self, key):
        with self._lock:
            now = self._clock()
            state = self._records.get(key)
            if state is None:
                if len(self._records) >= self._capacity:
                    for candidate, record in list(self._records.items()):
                        if not record.active and now >= max(record.until, record.updated + 3600):
                            del self._records[candidate]
                    if len(self._records) >= self._capacity:
                        raise CircuitCapacityError()
                state = self._records[key] = _Circuit()
            if state.until > now or state.probe:
                raise CircuitOpenError(max(0, state.until - now), probing=state.probe)
            state.probe = bool(state.until)
            state.active += 1
            return _CircuitAttempt(state, state.generation, state.probe, stops_retry=state.probe)

    def allows_retry(self, ticket):
        # Another in-flight request can trip the circuit during backoff.
        with self._lock:
            return not ticket.probe and ticket.generation == ticket.state.generation

    def finish(self, key, ticket, plan, failed):
        with self._lock:
            state = ticket.state
            state.active -= 1
            target = None
            if state.generation == ticket.generation:
                now = self._clock()
                state.updated = now
                state.probe = False
                if failed is False:
                    state.failures = 0
                    if state.until:
                        target = 'closed'
                    state.until = 0
                elif failed is True:
                    state.failures += 1
                    if ticket.probe or state.failures >= plan.threshold:
                        state.until = now + plan.cooldown
                        state.generation += 1
                        ticket.stops_retry = True
                        target = 'open'
            else:
                # An already running attempt from the old generation must not
                # change the circuit or schedule another connector attempt.
                ticket.stops_retry = True
            if not state.active and not state.failures and not state.until:
                del self._records[key]
            return target

    @contextmanager
    def attempt(self, key, plan, report):
        try:
            ticket = self.begin(key)
        except CircuitOpenError:
            report('blocked')
            raise
        failed = None
        try:
            yield ticket
            failed = False
        except Exception as error:
            if not isinstance(error, (CircuitOpenError, RetryConfigurationError)) and matches_fault(plan.faults, error):
                failed = True
            raise
        finally:
            target = self.finish(key, ticket, plan, failed)
            if target:
                report(target)
