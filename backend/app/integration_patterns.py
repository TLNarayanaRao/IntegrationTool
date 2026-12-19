"""Enterprise integration patterns: cache, rate limit, claim check and resequencer.

Cache entries and rate-limit buckets are scoped to one application: the
project, the active environment and, for reusable library tasks, the library
alias (the same scope as shared variables). The in-process backends coordinate
every job of that application inside one runtime process. Select the Redis
store when several runtime instances must share state.

Claim-check stores (directory, S3) are shared locations chosen by the flow, so
a ticket can be retrieved by another application that is configured with the
same location. The resequencer keeps its buffer in the durable message-state
SQLite file and releases messages in sequence order per correlation key.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import math
import os
import re
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path

from .faults import RuntimeFault
from .json_exact import dumps_exact, loads_exact


CACHE_OPERATIONS = frozenset({'cache_get', 'cache_put', 'cache_delete'})
CLAIM_OPERATIONS = frozenset({'claim_check_store', 'claim_check_retrieve', 'claim_check_delete'})
OPERATIONS = CACHE_OPERATIONS | CLAIM_OPERATIONS | {'rate_limit', 'resequence'}
MAX_SAFE_INTEGER = 2 ** 53 - 1


class PatternFault(RuntimeFault):
    """A typed integration-pattern fault that a Catch can match by type."""

    def __init__(self, message, fault_type, details=None):
        super().__init__(message, fault_type=fault_type, details=details or {})


# Clocks are module functions so tests can substitute deterministic time.
def _monotonic():
    return time.monotonic()


def _wall():
    return time.time()


def _iso(epoch):
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _boolean(value, label, fault):
    if isinstance(value, bool):
        return value
    text = '' if value is None else str(value).strip().lower()
    if text in ('true', '1', 'yes', 'on'):
        return True
    if text in ('false', '0', 'no', 'off', ''):
        return False
    raise PatternFault(f'{label} must be true or false', fault)


def _number(cfg, key, default, minimum, maximum, fault, *, whole=False):
    raw = cfg.get(key)
    if raw is None or raw == '':
        return default
    try:
        if isinstance(raw, bool):
            raise ValueError
        number = float(raw.strip() if isinstance(raw, str) else raw)
        if not math.isfinite(number) or (whole and not number.is_integer()):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        kind = 'a whole number' if whole else 'a finite number'
        raise PatternFault(f'{key} must be {kind}', fault) from None
    if not minimum <= number <= maximum:
        raise PatternFault(f'{key} must be between {minimum} and {maximum}', fault)
    return int(number) if whole else number


def _name(cfg, key, label, fault, *, default=None, limit=200):
    raw = cfg.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if default is None:
            raise PatternFault(f'{label} is required', fault)
        return default
    if isinstance(raw, bool) or not isinstance(raw, (str, int)) or isinstance(raw, float):
        raise PatternFault(f'{label} must be text', fault)
    text = str(raw).strip()
    if len(text) > limit or '\x00' in text:
        raise PatternFault(f'{label} must be at most {limit} characters without NUL characters', fault)
    return text


def _scope(cfg):
    """Stable identity of (project, environment, library alias)."""
    raw = cfg.get('_patternScope')
    scope = list(raw) if isinstance(raw, (list, tuple)) else [None, 'local', None]
    return hashlib.sha256(json.dumps(scope, default=str).encode('utf-8')).hexdigest()[:32]


def _store(cfg, key, fault, label):
    store = str(cfg.get(key) or 'memory').strip().lower()
    if store not in ('memory', 'redis'):
        raise PatternFault(f'{label} must be memory or redis', fault)
    return store


# --------------------------------------------------------------------------- Redis

_REDIS = {}
_REDIS_LOCK = threading.Lock()


def _redis_client(url, timeout):
    """Shared, bounded Redis connection pools keyed by URL and timeout."""
    with _REDIS_LOCK:
        key = (url, timeout)
        if key not in _REDIS:
            if len(_REDIS) >= 32:
                raise ConnectionError('Redis connection limit reached')
            import redis
            _REDIS[key] = redis.Redis.from_url(url, socket_connect_timeout=timeout, socket_timeout=timeout,
                                               max_connections=32)
        return _REDIS[key]


def _redis(cfg, fault_prefix):
    url = str(cfg.get('redisUrl') or '').strip()
    if not url.startswith(('redis://', 'rediss://')):
        raise PatternFault('Redis storage requires a redis:// or rediss:// connection URL', f'{fault_prefix}_CONFIGURATION')
    timeout = _number(cfg, 'redisTimeoutSeconds', 3, 0.1, 30, f'{fault_prefix}_CONFIGURATION')
    try:
        return _redis_client(url, timeout)
    except Exception:
        # Never echo the URL: it can contain a password.
        raise PatternFault('Redis is unavailable', f'{fault_prefix}_UNAVAILABLE') from None


def _text(value):
    return value.decode('utf-8') if isinstance(value, (bytes, bytearray)) else value


# --------------------------------------------------------------------------- Cache

class MemoryCache:
    """Thread-safe LRU with entry-count, total-byte and per-entry limits."""

    def __init__(self, max_entries=10000, max_bytes=64 * 1024 * 1024, clock=None):
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self.clock = clock
        self._items = OrderedDict()  # key -> (text, size, expires)
        self._bytes = 0
        self._lock = threading.Lock()

    def _now(self):
        return (self.clock or _monotonic)()

    def _remove(self, key):
        item = self._items.pop(key, None)
        if item is not None:
            self._bytes -= item[1]
        return item

    def _live(self, key, now):
        item = self._items.get(key)
        if item is not None and item[2] is not None and item[2] <= now:
            self._remove(key)
            return None
        return item

    def get(self, key):
        with self._lock:
            now = self._now()
            item = self._live(key, now)
            if item is None:
                return None
            self._items.move_to_end(key)
            return item[0], None if item[2] is None else item[2] - now

    def put(self, key, text, ttl, only_if_absent=False):
        size = len(key.encode('utf-8')) + len(text.encode('utf-8'))
        if size > self.max_bytes:
            raise PatternFault('Cache value exceeds the cache byte capacity', 'CACHE_VALUE_TOO_LARGE')
        with self._lock:
            now = self._now()
            if only_if_absent and self._live(key, now) is not None:
                return False
            self._remove(key)
            self._items[key] = (text, size, now + ttl if ttl else None)
            self._bytes += size
            while len(self._items) > self.max_entries or self._bytes > self.max_bytes:
                oldest = next(iter(self._items))
                self._remove(oldest)
            return True

    def delete(self, key):
        with self._lock:
            return self._live(key, self._now()) is not None and self._remove(key) is not None

    def stats(self):
        with self._lock:
            return {'entries': len(self._items), 'bytes': self._bytes}

    def clear(self):
        with self._lock:
            self._items.clear()
            self._bytes = 0


def _env_limit(name, default, minimum, maximum):
    try:
        value = int(os.environ.get(name) or default)
    except ValueError:
        value = default
    return min(max(value, minimum), maximum)


MEMORY_CACHE = MemoryCache(_env_limit('MINA_CACHE_MAX_ENTRIES', 10000, 1, 1_000_000),
                           _env_limit('MINA_CACHE_MAX_BYTES', 64 * 1024 * 1024, 1024, 4 * 1024 ** 3))


def _cache_identity(cfg, fault='CACHE_CONFIGURATION'):
    namespace = _name(cfg, 'cacheNamespace', 'Cache namespace', fault, default='default')
    key = _name(cfg, 'cacheKey', 'Cache key', fault, limit=1024)
    return namespace, key, f'{_scope(cfg)}\x1f{namespace}\x1f{key}', f'mina:cache:{_scope(cfg)}:{namespace}:{key}'


def _encode_value(value, limit):
    try:
        text = dumps_exact(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    except (TypeError, ValueError) as error:
        raise PatternFault('Cache values must be JSON values. Map binary content as Base64 text.', 'CACHE_CONFIGURATION') from error
    if len(text.encode('utf-8')) > limit:
        raise PatternFault(f'Cache value exceeds {limit} bytes', 'CACHE_VALUE_TOO_LARGE', {'maxValueBytes': limit})
    return text


def _cache_sync(operation, cfg, value=None):
    namespace, key, memory_key, redis_key = _cache_identity(cfg)
    store = _store(cfg, 'cacheStore', 'CACHE_CONFIGURATION', 'Cache store')
    if operation == 'cache_put':
        ttl = _number(cfg, 'ttlSeconds', 300, 0, 31536000, 'CACHE_CONFIGURATION')
        limit = _number(cfg, 'maxValueBytes', 1024 * 1024, 1, 16 * 1024 * 1024, 'CACHE_CONFIGURATION', whole=True)
        only_if_absent = _boolean(cfg.get('onlyIfAbsent'), 'onlyIfAbsent', 'CACHE_CONFIGURATION')
        text = _encode_value(value, limit)
        if store == 'memory':
            stored = MEMORY_CACHE.put(memory_key, text, ttl, only_if_absent)
        else:
            client = _redis(cfg, 'CACHE')
            try:
                args = {'px': max(1, math.ceil(ttl * 1000))} if ttl else {}
                stored = bool(client.set(redis_key, text.encode('utf-8'), nx=only_if_absent, **args))
            except Exception:
                raise PatternFault('Redis cache is unavailable', 'CACHE_UNAVAILABLE') from None
        return {'stored': stored, 'key': key, 'namespace': namespace,
                'expiresAt': _iso(_wall() + ttl) if stored and ttl else None}
    if operation == 'cache_delete':
        if store == 'memory':
            deleted = MEMORY_CACHE.delete(memory_key)
        else:
            try:
                deleted = bool(_redis(cfg, 'CACHE').delete(redis_key))
            except PatternFault:
                raise
            except Exception:
                raise PatternFault('Redis cache is unavailable', 'CACHE_UNAVAILABLE') from None
        return {'deleted': deleted, 'key': key, 'namespace': namespace}
    if store == 'memory':
        found = MEMORY_CACHE.get(memory_key)
    else:
        client = _redis(cfg, 'CACHE')
        try:
            pipeline = client.pipeline()
            pipeline.get(redis_key)
            pipeline.pttl(redis_key)
            raw, remaining = pipeline.execute()
        except Exception:
            raise PatternFault('Redis cache is unavailable', 'CACHE_UNAVAILABLE') from None
        found = None if raw is None else (_text(raw), remaining / 1000 if isinstance(remaining, int) and remaining >= 0 else None)
    if found is None:
        return {'hit': False, 'value': None, 'key': key, 'namespace': namespace, 'expiresAt': None}
    try:
        value = loads_exact(found[0])
    except ValueError:
        raise PatternFault('Cached value is not valid JSON', 'CACHE_UNAVAILABLE') from None
    return {'hit': True, 'value': value, 'key': key, 'namespace': namespace,
            'expiresAt': _iso(_wall() + found[1]) if found[1] is not None else None}


# --------------------------------------------------------------------------- Rate limit

def bucket_step(tokens, last, now, rate, burst, cost, max_wait, refund=False):
    """One token-bucket reservation. The Redis Lua script mirrors this function.

    Tokens may go negative: a reservation that must wait claims its future
    token immediately, so waiters are served in arrival order (FIFO) and the
    admitted rate can never exceed ``rate`` after the initial ``burst``.
    Returns (allowed, wait_seconds, new_tokens, new_last).
    """
    if tokens is None or last is None:
        tokens, last = float(burst), now
    tokens = min(float(burst), tokens + max(0.0, now - last) * rate)
    if refund:
        return True, 0.0, min(float(burst), tokens + cost), now
    deficit = cost - tokens
    wait = deficit / rate if deficit > 0 else 0.0
    if wait > max_wait:
        return False, wait, tokens, now
    return True, wait, tokens - cost, now


RATE_LIMIT_LUA = """
if redis.replicate_commands then redis.replicate_commands() end
local rate = tonumber(ARGV[1])
local burst = tonumber(ARGV[2])
local cost = tonumber(ARGV[3])
local max_wait = tonumber(ARGV[4])
local refund = ARGV[5] == '1'
local clock = redis.call('TIME')
local now = tonumber(clock[1]) + tonumber(clock[2]) / 1000000
local state = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(state[1])
local last = tonumber(state[2])
if tokens == nil or last == nil then tokens = burst; last = now end
tokens = math.min(burst, tokens + math.max(0, now - last) * rate)
local allowed = 1
local wait = 0
if refund then
  tokens = math.min(burst, tokens + cost)
