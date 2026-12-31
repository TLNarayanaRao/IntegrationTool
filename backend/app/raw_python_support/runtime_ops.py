"""Production runtime hooks for exported applications run by a MINA Data Plane.

Everything here is inactive unless the Data Plane agent (or the Control Plane
local runtime) sets the matching environment variable, so Studio runs and
plain ``python -m application.main`` runs behave exactly as before.

``MINA_CONTROL_FILE``
    JSON document written by the agent: per Starter Task intake controls that
    apply without a restart (the file is re-read when it changes)::

        {"revision": 4, "starters": {"<taskId>": {
            "paused": true, "reason": "operator",      # stop taking new work
            "maxConcurrent": 4,                         # jobs in flight per worker
            "ratePerMinute": 120,                       # admitted jobs per minute
            "breaker": {"failureThreshold": 5, "cooldownSeconds": 60}}}}

    Listeners, consumers and timers wait before receiving the next message
    (back-pressure: unreceived messages stay on the broker). HTTP listeners
    answer 503 (paused, busy, circuit open) or 429 (rate limit) with
    ``Retry-After``. The circuit breaker opens after ``failureThreshold``
    consecutive failed jobs, stays open for ``cooldownSeconds``, then admits
    one trial job (half-open) and closes again when it succeeds.

``MINA_FAILED_JOBS_DIR``
    A failed job of a Starter Task is written here as one JSON file (task,
    entry activity, correlation id, fault and the job input, so the job can be
    replayed with ``--replay-file``). At most 1,000 files are kept.

``MINA_RUNTIME_STATUS_FILE``
    Intake state per Starter Task (in flight, admitted, rejected, breaker,
    next timer run), rewritten at most every two seconds.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import time
import uuid
from datetime import date, datetime, time as clock_time, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

LOG = logging.getLogger('mina.python')
CONTROL_REFRESH_SECONDS = 1.0
STATUS_INTERVAL_SECONDS = 2.0
MAX_FAILED_JOB_FILES = 1000
MAX_FAILED_INPUT_BYTES = 256 * 1024
MAX_WAIT_SLICE_SECONDS = 1.0
MAX_TYPED_VALUES = 2000

# Values JSON has no type for are written as text; ``inputTypes`` lists where they were,
# so that a replayed job gets the same amounts, dates and bytes as the original one.
_TEXT_TYPES = (
    ('decimal', Decimal, str, Decimal),
    ('bytes', (bytes, bytearray), lambda value: base64.b64encode(value).decode('ascii'), lambda text: base64.b64decode(text, validate=True)),
    ('datetime', datetime, datetime.isoformat, datetime.fromisoformat),
    ('date', date, date.isoformat, date.fromisoformat),
    ('time', clock_time, clock_time.isoformat, clock_time.fromisoformat),
    ('uuid', uuid.UUID, str, uuid.UUID),
)


def _as_text(value: Any, path: list, found: list) -> Any:
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, dict):
        return {key: _as_text(item, [*path, str(key)], found) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_as_text(item, [*path, index], found) for index, item in enumerate(value)]
    for name, kind, write, _read in _TEXT_TYPES:
        if isinstance(value, kind) and len(found) < MAX_TYPED_VALUES:
            found.append({'path': path, 'type': name})
            return write(value)
    return value


def _from_text(value: Any, types: Any) -> Any:
    """Turn the texts listed in ``inputTypes`` back into their types. An edited value that no longer fits stays text."""
    readers = {name: read for name, _kind, _write, read in _TEXT_TYPES}
    holder = {'input': value}
    for item in types if isinstance(types, list) else []:
        try:
            parent, key = holder, 'input'
            for step in item['path']:
                parent, key = parent[key], step
            if isinstance(parent[key], str):
                parent[key] = readers[item['type']](parent[key])
        except (ArithmeticError, IndexError, KeyError, TypeError, ValueError):
            continue
    return holder['input']


def _stamp(value: float | None = None) -> str:
    return datetime.fromtimestamp(time.time() if value is None else value, timezone.utc).isoformat(timespec='milliseconds')


def _positive(value: Any, upper: float) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return min(number, upper) if number > 0 else None


def _thread_counts() -> dict[str, Any] | None:
    """Live thread counts by owner (see runtime_heartbeat.thread_inventory)."""
    try:
        from .runtime_heartbeat import thread_inventory  # exported application
    except ImportError:
        try:
            from ..runtime_heartbeat import thread_inventory  # Studio source tree
        except (ImportError, ValueError):
            return None
    inventory = thread_inventory(limit=0)
    return {key: inventory[key] for key in ('total', 'minaTotal', 'mina')}


def _labels(**values: str) -> str:
    def escaped(value: Any) -> str:
        return str(value).replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')
    return '{' + ','.join(f'{name}="{escaped(value)}"' for name, value in values.items()) + '}'


def _engine_module(name: str) -> Any:
    """An engine module, or None when this application does not use it."""
    import importlib
    for package in ('application.engine', 'app'):  # exported application, Studio source tree
        try:
            return importlib.import_module(f'{package}.{name}')
        except ImportError:
            continue
    return None


def _write_atomic(path: Path, body: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        with open(temporary, 'wb') as stream:
            stream.write(body)
        if os.name != 'nt':
            os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except OSError:
            pass


class _Starter:
    __slots__ = ('kind', 'in_flight', 'admitted', 'rejected', 'completed', 'failed', 'consecutive_failures',
                 'breaker', 'open_until', 'trips', 'next_token_at', 'last_job_at', 'last_rejected', 'waiting',
                 'next_run_at', 'link')

    def __init__(self) -> None:
        self.kind = ''
        self.link = None  # retry_policy.ListenerLink of a listener or consumer
        self.in_flight = self.admitted = self.rejected = self.completed = self.failed = 0
        self.consecutive_failures = self.trips = 0
        self.breaker = 'CLOSED'
        self.open_until = self.next_token_at = 0.0
        self.last_job_at = self.next_run_at = None
        self.last_rejected = self.waiting = None


class RuntimeOps:
    def __init__(self, control_path: str | None = None, failed_dir: str | None = None,
                 status_path: str | None = None, instance_id: str = '') -> None:
        self.control_path = Path(control_path) if control_path else None
        self.failed_dir = Path(failed_dir) if failed_dir else None
        self.status_path = Path(status_path) if status_path else None
        self.instance_id = instance_id
        self._control: dict[str, Any] = {}
        self._control_mtime: float | None = None
        self._control_checked = 0.0
        self._starters: dict[str, _Starter] = {}
        self._status_written = 0.0
        self._status_pending = False  # counters changed since the last write
        self._failed_files: int | None = None  # estimate; the folder is listed when it may be over the limit
        self.store_scope: str | None = None  # set when the application uses message stores or golden records
        self.failover = False  # set when an HTTP connection has backup URLs
        self._clock = time.monotonic
        self._store_status: dict[str, Any] = {}
        self.metric_starters: dict[str, str] = {}  # listeners, consumers and timers, reported from 0 on

    @classmethod
    def from_environment(cls) -> 'RuntimeOps':
        return cls(os.environ.get('MINA_CONTROL_FILE'), os.environ.get('MINA_FAILED_JOBS_DIR'),
                   os.environ.get('MINA_RUNTIME_STATUS_FILE'), os.environ.get('MINA_INSTANCE_ID', ''))

    # ------------------------------------------------------------- controls
    def controls(self) -> dict[str, Any]:
        if self.control_path is None:
            return {}
        current = self._clock()
        if current - self._control_checked < CONTROL_REFRESH_SECONDS and self._control_checked:
            return self._control
        self._control_checked = current
        try:
            stat = self.control_path.stat()
        except OSError:
            self._control, self._control_mtime = {}, None
            return self._control
        # mtime alone can miss a change on coarse-timestamp file systems; an
        # atomic replace also changes the file identity, a rewrite its size.
        mtime = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
        if mtime != self._control_mtime:
            try:
                value = json.loads(self.control_path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                return self._control  # keep the last good document while the file is replaced
            self._control = value if isinstance(value, dict) and isinstance(value.get('starters', {}), dict) else {}
            self._control_mtime = mtime
        return self._control

    def settings(self, task_id: str) -> dict[str, Any]:
        value = (self.controls().get('starters') or {}).get(task_id)
        return value if isinstance(value, dict) else {}

    def _state(self, task_id: str, kind: str = '') -> _Starter:
        state = self._starters.get(task_id)
        if state is None:
            state = self._starters[task_id] = _Starter()
        if kind:
            state.kind = kind
        return state

    @staticmethod
    def _threshold(settings: dict[str, Any]) -> float | None:
        breaker = settings.get('breaker')
        return _positive(breaker.get('failureThreshold'), 100000) if isinstance(breaker, dict) else None

    def _blocked(self, task_id: str, state: _Starter) -> tuple[str, int, float] | None:
        """(reason, HTTP status, seconds until worth retrying) or None when admitted."""
        settings = self.settings(task_id)
        now = self._clock()
        if settings.get('paused') is True:
            return 'paused', 503, MAX_WAIT_SLICE_SECONDS
        if state.breaker != 'CLOSED' and self._threshold(settings) is None:
            # The operator removed the breaker: do not keep refusing work until its cooldown ends.
            state.breaker, state.consecutive_failures = 'CLOSED', 0
        if state.breaker == 'OPEN':
            if now < state.open_until:
                return 'circuit-open', 503, state.open_until - now
            state.breaker = 'HALF_OPEN'
        if state.breaker == 'HALF_OPEN' and state.in_flight > 0:
            return 'circuit-half-open', 503, MAX_WAIT_SLICE_SECONDS
        limit = _positive(settings.get('maxConcurrent'), 10000)
        if limit and state.in_flight >= int(limit):
            return 'concurrency-limit', 503, 0.05
        rate = _positive(settings.get('ratePerMinute'), 600000)
        if rate and now < state.next_token_at:
            return 'rate-limit', 429, state.next_token_at - now
        return None

    def _take(self, task_id: str, state: _Starter) -> None:
        rate = _positive(self.settings(task_id).get('ratePerMinute'), 600000)
        if rate:
            state.next_token_at = max(self._clock(), state.next_token_at) + 60.0 / rate
        state.in_flight += 1
        state.admitted += 1
        state.waiting = None

    def try_admit(self, task_id: str, kind: str = '') -> tuple[str, int, float] | None:
        """Non-blocking admission (HTTP listeners). None when the job may run."""
        state = self._state(task_id, kind)
        blocked = self._blocked(task_id, state)
        if blocked:
            state.rejected += 1
            state.last_rejected = blocked[0]
            self.write_status()
            return blocked
        self._take(task_id, state)
        return None

    async def admit(self, task_id: str, kind: str = '') -> None:
        """Wait until the Starter Task may take its next job (listeners, consumers, timers)."""
        state = self._state(task_id, kind)
        while True:
            blocked = self._blocked(task_id, state)
            if blocked is None:
                self._take(task_id, state)
                self.write_status()
                return
            state.waiting = blocked[0]
            self.write_status()
            await asyncio.sleep(max(0.01, min(MAX_WAIT_SLICE_SECONDS, blocked[2])))

    def release(self, task_id: str, ok: bool | None) -> None:
        """End an admitted intake: ``True``/``False`` for a completed/failed job,
        ``None`` when nothing was received (the admission and rate token are refunded)."""
        state = self._state(task_id)
        state.in_flight = max(0, state.in_flight - 1)
        if ok is None:
            state.admitted = max(0, state.admitted - 1)
            rate = _positive(self.settings(task_id).get('ratePerMinute'), 600000)
            if rate:
                state.next_token_at = max(self._clock(), state.next_token_at - 60.0 / rate)
            return
        state.last_job_at = _stamp()
        # Jobs admitted before the breaker opened may still end while it is open.
        # They count, but only the trial job after the cooldown closes or re-opens it.
        breaker_before = state.breaker
        opened = state.breaker == 'OPEN'
        if ok:
            state.completed += 1
            state.consecutive_failures = 0
            if not opened:
                state.breaker = 'CLOSED'
        else:
            state.failed += 1
            state.consecutive_failures += 1
            breaker = self.settings(task_id).get('breaker')
            breaker = breaker if isinstance(breaker, dict) else {}
            threshold = _positive(breaker.get('failureThreshold'), 100000)
            if not opened and threshold and (state.breaker == 'HALF_OPEN' or state.consecutive_failures >= int(threshold)):
                cooldown = _positive(breaker.get('cooldownSeconds'), 86400) or 60.0
                state.breaker, state.open_until = 'OPEN', self._clock() + cooldown
                state.trips += 1
        # Writing the file for every job took longer than a small job itself.
        self.write_status(force=state.breaker != breaker_before)

    def count_job(self, task_id: str, kind: str, ok: bool) -> None:
        """Count a job that had no intake: a Starter Task that runs once when the application starts."""
        state = self._state(task_id, kind)
        state.last_job_at = _stamp()
        if ok:
            state.completed += 1
        else:
            state.failed += 1
        self.write_status(force=True)

    def watch_link(self, task_id: str, kind: str, link: Any) -> None:
        """Report `waitingFor: reconnecting` while this Starter Task has no connection."""
        self._state(task_id, kind).link = link

    def stopped(self, task_id: str) -> None:
        """The Starter Task was stopped while the application runs: it waits for nothing any more."""
        state = self._state(task_id)
        state.link = state.waiting = state.next_run_at = None
        self.write_status(force=True)

    def links_down(self) -> int:
        return sum(state.link is not None and state.link.down for state in self._starters.values())

    def note_next_run(self, task_id: str, delay_seconds: float | None) -> None:
        state = self._state(task_id)
        state.next_run_at = _stamp(time.time() + delay_seconds) if delay_seconds else None
        self.write_status()

    # --------------------------------------------------------------- status
    def status(self) -> dict[str, Any]:
        current = self._clock()
        starters = {}
        for task_id, state in self._starters.items():
            starters[task_id] = {
                'type': state.kind, 'paused': self.settings(task_id).get('paused') is True,
                'inFlight': state.in_flight, 'admitted': state.admitted, 'rejected': state.rejected,
                'completed': state.completed, 'failed': state.failed, 'consecutiveFailures': state.consecutive_failures,
                'breaker': state.breaker, 'breakerTrips': state.trips,
                'breakerRetryInSeconds': round(max(0.0, state.open_until - current), 1) if state.breaker == 'OPEN' else None,
                'waitingFor': state.waiting or ('reconnecting' if state.link is not None and state.link.down else None),
                'lastRejected': state.last_rejected,
                'lastJobAt': state.last_job_at, 'nextRunAt': state.next_run_at}
        return {'instanceId': self.instance_id, 'pid': os.getpid(), 'updatedAt': _stamp(),
                'controlRevision': self.controls().get('revision'), 'starters': starters,
                'threads': _thread_counts(), **self._store_status}

    def metrics(self, health: dict[str, Any]) -> str:
        """The counters as Prometheus text (GET /metrics on MINA_HEALTH_PORT)."""
        idle = _Starter()
        rows = [(task_id, self._starters.get(task_id, idle)) for task_id in sorted({*self.metric_starters, *self._starters})]
        families = (
            ('mina_ready', 'gauge', '1 when the application is ready for work.', [('', int(health['status'] == 'ready'))]),
            ('mina_jobs_in_flight', 'gauge', 'Jobs running now.', [('', health['jobsInFlight'])]),
            ('mina_starters_retrying', 'gauge', 'Starter Tasks whose listener failed and is retried.', [('', health['startersRetrying'])]),
            ('mina_jobs_total', 'counter', 'Finished jobs by Starter Task and result.',
             [(labels, count) for task_id, state in rows
              for labels, count in ((_labels(starter=task_id, result='completed'), state.completed),
                                    (_labels(starter=task_id, result='failed'), state.failed))]),
            ('mina_intake_rejected_total', 'counter', 'HTTP requests refused by an intake control.',
             [(_labels(starter=task_id), state.rejected) for task_id, state in rows]),
            ('mina_circuit_open', 'gauge', '1 while the circuit breaker of a Starter Task refuses work.',
             [(_labels(starter=task_id), int(state.breaker == 'OPEN')) for task_id, state in rows]))
        lines = []
        for name, kind, text, samples in families:
            lines += [f'# HELP {name} {text}', f'# TYPE {name} {kind}', *(f'{name}{labels} {value}' for labels, value in samples)]
        return '\n'.join(lines) + '\n'

    def watch(self, project: Any) -> None:
        """Report the stores and backup endpoints this application uses."""
        operations = {activity.config.get('operation') for task in project.tasks for activity in task.activities if activity.type == 'basic'}
        if operations & {'store_message', 'take_message', 'golden_match'}:
            module = _engine_module('integration_stores')
            self.store_scope = module.scope_of(project.id, project.active_environment) if module else None
        self.failover = any(resource.type == 'http' and resource.config.get('backupUrls') for resource in project.resources)

    def _stores(self) -> dict[str, Any]:
        output: dict[str, Any] = {}
        try:
            if self.store_scope is not None:
                output['stores'] = _engine_module('integration_stores').overview(self.store_scope)
            if self.failover:
                output['endpoints'] = _engine_module('http_failover').snapshot()
        except Exception as error:  # a status report must never stop a worker
            LOG.debug('Store status is unavailable: %s', error)
        return output

    def write_status(self, force: bool = False) -> None:
        if self.status_path is None:
            return
        current = self._clock()
        if not force and self._status_written and current - self._status_written < STATUS_INTERVAL_SECONDS:
            self._status_pending = True  # status_loop writes it
            return
        self._status_written = current
        self._status_pending = False
        try:
            _write_atomic(self.status_path, json.dumps(self.status(), default=str).encode('utf-8'))
        except OSError:
            pass

    async def status_loop(self) -> None:
        if self.status_path is None:
            return
        try:
            while True:
                # The store file may be busy for a moment; never hold up the event loop for it.
                # Only this read leaves the loop: controls and counters are not thread-safe.
                self._store_status = await asyncio.to_thread(self._stores)
                self.write_status(force=True)
                for _ in range(10):
                    await asyncio.sleep(0.5)
                    if self._status_pending:
                        self.write_status()
        finally:
            if self._status_pending:  # the application ends: keep the final counts
                self.write_status(force=True)

    # ---------------------------------------------------------- failed jobs
    @staticmethod
    def encode_input(payload: Any) -> dict[str, Any]:
        if isinstance(payload, (bytes, bytearray)):
            body = bytes(payload)
            if len(body) > MAX_FAILED_INPUT_BYTES:
                return {'input': None, 'inputTruncated': True, 'inputBytes': len(body)}
            return {'input': base64.b64encode(body).decode('ascii'), 'inputEncoding': 'base64', 'inputBytes': len(body)}
        lossy = []

        def fallback(value):
            lossy.append(type(value).__name__)
            return str(value)
        try:
            types: list = []
            text = json.dumps(_as_text(payload, [], types), ensure_ascii=False, default=fallback)
        except (TypeError, ValueError, RecursionError):
            text, lossy, types = json.dumps(str(payload), ensure_ascii=False), ['unserializable'], []
        # The record must be valid UTF-8 JSON for the agent and the Control Plane: half of an
        # emoji is kept as its JSON escape; NaN/Infinity become text, reported as lossy.
        body = text.encode('utf-8', 'backslashreplace')

        def constant(name):
            lossy.append('non-finite number')
            return name
        size = len(body)
        if size > MAX_FAILED_INPUT_BYTES:
            return {'input': None, 'inputTruncated': True, 'inputBytes': size}
        output: dict[str, Any] = {'input': json.loads(body, parse_constant=constant), 'inputEncoding': 'json', 'inputBytes': size}
        if types:
            output['inputTypes'] = types
        if lossy:
            output['inputLossy'] = sorted(set(lossy))[:10]
        return output

    @staticmethod
    def decode_input(job: dict[str, Any]) -> Any:
        if job.get('inputEncoding') == 'base64':
            return base64.b64decode(str(job.get('input') or ''))
        return _from_text(job.get('input'), job.get('inputTypes'))

    @staticmethod
    def fault_of(result: Any) -> dict[str, Any]:
        entry = next((item for item in reversed(getattr(result, 'logs', None) or [])
                      if isinstance(item, dict) and item.get('level') == 'ERROR' and item.get('kind') != 'lifecycle'
                      and item.get('message')), None) or {}
        fault = {'message': str(entry.get('message') or f'Job {getattr(result, "status", "failed")}')[:4000]}
        for key in ('activityId', 'activityName', 'activityType', 'faultType', 'faultCode', 'code', 'errorType'):
            if entry.get(key) not in (None, ''):
                fault[key] = str(entry[key])[:200]
        return fault

    def capture_failure(self, task: Any, event: Any, payload: Any, result: Any, mode: str) -> None:
        """Persist a failed job for inspection and replay. ``mode`` is how the job
        was started: ``event`` (event output), ``entry`` (entry activity) or ``task``.

        Never raises: a job whose record cannot be written still has to give its
        admission back, or the Starter Task would stay at its concurrency limit."""
        if self.failed_dir is None:
            return
        try:
            self._capture(task, event, payload, result, mode)
        except Exception as error:
            LOG.warning('The failed job of Starter Task %s was not recorded for replay: %s', getattr(task, 'name', ''), type(error).__name__)

    def _capture(self, task: Any, event: Any, payload: Any, result: Any, mode: str) -> None:
        record = {'id': str(uuid.uuid4()), 'format': 'mina-failed-job', 'formatVersion': 1, 'failedAt': _stamp(),
                  'instanceId': self.instance_id, 'taskId': getattr(task, 'id', ''), 'taskName': getattr(task, 'name', ''),
                  'starterType': getattr(event, 'type', '') if event is not None else '',
                  'entryActivityId': getattr(event, 'id', None) if event is not None and mode != 'task' else None,
                  'mode': mode, 'status': getattr(result, 'status', 'failed'),
                  'correlationId': getattr(result, 'correlation_id', None), 'runId': getattr(result, 'run_id', None),
                  'durationMs': getattr(result, 'duration_ms', None), 'fault': self.fault_of(result),
                  **self.encode_input(payload)}
        tracked = getattr(result, 'tracked_fields', None)
        if isinstance(tracked, list) and tracked:
            record['trackedFields'] = tracked[:20]  # business keys (masked ones as hash + last 4)
        try:
            name = f'{time.strftime("%Y%m%dT%H%M%S", time.gmtime())}-{record["id"]}.json'
            _write_atomic(self.failed_dir / name, json.dumps(record, ensure_ascii=False, default=str).encode('utf-8', 'backslashreplace'))
            if self._failed_files is not None:
                self._failed_files += 1
            if self._failed_files is None or self._failed_files > MAX_FAILED_JOB_FILES:
                files = sorted(self.failed_dir.glob('*.json'))
                # Make some room, so that the next failure need not list a full folder again.
                keep = MAX_FAILED_JOB_FILES - MAX_FAILED_JOB_FILES // 20
                excess = files[:-keep] if len(files) > MAX_FAILED_JOB_FILES else []
                for stale in excess:
                    stale.unlink(missing_ok=True)
                self._failed_files = len(files) - len(excess)
        except OSError:
            pass


def replay_arguments(job: dict[str, Any], task: Any) -> tuple[Any, str | None, dict[str, Any]]:
    """(initial payload, entry activity id, extra WorkflowRuntime.run keyword arguments) for a replayed job.

    The replay starts the Task exactly as the original intake did: listeners
    and timers pass the received message as the event output, HTTP listeners
    start at their entry activity with the request as input."""
    payload = RuntimeOps.decode_input(job)
    entry = job.get('entryActivityId') or None
    if entry and not any(getattr(activity, 'id', None) == entry for activity in getattr(task, 'activities', [])):
        entry = None
    mode = job.get('mode') if entry else 'task'
    return payload, entry, ({'event_output': payload} if mode == 'event' else {})
