"""Backup endpoints for outbound HTTP connections: failover and round robin.

A shared HTTP connection may list backup base URLs. When an endpoint cannot be
reached, or answers with a failover status, it is suspended and the request
goes to the next one. The suspension grows with every further failure (initial
time × factor, up to a maximum) and ends early when the endpoint works again.

Writes are repeated on another endpoint only when the first one certainly did
not process them (no connection, or its circuit breaker is open), when they
carry an ``Idempotency-Key``, or when the connection allows retrying writes.

Suspensions live in the runtime process.
"""
from __future__ import annotations

import threading
import time
import urllib.parse

MAX_ENDPOINTS = 20
_LOCK = threading.Lock()
_STATE: dict[tuple, dict] = {}  # (group, endpoint) -> {until, seconds, failures, error}
_TURN: dict[tuple, int] = {}


def _label(url):
    parts = urllib.parse.urlsplit(url)
    return f'{parts.scheme}://{parts.netloc.rsplit("@", 1)[-1]}{parts.path.rstrip("/")}'


def endpoints(cfg):
    """All base URLs, the primary first; empty when no backup is configured."""
    from .http_transport import HTTPFault, split_http_url
    raw = cfg.get('backupUrls')
    backups = raw if isinstance(raw, list) else str(raw or '').replace(',', '\n').splitlines()
    backups = [str(url).strip() for url in backups if str(url).strip()]
    if not backups:
        return []
    primary = str(cfg.get('baseUrl') or '').strip()
    if not primary:  # the connection names its endpoint by protocol, host and port
        secure = any(str(cfg.get(key)).lower() == 'true' for key in ('defaultConfidentiality', 'confidentiality', 'tlsEnabled'))
        scheme = 'https' if secure else cfg.get('scheme') or 'http'
        host = str(cfg.get('host') or 'localhost')
        host = f'[{host}]' if ':' in host and not host.startswith('[') else host
        primary = f'{scheme}://{host}:{cfg.get("port") or (443 if scheme == "https" else 80)}'
    result = list(dict.fromkeys([primary, *backups]))
    for url in result:
        parts = split_http_url(url)
        if parts.scheme not in ('http', 'https') or not parts.netloc:
            raise HTTPFault('Backup URLs must be absolute http or https URLs', 'HTTP_CONFIGURATION', 400)
    if len(result) > MAX_ENDPOINTS:
        raise HTTPFault(f'At most {MAX_ENDPOINTS} endpoints can be configured', 'HTTP_CONFIGURATION', 400)
    return result


def order(group, urls, mode, now=None):
    """Usable endpoints first (primary first, or the next in turn), then suspended ones by the time they return."""
    now = time.monotonic() if now is None else now
    with _LOCK:
        until = {url: _STATE.get((group, url), {}).get('until', 0) for url in urls}
        start = 0
        if mode == 'round_robin':
            start = _TURN.get(group, 0) % len(urls)
            _TURN[group] = start + 1
    turned = urls[start:] + urls[:start]
    return [url for url in turned if until[url] <= now] + sorted((url for url in turned if until[url] > now), key=until.get)


def suspend(group, url, initial, factor, maximum, error, now=None):
    now = time.monotonic() if now is None else now
    with _LOCK:
        state = _STATE.setdefault((group, url), {'until': 0, 'seconds': 0, 'failures': 0})
        if state['until'] <= now:  # one step per suspension, however many requests fail together
            state['seconds'] = min(maximum, state['seconds'] * factor if state['seconds'] else initial)
            state['until'] = now + state['seconds']
        state['failures'] += 1
        state['error'] = str(error)[:200]


def recovered(group, url):
    with _LOCK:
        _STATE.pop((group, url), None)


def snapshot():
    """Suspended endpoints for the runtime status report."""
    now = time.monotonic()
    with _LOCK:
        return [{'endpoint': _label(url), 'retryInSeconds': round(max(0, state['until'] - now), 1), 'failures': state['failures'],
                 'error': state.get('error', '')} for (_group, url), state in list(_STATE.items())[:100]]