else
  local deficit = cost - tokens
  if deficit > 0 then wait = deficit / rate end
  if wait > max_wait then allowed = 0 else tokens = tokens - cost end
end
redis.call('HSET', KEYS[1], 'tokens', tostring(tokens), 'ts', tostring(now))
redis.call('PEXPIRE', KEYS[1], math.ceil(((burst - tokens) / rate + 1) * 1000))
return {allowed, tostring(wait), tostring(tokens)}
"""


class MemoryRateLimiter:
    """Thread-safe token buckets shared by every job of an application."""

    def __init__(self, max_keys=100000, clock=None):
        self.max_keys = max_keys
        self.clock = clock
        self._buckets = {}  # key -> [tokens, last, rate, burst]
        self._lock = threading.Lock()

    def _now(self):
        return (self.clock or _monotonic)()

    def reserve(self, key, rate, burst, cost, max_wait, refund=False):
        with self._lock:
            now = self._now()
            bucket = self._buckets.get(key)
            if bucket is None:
                if refund:
                    return True, 0.0, float(burst)
                if len(self._buckets) >= self.max_keys:
                    # Drop buckets that have refilled completely; they hold no state.
                    for name, (tokens, last, old_rate, old_burst) in list(self._buckets.items()):
                        if tokens + (now - last) * old_rate >= old_burst:
                            del self._buckets[name]
                    if len(self._buckets) >= self.max_keys:
                        raise PatternFault('Rate limiter key capacity exceeded', 'RATE_LIMIT_UNAVAILABLE')
                bucket = self._buckets[key] = [None, None, rate, burst]
            allowed, wait, tokens, last = bucket_step(bucket[0], bucket[1], now, rate, burst, cost, max_wait, refund)
            bucket[:] = [tokens, last, rate, burst]
            return allowed, wait, tokens

    def clear(self):
        with self._lock:
            self._buckets.clear()


MEMORY_LIMITER = MemoryRateLimiter()


def _redis_reserve(client, key, rate, burst, cost, max_wait, refund=False):
    result = client.eval(RATE_LIMIT_LUA, 1, key, repr(rate), repr(float(burst)), repr(float(cost)),
                         repr(float(max_wait)), '1' if refund else '0')
    allowed, wait, tokens = result
    return int(allowed) == 1, float(_text(wait)), float(_text(tokens))


async def _rate_limit(cfg):
    fault = 'RATE_LIMIT_CONFIGURATION'
    name = _name(cfg, 'rateLimitKey', 'Rate limit key', fault, default='default', limit=512)
    rate = _number(cfg, 'ratePerSecond', None, 1e-6, 1e6, fault)
    if rate is None:
        raise PatternFault('ratePerSecond is required', fault)
    burst = _number(cfg, 'burst', max(1, math.ceil(rate)), 1, 1_000_000, fault, whole=True)
    cost = _number(cfg, 'cost', 1, 1, burst, fault, whole=True)
    mode = str(cfg.get('rateLimitMode') or 'wait').strip().lower()
    if mode not in ('wait', 'reject'):
        raise PatternFault('rateLimitMode must be wait or reject', fault)
    max_wait = _number(cfg, 'maxWaitSeconds', 30, 0, 3600, fault) if mode == 'wait' else 0.0
    store = _store(cfg, 'rateLimitStore', fault, 'Rate limit store')
    if store == 'memory':
        key = (_scope(cfg), name)

        async def reserve(refund=False):
            return MEMORY_LIMITER.reserve(key, rate, burst, cost, max_wait, refund)
    else:
        client = _redis(cfg, 'RATE_LIMIT')
        key = f'mina:rate:{_scope(cfg)}:{name}'

        async def reserve(refund=False):
            try:
                return await asyncio.to_thread(_redis_reserve, client, key, rate, burst, cost, max_wait, refund)
            except PatternFault:
                raise
            except Exception:
                raise PatternFault('Distributed rate limiter is unavailable', 'RATE_LIMIT_UNAVAILABLE') from None
    allowed, wait, tokens = await reserve()
    if not allowed:
        retry_ms = max(1, math.ceil(wait * 1000))
        raise PatternFault(f'Rate limit exceeded for {name}; retry after {retry_ms} ms', 'RATE_LIMITED', {
            'key': name, 'retryAfterSeconds': retry_ms / 1000, 'retryAfterMilliseconds': retry_ms,
            'ratePerSecond': rate, 'burst': burst, 'mode': mode})
    if wait > 0:
        try:
            await asyncio.sleep(wait)
        except asyncio.CancelledError:
            # Return the reserved token so a cancelled job never consumes capacity.
            try:
                await asyncio.shield(reserve(refund=True))
            except Exception:
                pass
            raise
    return {'allowed': True, 'key': name, 'mode': mode, 'store': store,
            'waitedMilliseconds': round(wait * 1000, 3), 'remainingTokens': round(max(tokens, 0.0), 6)}


# --------------------------------------------------------------------------- Claim check

_TICKET_ID = re.compile(r'[0-9a-f]{32}')


def _claim_content(cfg, payload):
    limit = _number(cfg, 'maxBytes', 16 * 1024 * 1024, 1, 256 * 1024 * 1024, 'CLAIM_CHECK_CONFIGURATION', whole=True)
    encoded = cfg.get('contentBase64')
    if encoded not in (None, ''):
        if not isinstance(encoded, str) or len(encoded) > 4 * ((limit + 2) // 3) + 4:
            raise PatternFault('Claim payload exceeds the configured byte limit', 'CLAIM_CHECK_CONFIGURATION')
        try:
            content = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise PatternFault('contentBase64 must be valid Base64', 'CLAIM_CHECK_CONFIGURATION') from None
        kind = 'binary'
    elif isinstance(payload, (bytes, bytearray, memoryview)):
        content, kind = bytes(payload), 'binary'
    elif isinstance(payload, str):
        content, kind = payload.encode('utf-8'), 'text'
    else:
        try:
            content = dumps_exact(payload, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
        except (TypeError, ValueError) as error:
            raise PatternFault('Claim payload must be JSON, text or Base64 bytes', 'CLAIM_CHECK_CONFIGURATION') from error
        kind = 'json'
    if len(content) > limit:
        raise PatternFault('Claim payload exceeds the configured byte limit', 'CLAIM_CHECK_CONFIGURATION',
                           {'maxBytes': limit, 'size': len(content)})
    return content, kind, limit


def _claim_ticket(value):
    ticket = value
    if isinstance(ticket, (bytes, bytearray)):
        ticket = ticket.decode('utf-8', 'replace')
    if isinstance(ticket, str):
        try:
            ticket = loads_exact(ticket)
        except ValueError:
            raise PatternFault('Claim check ticket must be a ticket object', 'CLAIM_CHECK_INVALID_TICKET') from None
    if isinstance(ticket, dict) and 'sha256' not in ticket and isinstance(ticket.get('ticket'), dict):
        ticket = ticket['ticket']  # The complete Claim Check Store output.
    if not isinstance(ticket, dict):
        raise PatternFault('Claim check ticket must be a ticket object', 'CLAIM_CHECK_INVALID_TICKET')
    ticket_id = ticket.get('id')
    # Ticket IDs are generated hex only, which also rules out path traversal.
    if not isinstance(ticket_id, str) or not _TICKET_ID.fullmatch(ticket_id):
        raise PatternFault('Claim check ticket ID is invalid', 'CLAIM_CHECK_INVALID_TICKET')
    if ticket.get('store') not in ('directory', 's3', 'cache'):
        raise PatternFault('Claim check ticket store is invalid', 'CLAIM_CHECK_INVALID_TICKET')
    digest = ticket.get('sha256')
    if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
        raise PatternFault('Claim check ticket checksum is invalid', 'CLAIM_CHECK_INVALID_TICKET')
    size = ticket.get('size')
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise PatternFault('Claim check ticket size is invalid', 'CLAIM_CHECK_INVALID_TICKET')
    return ticket


def _claim_directory(cfg):
    raw = cfg.get('claimDirectory') or os.environ.get('MINA_CLAIM_CHECK_DIR') or (
        Path(os.environ.get('MINA_DATA_DIR') or Path.home() / '.mina') / 'claim-check')
    if not isinstance(raw, (str, Path)) or '\x00' in str(raw):
        raise PatternFault('Claim directory must be a path', 'CLAIM_CHECK_CONFIGURATION')
    try:
        directory = Path(raw).expanduser()
        directory.mkdir(parents=True, exist_ok=True)
        return directory.resolve(strict=True)
    except OSError:
        raise PatternFault('Claim directory is unavailable', 'CLAIM_CHECK_STORE') from None


def _claim_paths(directory, ticket_id):
    data, meta = directory / f'{ticket_id}.claim', directory / f'{ticket_id}.claim.json'
    for path in (data, meta):
        if path.parent != directory or path.is_symlink():
            raise PatternFault('Claim check path is outside the claim directory', 'CLAIM_CHECK_INVALID_TICKET')
    return data, meta


def _atomic_write(path, content):
    temporary = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0), 0o600)
    try:
        with os.fdopen(descriptor, 'wb') as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise


def _verify(ticket, metadata, content):
    digest = hashlib.sha256(content).hexdigest()
    if (metadata.get('sha256') != ticket['sha256'] or digest != ticket['sha256']
            or len(content) != ticket['size'] or metadata.get('size') != ticket['size']):
        raise PatternFault('Claim payload failed its integrity check', 'CLAIM_CHECK_INTEGRITY',
                           {'id': ticket['id'], 'expectedSha256': ticket['sha256'], 'actualSha256': digest})


def _expired(metadata):
    expires = metadata.get('expiresEpoch')
    return isinstance(expires, (int, float)) and not isinstance(expires, bool) and _wall() >= expires


def _not_found(ticket, reason='was not found'):
    return PatternFault(f'Claim {ticket["id"]} {reason}', 'CLAIM_CHECK_NOT_FOUND', {'id': ticket['id']})


def _claim_cache_cfg(cfg, ticket_id, ttl=None):
    settings = {'cacheStore': cfg.get('cacheStore'), 'redisUrl': cfg.get('redisUrl'),
                'redisTimeoutSeconds': cfg.get('redisTimeoutSeconds'), '_patternScope': cfg.get('_patternScope'),
                'cacheNamespace': 'mina-claim-check', 'cacheKey': ticket_id,
                'maxValueBytes': 16 * 1024 * 1024}
    if ttl is not None:
        settings['ttlSeconds'] = ttl
    return settings


def _s3_client(cfg):
    from .platform_connectors import _aws
    return _aws('s3', cfg)


def _s3_key(cfg, ticket_id):
    prefix = str(cfg.get('objectPrefix') if cfg.get('objectPrefix') is not None else 'mina-claim-check/')
    if len(prefix) > 512 or '\x00' in prefix:
        raise PatternFault('objectPrefix must be at most 512 characters', 'CLAIM_CHECK_CONFIGURATION')
    return prefix + ticket_id


def _s3_missing(error):
    code = str(((getattr(error, 'response', None) or {}).get('Error') or {}).get('Code') or '')
    return code in ('NoSuchKey', '404', 'NotFound')


def _claim_sync(operation, cfg, payload):
    fault = 'CLAIM_CHECK_CONFIGURATION'
    if operation == 'claim_check_store':
        store = str(cfg.get('claimStore') or 'directory').strip().lower()
        if store not in ('directory', 's3', 'cache'):
            raise PatternFault('claimStore must be directory, s3 or cache', fault)
        ttl = _number(cfg, 'ttlSeconds', 86400, 0, 31536000, fault)
        content, kind, _ = _claim_content(cfg, payload)
        ticket_id = uuid.uuid4().hex
        expires = _wall() + ttl if ttl else None
        content_type = cfg.get('contentType')
        content_type = str(content_type)[:255] if content_type not in (None, '') else None
        digest = hashlib.sha256(content).hexdigest()
        metadata = {'id': ticket_id, 'size': len(content), 'sha256': digest, 'expiresEpoch': expires,
                    'contentKind': kind, 'contentType': content_type}
        if store == 'directory':
            data, meta = _claim_paths(_claim_directory(cfg), ticket_id)
            try:
                _atomic_write(data, content)
                # Metadata is the commit marker: a claim without it does not exist.
                _atomic_write(meta, json.dumps(metadata).encode('utf-8'))
            except OSError:
                for path in (meta, data):
                    try:
                        path.unlink()
                    except OSError:
                        pass
                raise PatternFault('Claim directory could not be written', 'CLAIM_CHECK_STORE') from None
        elif store == 's3':
            bucket = _name(cfg, 'bucket', 'S3 bucket', fault)
            try:
                client = _s3_client(cfg)
                client.put_object(Bucket=bucket, Key=_s3_key(cfg, ticket_id), Body=content,
                                  ContentType=content_type or 'application/octet-stream',
                                  Metadata={'mina-sha256': digest, 'mina-size': str(len(content)), 'mina-kind': kind,
                                            'mina-expires': '' if expires is None else repr(expires)})
            except PatternFault:
                raise
            except Exception as error:
                raise PatternFault(f'S3 claim store failed: {type(error).__name__}', 'CLAIM_CHECK_STORE') from error
        else:
            entry = {'meta': metadata, 'data': base64.b64encode(content).decode('ascii')}
            settings = _claim_cache_cfg(cfg, ticket_id, ttl)
            try:
                _cache_sync('cache_put', settings, entry)
            except PatternFault as error:
                raise PatternFault(f'Cache claim store failed: {error}', 'CLAIM_CHECK_STORE', error.details) from error
        ticket = {'id': ticket_id, 'store': store, 'size': len(content), 'sha256': digest, 'expires': _iso(expires),
                  'contentKind': kind, 'contentType': content_type}
        return {'ticket': ticket, 'id': ticket_id}

    ticket = _claim_ticket(cfg.get('ticket') if cfg.get('ticket') not in (None, '') else payload)
    store = str(cfg.get('claimStore') or ticket['store']).strip().lower()
    if store != ticket['store']:
        raise PatternFault(f'The ticket belongs to the {ticket["store"]} store, not {store}', 'CLAIM_CHECK_INVALID_TICKET')
    remove = operation == 'claim_check_delete' or _boolean(cfg.get('deleteOnRetrieve'), 'deleteOnRetrieve', fault)
    content = None
    if store == 'directory':
        data, meta = _claim_paths(_claim_directory(cfg), ticket['id'])
        try:
            metadata = json.loads(meta.read_bytes())
        except FileNotFoundError:
            if operation == 'claim_check_delete':
                return {'deleted': False, 'id': ticket['id']}
            raise _not_found(ticket) from None
        except (OSError, ValueError):
            raise PatternFault('Claim metadata is unreadable', 'CLAIM_CHECK_STORE') from None
        if not isinstance(metadata, dict):
            raise PatternFault('Claim metadata is unreadable', 'CLAIM_CHECK_STORE')

        def discard():
            for path in (meta, data):
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
        if operation == 'claim_check_delete':
            discard()
            return {'deleted': True, 'id': ticket['id']}
        if _expired(metadata):
            discard()
            raise _not_found(ticket, 'has expired')
        try:
            with data.open('rb') as handle:
                content = handle.read(ticket['size'] + 1)
        except FileNotFoundError:
            raise _not_found(ticket) from None
        except OSError:
            raise PatternFault('Claim payload is unreadable', 'CLAIM_CHECK_STORE') from None
        _verify(ticket, metadata, content)
        if remove:
            discard()
    elif store == 's3':
        bucket = _name(cfg, 'bucket', 'S3 bucket', fault)
        key = _s3_key(cfg, ticket['id'])
        try:
            client = _s3_client(cfg)
            if operation == 'claim_check_delete':
                client.delete_object(Bucket=bucket, Key=key)
                return {'deleted': True, 'id': ticket['id']}
            try:
                result = client.get_object(Bucket=bucket, Key=key)
            except Exception as error:
                if _s3_missing(error):
                    raise _not_found(ticket) from None
                raise
            raw = result.get('Metadata') or {}
            expires = raw.get('mina-expires')
            metadata = {'sha256': raw.get('mina-sha256'), 'size': int(raw['mina-size']) if str(raw.get('mina-size', '')).isdigit() else None,
                        'contentKind': raw.get('mina-kind'), 'contentType': result.get('ContentType'),
                        'expiresEpoch': float(expires) if expires else None}
            if _expired(metadata):
                client.delete_object(Bucket=bucket, Key=key)
                raise _not_found(ticket, 'has expired')
            with result['Body'] as stream:
                content = stream.read(ticket['size'] + 1)
            _verify(ticket, metadata, content)
            if remove:
                client.delete_object(Bucket=bucket, Key=key)
        except PatternFault:
            raise
        except Exception as error:
            raise PatternFault(f'S3 claim store failed: {type(error).__name__}', 'CLAIM_CHECK_STORE') from error
    else:
        settings = _claim_cache_cfg(cfg, ticket['id'])
        try:
            if operation == 'claim_check_delete':
                return {'deleted': _cache_sync('cache_delete', settings)['deleted'], 'id': ticket['id']}
            found = _cache_sync('cache_get', settings)
        except PatternFault as error:
            raise PatternFault(f'Cache claim store failed: {error}', 'CLAIM_CHECK_STORE') from error
        entry = found['value'] if found['hit'] else None
        if not isinstance(entry, dict) or not isinstance(entry.get('meta'), dict):
            raise _not_found(ticket)
        metadata = entry['meta']
        if _expired(metadata):
            raise _not_found(ticket, 'has expired')
        try:
            content = base64.b64decode(entry.get('data') or '', validate=True)
        except (binascii.Error, ValueError, TypeError):
            content = b''
        _verify(ticket, metadata, content)
        if remove:
            _cache_sync('cache_delete', settings)
    kind = metadata.get('contentKind') or ticket.get('contentKind') or 'binary'
    output = {'id': ticket['id'], 'size': len(content), 'sha256': ticket['sha256'], 'contentKind': kind,
              'contentType': metadata.get('contentType'), 'deleted': remove, 'payload': None, 'contentBase64': None}
    try:
        if kind == 'json':
            output['payload'] = loads_exact(content.decode('utf-8'))
        elif kind == 'text':
            output['payload'] = content.decode('utf-8')
        else:
            output['contentBase64'] = base64.b64encode(content).decode('ascii')
    except (UnicodeDecodeError, ValueError):
        raise PatternFault('Claim payload does not match its recorded content kind', 'CLAIM_CHECK_INTEGRITY') from None
    return output


# --------------------------------------------------------------------------- Resequencer

_RESEQUENCE_TABLES = (
    'CREATE TABLE IF NOT EXISTS resequence_groups (namespace TEXT, key TEXT, next_seq INTEGER, gap_seq INTEGER, '
    'gap_since DOUBLE PRECISION, updated DOUBLE PRECISION, PRIMARY KEY(namespace,key))',
    'CREATE TABLE IF NOT EXISTS resequence_items (namespace TEXT, key TEXT, seq INTEGER, payload TEXT, '
    'PRIMARY KEY(namespace,key,seq))',
)


def _sequence(value, label):
    try:
        if isinstance(value, bool) or value is None:
            raise ValueError
        if isinstance(value, int):
            number = value
        elif isinstance(value, str):
            text = value.strip()
            if not re.fullmatch(r'\d{1,16}', text):
                raise ValueError
            number = int(text)
        else:
            # Floats and exact decimals are accepted only when integral.
            from decimal import Decimal
            exact = Decimal(str(value))
            if not exact.is_finite() or exact != exact.to_integral_value():
                raise ValueError
            number = int(exact)
    except (TypeError, ValueError, OverflowError, ArithmeticError):
        raise PatternFault(f'{label} must be a whole number', 'RESEQUENCE_CONFIGURATION') from None
    if not 0 <= number <= MAX_SAFE_INTEGER:
        raise PatternFault(f'{label} must be between 0 and {MAX_SAFE_INTEGER}', 'RESEQUENCE_CONFIGURATION')
    return number


def _resequence_sync(cfg, payload):
    import sqlite3
    from .message_state import _connection, _encode

    fault = 'RESEQUENCE_CONFIGURATION'
    action = str(cfg.get('action') or 'submit').strip().lower()
    if action not in ('submit', 'release_expired', 'flush'):
        raise PatternFault('Resequence action must be submit, release_expired or flush', fault)
    if str(cfg.get('stateBackend') or 'sqlite') != 'sqlite':
        raise PatternFault('Resequence uses the SQLite message-state file', fault)
    namespace = f"{_scope(cfg)}:{_name(cfg, 'namespace', 'Resequence namespace', fault, default='default')}"
    key = _name(cfg, 'correlationKey', 'Correlation key', fault, limit=512)
    first = _sequence(cfg.get('firstSequence', 1) if cfg.get('firstSequence') not in (None, '') else 1, 'firstSequence')
    capacity = _number(cfg, 'maxBuffered', 1000, 1, 10000, fault, whole=True)
    capacity_bytes = _number(cfg, 'maxBufferedBytes', 64 * 1024 * 1024, 1024, 1024 ** 3, fault, whole=True)
    timeout = _number(cfg, 'gapTimeoutSeconds', 300, 0.001, 86400, fault)
    retention = _number(cfg, 'groupRetentionSeconds', 604800, 60, 31536000, fault)
    sequence = _sequence(cfg.get('sequenceNumber'), 'sequenceNumber') if action == 'submit' else None
    body = None
    if action == 'submit':
        try:
            body = _encode(payload)
        except (TypeError, ValueError) as error:
            raise PatternFault(f'Resequenced payload is invalid: {error}', fault) from error
    try:
        db, _shared = _connection({'stateFile': cfg.get('stateFile')})
    except (OSError, ValueError, sqlite3.Error) as error:
        raise PatternFault('Resequence state is unavailable', 'RESEQUENCE_STORE') from error
    try:
        for statement in _RESEQUENCE_TABLES:
            db.execute(statement)
        db.execute('BEGIN IMMEDIATE')
        now = _wall()
        row = db.execute('SELECT next_seq,gap_seq,gap_since FROM resequence_groups WHERE namespace=? AND key=?',
                         (namespace, key)).fetchone()
        if row is None:
            next_seq, gap_seq, gap_since = first, None, None
            db.execute('INSERT INTO resequence_groups VALUES (?,?,?,?,?,?)', (namespace, key, first, None, None, now))
        else:
            next_seq, gap_seq, gap_since = row
        released, skipped = [], []

        def buffered():
            return db.execute('SELECT COUNT(*),COALESCE(SUM(length(CAST(payload AS BLOB))),0) FROM resequence_items '
                              'WHERE namespace=? AND key=?', (namespace, key)).fetchone()

        def release_run():
            nonlocal next_seq
            start = next_seq
            for seq, text in db.execute('SELECT seq,payload FROM resequence_items WHERE namespace=? AND key=? AND seq>=? '
                                        'ORDER BY seq LIMIT ?', (namespace, key, next_seq, capacity + 1)).fetchall():
                if seq != next_seq:
                    break
                released.append({'sequence': seq, 'payload': loads_exact(text)})
                next_seq += 1
            if next_seq != start:
                db.execute('DELETE FROM resequence_items WHERE namespace=? AND key=? AND seq<?', (namespace, key, next_seq))

        def skip_gap():
            nonlocal next_seq
            lowest = db.execute('SELECT MIN(seq) FROM resequence_items WHERE namespace=? AND key=?', (namespace, key)).fetchone()[0]
            if lowest is None:
                return False
            if lowest > next_seq:
                skipped.append({'from': next_seq, 'to': lowest - 1})
                next_seq = lowest
            release_run()
            return True

        def gap_expired():
            # The stored gap time belongs to one missing number; a released run opens a new gap.
            return gap_seq == next_seq and gap_since is not None and now - gap_since >= timeout

        timed_out = duplicate = late = False
        if action == 'submit':
            if sequence >= next_seq and db.execute('SELECT 1 FROM resequence_items WHERE namespace=? AND key=? AND seq=?',
                                                   (namespace, key, sequence)).fetchone():
                duplicate = True
            elif sequence >= next_seq:
                count, size = buffered()
                # The next expected number is released at once, so it never waits for space.
                full = sequence != next_seq and (count >= capacity or size + len(body.encode('utf-8')) > capacity_bytes)
                if full and gap_expired():
                    timed_out = True  # Free space by skipping the expired gap first.
                    skip_gap()
                    count, size = buffered()
                    full = sequence != next_seq and (count >= capacity or size + len(body.encode('utf-8')) > capacity_bytes)
                if sequence < next_seq:
                    late = True
                elif full:
                    raise PatternFault('Resequence buffer is full', 'RESEQUENCE_BUFFER_FULL', {
                        'correlationKey': key, 'buffered': count, 'nextSequence': next_seq,
                        'maxBuffered': capacity, 'maxBufferedBytes': capacity_bytes})
                else:
                    db.execute('INSERT INTO resequence_items VALUES (?,?,?,?)', (namespace, key, sequence, body))
            else:
                late = True
            release_run()
        if action == 'flush':
            while skip_gap():
                pass
        else:
            count, _size = buffered()
            if count and gap_expired():
                timed_out = True
                skip_gap()
        count, _size = buffered()
        if count:
            if gap_seq != next_seq or gap_since is None:
                gap_seq, gap_since = next_seq, now
        else:
            gap_seq, gap_since = None, None
        db.execute('UPDATE resequence_groups SET next_seq=?,gap_seq=?,gap_since=?,updated=? WHERE namespace=? AND key=?',
                   (next_seq, gap_seq, gap_since, now, namespace, key))
        # Forget idle, empty groups after their retention so state stays bounded.
        db.execute('DELETE FROM resequence_groups WHERE namespace=? AND updated<? AND NOT EXISTS (SELECT 1 FROM '
                   'resequence_items i WHERE i.namespace=resequence_groups.namespace AND i.key=resequence_groups.key)',
                   (namespace, now - retention))
        db.commit()
    except PatternFault:
        db.rollback()
        raise
    except (sqlite3.Error, OSError, ValueError) as error:
        db.rollback()
        raise PatternFault('Resequence state is unavailable, corrupt or busy', 'RESEQUENCE_STORE') from error
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()
    return {'correlationKey': key, 'released': released, 'records': [item['payload'] for item in released],
            'count': len(released), 'nextSequence': next_seq, 'buffered': count, 'duplicate': duplicate,
            'late': late, 'gapTimedOut': timed_out, 'skipped': skipped}


# --------------------------------------------------------------------------- Dispatch

async def execute(operation, cfg, payload=None):
    if operation in CACHE_OPERATIONS:
        value = cfg['value'] if 'value' in cfg else payload
        if _store(cfg, 'cacheStore', 'CACHE_CONFIGURATION', 'Cache store') == 'memory':
            return _cache_sync(operation, cfg, value)
        return await asyncio.to_thread(_cache_sync, operation, cfg, value)
    if operation == 'rate_limit':
        return await _rate_limit(cfg)
    if operation in CLAIM_OPERATIONS:
        return await asyncio.to_thread(_claim_sync, operation, cfg, payload)
    if operation == 'resequence':
        return await asyncio.to_thread(_resequence_sync, cfg, payload)
    raise PatternFault(f'Unsupported integration pattern operation {operation}', 'InvalidInputException')
