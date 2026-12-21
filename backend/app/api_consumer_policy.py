"""API consumer keys, plans and lifecycle for hosted HTTP listeners.

Optional and additive. A listener applies a policy only when the worker
environment names a policy file in ``MINA_API_POLICY_FILE`` *and* that file
exists. Without it every request is handled exactly as before. The MINA
Control Plane writes the file for managed workers (localhost workers and both
data-plane agents); an exported engine run by hand can point the variable at a
policy file downloaded from the Control Plane console.

The policy names, per route (``"GET /orders/{id}"``):

* ``access`` - ``open`` (default) or ``key``: a ``key`` route needs a valid
  consumer key in the ``X-API-Key`` request header;
* ``state`` - ``active``, ``deprecated`` or ``retired``. Deprecated routes
  answer with ``Deprecation``/``Sunset``/``Link`` headers (RFC 9745, RFC
  8594); retired routes, and deprecated routes past a sunset that retires
  them, answer ``410 Gone``.

Consumer keys are stored as SHA-256 hashes only, with an optional expiry, the
routes they may call and plan limits (calls per minute, calls per UTC day),
enforced per worker process. The ``X-API-Key`` header is removed before the
request reaches the task, and keys are never logged or reported.

When ``MINA_API_USAGE_DIR`` is set too, call counts, errors and latency per
route and consumer are written there as small JSON files (atomic, bounded),
which the Control Plane or the data-plane agent collects.
"""
from __future__ import annotations

import atexit
import hashlib
import hmac
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from email.utils import format_datetime

POLICY_VARIABLE = 'MINA_API_POLICY_FILE'
USAGE_VARIABLE = 'MINA_API_USAGE_DIR'
KEY_HEADER = 'x-api-key'
FORMAT = 'mina-api-policy'
USAGE_FORMAT = 'mina-api-usage'
MAX_POLICY_BYTES = 4 * 1024 * 1024
MAX_ROUTES = 5000
MAX_KEYS = 20000
CHECK_SECONDS = 1.0
FLUSH_SECONDS = 15.0
MAX_USAGE_ROWS = 5000
MAX_PENDING_FILES = 500
STATES = ('active', 'deprecated', 'retired')

LOG = logging.getLogger('mina.http.api_policy')
_LOCK = threading.RLock()
_STATE = {'path': None, 'signature': None, 'policy': None, 'checked': 0.0, 'failed': False}
_COUNTERS: dict = {}   # key id -> [minute, minute count, day, day count]
_USAGE: dict = {}      # (route, api id, consumer id, key id) -> counters
_USAGE_META = {'since': None, 'thread': None, 'stop': None}


class _Policy:
    __slots__ = ('deployment', 'routes', 'keys')

    def __init__(self, deployment, routes, keys):
        self.deployment = deployment
        self.routes = routes
        self.keys = keys


def reset():
    """Forget the loaded policy, counters and pending usage (tests)."""
    with _LOCK:
        _STATE.update(path=None, signature=None, policy=None, checked=0.0, failed=False)
        _COUNTERS.clear()
        _USAGE.clear()
        _USAGE_META['since'] = None


def route_key(method, path):
    """``"GET /orders/{id}"``: HEAD shares the GET route, trailing slashes are ignored."""
    method = str(method or '').upper()
    path = '/' + str(path or '').strip('/')
    return ('GET' if method == 'HEAD' else method) + ' ' + path


def key_digest(value):
    return hashlib.sha256(str(value).encode('utf-8', 'surrogatepass')).hexdigest()


def _epoch(value):
    if value in (None, ''):
        return None
    if isinstance(value, bool):
        raise ValueError('Invalid time')
    if isinstance(value, (int, float)):
        return float(value)
    parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('Times need a timezone')
    return parsed.timestamp()


def _limit(value):
    if value in (None, ''):
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError('Limits must be whole numbers')
    return value


