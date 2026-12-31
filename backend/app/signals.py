"""Correlated Wait and Notify between jobs of one application.

``signal_wait`` pauses a job until another job calls ``signal_notify`` with the
same signal key, or until its timeout. A notification sent before anyone waits
is kept for ``retainSeconds`` so the waiting job still receives it. This is the
Wait/Notify (or "wait for webhook") pattern: for example an order flow waits
for the matching payment callback that arrives on a different listener.

Signals live in the runtime process and are scoped like shared variables: the
project, the environment and, for library tasks, the library alias. Several
runtime instances do not share signals.
"""
from __future__ import annotations

import asyncio
import math
import threading
import time
from collections import deque
from copy import deepcopy
from datetime import datetime, timezone

from .faults import RuntimeFault

OPERATIONS = frozenset({'signal_wait', 'signal_notify'})
MAX_WAIT_SECONDS = 86400
MAX_RETAINED_PER_KEY = 1000

_lock = threading.Lock()
_stored: dict[tuple, deque] = {}
_waiting: dict[tuple, deque] = {}


class SignalFault(RuntimeFault):
    def __init__(self, message, fault_type, details=None):
        super().__init__(message, fault_type=fault_type, details=details or {})


def _seconds(cfg, key, default, maximum):
    raw = cfg.get(key)
    if raw is None or raw == '':
        return float(default)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise SignalFault(f'{key} must be a number of seconds', 'SIGNAL_CONFIG') from None
    if not math.isfinite(value) or not 0 <= value <= maximum:
        raise SignalFault(f'{key} must be between 0 and {maximum} seconds', 'SIGNAL_CONFIG')
    return value


def _key(cfg):
    key = cfg.get('signalKey')
    if key is None or (isinstance(key, str) and not key.strip()) or isinstance(key, (dict, list)):
        raise SignalFault('A signal key (text or number) is required', 'SIGNAL_CONFIG')
    scope = tuple(cfg.get('_patternScope') or ())
    return scope, str(key).strip()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _prune(entries: deque, now: float):
    while entries and entries[0]['expires'] <= now:
        entries.popleft()


async def wait(cfg):
    key = _key(cfg)
    timeout = _seconds(cfg, 'timeoutSeconds', 60, MAX_WAIT_SECONDS)
    started = time.monotonic()
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    with _lock:
        stored = _stored.get(key)
        if stored is not None:
            _prune(stored, time.monotonic())
            if stored:
                signal = stored.popleft()
                if not stored:
                    _stored.pop(key, None)
                return _received(key, signal, started)
        waiter = (loop, future)
        _waiting.setdefault(key, deque()).append(waiter)
    try:
        signal = await asyncio.wait_for(future, timeout=timeout) if timeout else await future
    except asyncio.CancelledError:
        if future.done() and not future.cancelled():
            _return(key, future.result())  # it arrived while this job was being stopped
        raise
    except asyncio.TimeoutError:
        if future.done() and not future.cancelled():
            return _received(key, future.result(), started)  # it arrived at the last moment
        raise SignalFault(f'No notification for signal {key[1]!r} within {timeout:g} s', 'SIGNAL_TIMEOUT',
                          {'signalKey': key[1], 'timeoutSeconds': timeout}) from None
    finally:
        with _lock:
            queue = _waiting.get(key)
            if queue is not None:
                try:
                    queue.remove(waiter)
                except ValueError:
                    pass
                if not queue:
                    _waiting.pop(key, None)
    return _received(key, signal, started)


def _received(key, signal, started):
    return {'signalKey': key[1], 'message': signal['message'], 'notifiedAt': signal['notifiedAt'],
            'waitedMs': round((time.monotonic() - started) * 1000, 3)}


def _deliver(key, loop, future, signal):
    def resolve():
        if not future.done():
            future.set_result(signal)
        else:
            _return(key, signal)  # the wait timed out or its job stopped at this moment
    loop.call_soon_threadsafe(resolve)


def _return(key, signal):
    """Give a notification that its waiter did not take to the next waiter, or keep it."""
    if signal['retain'] <= 0:
        return
    with _lock:
        queue = _waiting.get(key)
        while queue:
            loop, future = queue.popleft()
            if not future.done() and not loop.is_closed():
                _deliver(key, loop, future, signal)
                break
        else:
            _stored.setdefault(key, deque()).appendleft({**signal, 'expires': time.monotonic() + signal['retain']})
        if queue is not None and not queue:
            _waiting.pop(key, None)


def notify(cfg, payload):
    key = _key(cfg)
    retain = _seconds(cfg, 'retainSeconds', 300, MAX_WAIT_SECONDS)
    broadcast = str(cfg.get('broadcast', '')).strip().lower() in ('true', '1', 'yes', 'on') or cfg.get('broadcast') is True
    message = deepcopy(cfg['message'] if 'message' in cfg and cfg.get('message') not in (None, '') else payload)
    signal = {'message': message, 'notifiedAt': _now(), 'retain': 0 if broadcast else retain}
    delivered = 0
    with _lock:
        queue = _waiting.get(key)
        while queue:
            loop, future = queue.popleft()
            if future.done() or loop.is_closed():
                continue
            _deliver(key, loop, future, deepcopy(signal) if broadcast else signal)
            delivered += 1
            if not broadcast:
                break
        if queue is not None and not queue:
            _waiting.pop(key, None)
        stored = False
        if not delivered and retain > 0:
            entries = _stored.setdefault(key, deque())
            _prune(entries, time.monotonic())
            if len(entries) >= MAX_RETAINED_PER_KEY:
                raise SignalFault(f'Signal {key[1]!r} already holds {MAX_RETAINED_PER_KEY} undelivered notifications',
                                  'SIGNAL_LIMIT')
            entries.append({**signal, 'expires': time.monotonic() + retain})
            stored = True
    return {'signalKey': key[1], 'delivered': delivered, 'stored': stored, 'notifiedAt': signal['notifiedAt']}


async def execute(operation, cfg, payload):
    if operation == 'signal_wait':
        return await wait(cfg)
    if operation == 'signal_notify':
        return notify(cfg, payload)
    raise SignalFault(f'Unknown signal operation {operation!r}', 'SIGNAL_CONFIG')


def reset():
    """Forget every waiting job and retained notification (tests and runtime restarts)."""
    with _lock:
        _stored.clear()
        _waiting.clear()