def _effective(cfg):
    """The request as it will be sent, and whether it names an endpoint of its own.

    A structured request or an API contract can set the method, headers and address."""
    from .http_messages import request_config
    from .http_transport import split_http_url
    from .rest_contract import operation_config
    structured = request_config(cfg)
    moved = structured.get('baseUrl') != cfg.get('baseUrl')
    if structured.get('openApiDocument'):  # its address is the endpoint's base URL and the path of the contract
        return operation_config(structured), moved or bool(structured.get('callbackDelivery'))
    return structured, moved or bool(split_http_url(str(structured.get('url') or structured.get('path') or '')).scheme)


def balanced(cfg, urls, send):
    from .http_transport import HTTPFault, boolean, number
    try:
        effective, own_endpoint = _effective(cfg)
    except (ValueError, TypeError, KeyError):
        return send(cfg)  # reports what is wrong with the request
    if own_endpoint:
        return send(cfg)
    mode = str(cfg.get('loadBalancing') or 'failover')
    if mode not in ('failover', 'round_robin'):
        raise HTTPFault('Endpoint selection must be failover or round_robin', 'HTTP_CONFIGURATION', 400)
    initial = number(cfg, 'suspendSeconds', 30, 1, 86400)
    factor = number(cfg, 'suspendFactor', 2, 1, 100)
    maximum = max(initial, number(cfg, 'suspendMaximumSeconds', 600, 1, 86400))
    codes = cfg.get('failoverStatusCodes')
    codes = [code.strip() for code in str('502,503,504' if codes in (None, '') else codes).split(',') if code.strip()]
    if not all(code.isdigit() and 400 <= int(code) <= 599 for code in codes):
        raise HTTPFault('Failover status codes must be between 400 and 599', 'HTTP_CONFIGURATION', 400)
    statuses = {int(code) for code in codes}
    # Resource ID alone could repeat in another project of the same process.
    group = (str(cfg.get('_httpScope') or ''), str(cfg.get('resourceId') or ''), tuple(urls))
    method = 'GET' if cfg.get('operation') == 'sse_read' else str(effective.get('method') or 'GET').upper()
    repeatable = (method in ('GET', 'HEAD', 'OPTIONS', 'PUT', 'DELETE') or boolean(cfg.get('retryNonIdempotent'))
                  or any(str(name).lower() == 'idempotency-key' and str(value or '').strip()
                         for name, value in (effective.get('headers') or {}).items()))
    deadline = time.monotonic() + min(number(cfg, 'activityTimeoutSeconds', 180, 1), cfg.get('_remainingSeconds') or float('inf'))
    attempts = order(group, urls, mode)
    for index, url in enumerate(attempts):
        remaining = deadline - time.monotonic()
        last = index == len(attempts) - 1 or remaining < 1
        failure = result = None
        try:
            result = send({**cfg, 'baseUrl': url, '_remainingSeconds': max(1, remaining)})
            failed = isinstance(result, dict) and result.get('statusCode') in statuses
            reason = f'HTTP status {result.get("statusCode")}' if failed else ''
            safe = repeatable
        except HTTPFault as error:
            failure, reason = error, str(error)
            upstream = str(getattr(error, 'code', '') or '')
            failed = (error.fault_type in ('HTTP_CONNECTIVITY', 'HTTP_TIMEOUT', 'HTTP_CIRCUIT_OPEN') if not upstream
                      else upstream.isdigit() and int(upstream) in statuses)
            safe = repeatable or getattr(error, 'not_sent', False) or error.fault_type == 'HTTP_CIRCUIT_OPEN'
        if failed:
            if not getattr(failure, 'local_limit', False):  # this runtime's own connection limit says nothing about the endpoint
                suspend(group, url, initial, factor, maximum, reason)
            if safe and not last:
                continue
        else:
            recovered(group, url)
        if failure is not None:
            raise failure
        if isinstance(result, dict):
            result['endpoint'] = _label(url)
        return result