def parse_policy(document):
    """Validate a policy document; raises ValueError for anything unexpected."""
    if not isinstance(document, dict) or document.get('format') != FORMAT or document.get('version') != 1:
        raise ValueError('Not a version 1 MINA API policy')
    deployment = document.get('deploymentId')
    if deployment is not None and not isinstance(deployment, str):
        raise ValueError('Invalid deployment id')
    apis = document.get('apis') or []
    keys = document.get('keys') or []
    if not isinstance(apis, list) or not isinstance(keys, list) or len(apis) > MAX_ROUTES or len(keys) > MAX_KEYS:
        raise ValueError('Invalid API or key list')
    routes = {}
    for api in apis:
        if not isinstance(api, dict) or not isinstance(api.get('route'), str) or ' /' not in api['route']:
            raise ValueError('Invalid API route')
        method, _, path = api['route'].partition(' ')
        state = str(api.get('state') or 'active')
        if state not in STATES or api.get('access', 'open') not in ('open', 'key'):
            raise ValueError('Invalid API access or lifecycle state')
        link = str(api.get('link') or '')
        successor = str(api.get('successor') or '')
        if any(character in link + successor for character in '<>\r\n"'):
            raise ValueError('Invalid lifecycle link')
        routes[route_key(method, path)] = {
            'id': str(api.get('id') or ''), 'access': api.get('access', 'open'), 'state': state,
            'deprecatedAt': _epoch(api.get('deprecatedAt')), 'sunsetAt': _epoch(api.get('sunsetAt')),
            'retireAtSunset': api.get('retireAtSunset') is True, 'link': link, 'successor': successor}
    entries = {}
    for key in keys:
        if not isinstance(key, dict) or not isinstance(key.get('hash'), str) or len(key['hash']) != 64:
            raise ValueError('Invalid API key entry')
        allowed = key.get('routes', '*')
        if allowed != '*' and (not isinstance(allowed, list) or not all(isinstance(item, str) for item in allowed)):
            raise ValueError('Invalid API key routes')
        entries[key['hash'].lower()] = {
            'hash': key['hash'].lower(), 'id': str(key.get('id') or ''), 'consumerId': str(key.get('consumerId') or ''),
            'expiresAt': _epoch(key.get('expiresAt')),
            'routes': None if allowed == '*' else {route_key(*item.split(' ', 1)) for item in allowed if ' ' in item},
            'ratePerMinute': _limit(key.get('ratePerMinute')), 'dailyQuota': _limit(key.get('dailyQuota'))}
    return _Policy(deployment, routes, entries)


def _fault(message, fault_type, status, headers=None):
    from .http_transport import HTTPFault
    error = HTTPFault(message, fault_type, status)
    error.headers = dict(headers or {})
    return error


def current_policy():
    """The policy for this process, or None when no policy file is configured or present."""
    path = os.environ.get(POLICY_VARIABLE)
    if not path:
        return None
    now = time.monotonic()
    with _LOCK:
        if _STATE['path'] == path and now - _STATE['checked'] < CHECK_SECONDS:
            if _STATE['failed'] and _STATE['policy'] is None:
                raise _fault('API policy is unavailable', 'HTTP_CONFIGURATION', 503)
            return _STATE['policy']
        if _STATE['path'] != path:
            _STATE.update(path=path, signature=None, policy=None, failed=False)
        _STATE['checked'] = now
        try:
            status = os.stat(path)
        except FileNotFoundError:
            _STATE.update(signature=None, policy=None, failed=False)
            return None
        except OSError:
            status = None
        signature = None if status is None else (status.st_mtime_ns, status.st_size, getattr(status, 'st_ino', 0))
        if signature is not None and signature == _STATE['signature']:
            return _STATE['policy']
        try:
            if status is None or status.st_size > MAX_POLICY_BYTES:
                raise ValueError('API policy file is unreadable or too large')
            with open(path, 'rb') as handle:
                document = json.loads(handle.read(MAX_POLICY_BYTES + 1))
            policy = parse_policy(document)
            expected = os.environ.get('MINA_DEPLOYMENT_ID')
            if expected and policy.deployment and policy.deployment != expected:
                raise ValueError('API policy belongs to another deployment')
        except (OSError, ValueError, TypeError, RecursionError) as error:
            if not _STATE['failed']:
                LOG.error('Ignoring invalid API policy file: %s', type(error).__name__ if isinstance(error, OSError) else error)
            _STATE.update(signature=signature, failed=True)
            if _STATE['policy'] is None:
                raise _fault('API policy is unavailable', 'HTTP_CONFIGURATION', 503) from None
            return _STATE['policy']  # keep enforcing the last valid policy
        _STATE.update(signature=signature, policy=policy, failed=False)
        return policy


class Grant:
    """An admitted request: response headers to add and usage to record on completion."""
    __slots__ = ('route', 'api', 'consumer', 'key', 'headers', 'started')

    def __init__(self, route, api, consumer, key, headers):
        self.route, self.api, self.consumer, self.key, self.headers = route, api, consumer, key, headers
        self.started = time.monotonic()

    def apply(self, response_headers):
        """Add lifecycle and plan headers; a ``Link`` the task already set is kept."""
        for name, value in self.headers.items():
            existing = next((key for key in response_headers if str(key).lower() == name), None)
            if name == 'link' and existing is not None and response_headers[existing]:
                response_headers[existing] = f'{response_headers[existing]}, {value}'
            else:
                if existing is not None:
                    response_headers.pop(existing)
                response_headers[name] = value

    def finish(self, status):
        _record(self.route, self.api, self.consumer, self.key, int(status or 0),
                (time.monotonic() - self.started) * 1000.0)


def _strip_key(headers, pairs):
    headers.pop(KEY_HEADER, None)
    if pairs is not None:
        pairs[:] = [pair for pair in pairs if pair[0] != KEY_HEADER]


def admit(cfg, method, headers, pairs=None):
    """Apply the API policy to one request before its body is read.

    Returns None when no policy applies (the listener behaves as before), or a
    :class:`Grant`. Raises an HTTPFault for refused requests (401, 403, 410,
    429, or 503 for an unreadable policy)."""
    policy = current_policy()
    if policy is None:
        return None
    route = route_key(method, cfg.get('path'))
    api = policy.routes.get(route) or {}
    api_id = api.get('id') or ''
    now = time.time()
    out = {}
    state = api.get('state') or 'active'
    if state != 'active':
        out['deprecation'] = '@%d' % int(api.get('deprecatedAt') or now)
        if api.get('sunsetAt'):
            out['sunset'] = format_datetime(datetime.fromtimestamp(api['sunsetAt'], timezone.utc), usegmt=True)
        links = ([f'<{api["link"]}>; rel="deprecation"'] if api.get('link') else []) + \
                ([f'<{api["successor"]}>; rel="successor-version"'] if api.get('successor') else [])
        if links:
            out['link'] = ', '.join(links)
    presented = headers.get(KEY_HEADER)
    if isinstance(presented, list):
        _strip_key(headers, pairs)
        raise _fault('Send one X-API-Key header', 'HTTP_BAD_REQUEST', 400, out)
    key = None
    if presented is not None:
        digest = key_digest(presented)
        candidate = policy.keys.get(digest)
        if candidate is not None and hmac.compare_digest(candidate['hash'], digest):
            key = candidate
        _strip_key(headers, pairs)
    retired = state == 'retired' or (state == 'deprecated' and api.get('retireAtSunset') and api.get('sunsetAt')
                                      and now >= api['sunsetAt'])
    consumer, key_id = (key['consumerId'], key['id']) if key else ('', '')
    if retired:
        _record(route, api_id, consumer, key_id, 410, None, denied=True)
        raise _fault('This API has been retired', 'HTTP_GONE', 410, out)
    required = api.get('access') == 'key'
    if key is not None and ((key['expiresAt'] is not None and now >= key['expiresAt'])
                            or (key['routes'] is not None and route not in key['routes'])):
        if required:
            expired = key['expiresAt'] is not None and now >= key['expiresAt']
            _record(route, api_id, key['consumerId'], key['id'], 401 if expired else 403, None, denied=True)
            if expired:
                raise _fault('The API key has expired', 'HTTP_SECURITY', 401, out)
            raise _fault('This API key may not call this API', 'HTTP_SECURITY', 403, out)
        key = None  # open API: the call continues anonymously
        consumer, key_id = '', ''
    if required and key is None:
        _record(route, api_id, '', '', 401, None, denied=True)
        raise _fault('A valid API key is required in the X-API-Key header', 'HTTP_SECURITY', 401, out)
    if key is not None and (key['ratePerMinute'] is not None or key['dailyQuota'] is not None):
        _throttle(key, route, api_id, now, out)
    return Grant(route, api_id, consumer, key_id, out)


def _throttle(key, route, api_id, now, out):
    minute, day = int(now // 60), int(now // 86400)
    with _LOCK:
        counter = _COUNTERS.get(key['id'])
        if counter is None:
            if len(_COUNTERS) >= MAX_KEYS:
                for stale in [name for name, value in _COUNTERS.items() if value[2] != day or value[0] != minute][:MAX_KEYS // 2]:
                    _COUNTERS.pop(stale, None)
            counter = _COUNTERS[key['id']] = [minute, 0, day, 0]
        if counter[0] != minute:
            counter[0], counter[1] = minute, 0
        if counter[2] != day:
            counter[2], counter[3] = day, 0
        rate, quota = key['ratePerMinute'], key['dailyQuota']
        if quota is not None and counter[3] >= quota:
            refused = {**out, 'retry-after': str(max(1, int((day + 1) * 86400 - now))),
                       'ratelimit-limit': str(quota), 'ratelimit-remaining': '0'}
            message = 'Daily API quota exceeded'
        elif rate is not None and counter[1] >= rate:
            refused = {**out, 'retry-after': str(max(1, int((minute + 1) * 60 - now))),
                       'ratelimit-limit': str(rate), 'ratelimit-remaining': '0'}
            message = 'API rate limit exceeded'
        else:
            counter[1] += 1
            counter[3] += 1
            if rate is not None:
                out['ratelimit-limit'] = str(rate)
                out['ratelimit-remaining'] = str(max(0, rate - counter[1]))
            elif quota is not None:
                out['ratelimit-limit'] = str(quota)
                out['ratelimit-remaining'] = str(max(0, quota - counter[3]))
            return
    _record(route, api_id, key['consumerId'], key['id'], 429, None, denied=True, throttled=True)
    raise _fault(message, 'HTTP_RATE_LIMIT', 429, refused)


# ----------------------------------------------------------------- usage

def _record(route, api_id, consumer, key_id, status, latency_ms, *, denied=False, throttled=False):
    directory = os.environ.get(USAGE_VARIABLE)
    if not directory:
        return
    with _LOCK:
        if _USAGE_META['since'] is None:
            _USAGE_META['since'] = time.time()
        identity = (route, api_id, consumer, key_id)
        row = _USAGE.get(identity)
        if row is None:
            if len(_USAGE) >= MAX_USAGE_ROWS:
                identity = (route if len(_USAGE) < MAX_USAGE_ROWS * 2 else '(other)', api_id, '(other)', '')
                row = _USAGE.get(identity)
            if row is None:
                row = _USAGE[identity] = [0, 0, 0, 0, 0, 0, 0.0, 0.0, 0]
        row[0] += 1                                   # calls
        if denied:
            row[4] += 1                               # refused by the API policy
            if throttled:
                row[5] += 1
        elif status >= 500:
            row[3] += 1
        elif status >= 400:
            row[2] += 1
        else:
            row[1] += 1
        if latency_ms is not None:
            row[6] += latency_ms                      # latency sum
            row[7] = max(row[7], latency_ms)          # latency max
            row[8] += 1                               # timed calls
        _ensure_flusher()


def _ensure_flusher():
    thread = _USAGE_META['thread']
    if thread is not None and thread.is_alive():
        return
    stop = threading.Event()
    thread = threading.Thread(target=_flush_loop, args=(stop,), name='mina-api-usage', daemon=True)
    _USAGE_META.update(thread=thread, stop=stop)
    thread.start()


def flush_seconds():
    try:
        return min(300.0, max(1.0, float(os.environ.get('MINA_API_USAGE_FLUSH_SECONDS') or FLUSH_SECONDS)))
    except ValueError:
        return FLUSH_SECONDS


def _flush_loop(stop):
    while not stop.wait(flush_seconds()):
        try:
            flush_usage()
        except Exception:  # never let telemetry stop the worker
            LOG.exception('API usage could not be written')


def flush_usage():
    """Write pending usage as one JSON file; returns its path or None."""
    directory = os.environ.get(USAGE_VARIABLE)
    with _LOCK:
        if not directory or not _USAGE:
            return None
        rows, since = dict(_USAGE), _USAGE_META['since'] or time.time()
        _USAGE.clear()
        _USAGE_META['since'] = None
    try:
        os.makedirs(directory, exist_ok=True)
        pending = sum(1 for name in os.listdir(directory) if name.endswith('.json'))
        if pending >= MAX_PENDING_FILES:
            raise OSError('Too many uncollected API usage files')
        instance = ''.join(c for c in os.environ.get('MINA_INSTANCE_ID', '') if c.isalnum() or c in '-_')[:40] or 'worker'
        name = f'usage-{instance}-{os.getpid()}-{time.time_ns()}'
        document = {'format': USAGE_FORMAT, 'version': 1, 'deploymentId': os.environ.get('MINA_DEPLOYMENT_ID', ''),
                    'instanceId': instance, 'from': datetime.fromtimestamp(since, timezone.utc).isoformat(timespec='seconds'),
                    'to': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                    'rows': [{'route': route, 'apiId': api, 'consumerId': consumer, 'keyId': key, 'calls': row[0], 'ok': row[1],
                              'clientErrors': row[2], 'serverErrors': row[3], 'denied': row[4], 'throttled': row[5],
                              'latencySumMs': round(row[6], 3), 'latencyMaxMs': round(row[7], 3), 'timedCalls': row[8]}
                             for (route, api, consumer, key), row in rows.items()]}
        temporary = os.path.join(directory, name + '.tmp')
        with open(temporary, 'w', encoding='utf-8') as handle:
            json.dump(document, handle, separators=(',', ':'))
        target = os.path.join(directory, name + '.json')
        os.replace(temporary, target)
        return target
    except OSError:
        with _LOCK:  # keep the counts for the next attempt (bounded by MAX_USAGE_ROWS)
            for identity, row in rows.items():
                current = _USAGE.get(identity)
                if current is None:
                    if len(_USAGE) >= MAX_USAGE_ROWS:
                        continue
                    _USAGE[identity] = row
                else:
                    for index in range(8):
                        if index == 7:
                            current[7] = max(current[7], row[7])
                        else:
                            current[index] += row[index]
                    current[8] += row[8]
            _USAGE_META['since'] = min(_USAGE_META['since'] or since, since)
        return None


@atexit.register
def _flush_at_exit():
    try:
        flush_usage()
    except Exception:
        pass
