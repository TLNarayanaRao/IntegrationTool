"""Python-native deployment entry point for full-fidelity exported workflows.

The bundled execution engine is the same Python engine Studio uses. The
project, tasks, resources, and profiles are constructed by Python modules;
no Mina JSON descriptor or source DSL is read at runtime.
"""
from __future__ import annotations

from copy import deepcopy
import asyncio
import json
import logging
import os
import sys
from typing import Any

from .engine.models import RunResult, effective_event_activities
from .engine.flow_intake import event_available as _event_available, timer_repeat
from .engine.runtime import WorkflowRuntime
from .engine.time_utils import log_timestamp
from .engine.json_exact import dumps_exact, loads_exact
from .engine.retry_policy import ListenerLink
from .engine.sap import sap_adapter, sap_listener_owner
from .command_line import build_parser, job_seconds
from .diagnostics import deployment_overrides, typed_override
from .deployment_values import environment_overrides, property_text
from .project import DEFAULT_ENVIRONMENT, EVENT_IDS, PACKAGED_ENVIRONMENTS, build_project
from .live_starters import LiveStarters
from .runtime_ops import RuntimeOps, replay_arguments


LOG = logging.getLogger('mina.python')
TIMING_LOG = LOG.getChild('timing')
TIMING_LOG.setLevel(logging.INFO)
RUNTIME = WorkflowRuntime()
OPS = RuntimeOps.from_environment()  # Data Plane intake controls and failed-job capture; inert when unset
_MISSING = object()
_SETTINGS: dict[str, str] = {}  # --set


# Graceful shutdown. SIGTERM (containers), SIGINT (Ctrl+C) and SIGBREAK
# (Windows Ctrl+Break) stop intake; jobs already running finish within
# MINA_SHUTDOWN_GRACE_SECONDS (default 30) before anything is cancelled.
_STOP: asyncio.Event | None = None
_IN_FLIGHT: set = set()
# Read by the optional health port: starters running and HTTP listeners bound.
_STARTED = False
_HTTP_READY: asyncio.Event | None = None
_LIVE: LiveStarters | None = None  # set when a Data Plane starts and stops Starter Tasks in this process


def _health() -> dict[str, Any]:
    ready = _STARTED and not _stopping() and (_HTTP_READY is None or _HTTP_READY.is_set())
    return {'status': 'ready' if ready else 'stopping' if _stopping() else 'starting',
            'jobsInFlight': len(_IN_FLIGHT), 'startersRetrying': OPS.links_down()}


def _metrics() -> str:
    return OPS.metrics(_health())


def _jobs() -> dict[str, Any]:
    return {'total': len(RUNTIME._active_execution), 'jobs': RUNTIME.jobs_in_work()}


def _stopping() -> bool:
    """The application stops, or the Starter Task of the current coroutine does."""
    return _STOP is not None and _STOP.is_set() or _LIVE is not None and _LIVE.stopping()


async def _job(work):
    """Run one job so a shutdown request lets it finish instead of cancelling it."""
    job = asyncio.ensure_future(work)
    _IN_FLIGHT.add(job)
    job.add_done_callback(_IN_FLIGHT.discard)
    if _LIVE is not None:
        _LIVE.track(job)
    try:
        return await asyncio.shield(job)
    except asyncio.CancelledError:
        if not job.done() and not _stopping():
            job.cancel()  # an ordinary cancellation still cancels the job
            await asyncio.gather(job, return_exceptions=True)
        raise


_STOP_REQUESTED = False  # a stop signal ended the application


def _release_blocked_workers(loop) -> None:
    """Stop waiting for worker threads once the shutdown grace period is over.

    Blocking calls (a database connect, a broker or socket read) run in the
    loop's default executor. A cancelled job leaves its thread running until
    that call returns -- a connect can take minutes -- and ``asyncio.run``
    waits for every such thread without limit. Detach the executor here;
    ``main`` gives the threads a moment and then exits past any still blocked.
    """
    global _STOP_REQUESTED
    _STOP_REQUESTED = True
    executor = getattr(loop, '_default_executor', None)
    if executor is not None:
        executor.shutdown(wait=False, cancel_futures=True)
        loop._default_executor = None


def _exit_past_blocked_threads(code: int, wait_seconds: float = 2.0) -> None:
    """After a stop, exit even if a worker thread is still blocked in I/O."""
    import threading
    import time
    deadline = time.monotonic() + wait_seconds
    workers = [thread for thread in threading.enumerate()
               if thread is not threading.main_thread() and not thread.daemon]
    for thread in workers:
        thread.join(max(0.0, deadline - time.monotonic()))
    blocked = [thread.name for thread in workers if thread.is_alive()]
    if not blocked:
        return
    LOG.warning('Stopped with %d worker thread(s) still blocked in I/O (%s); exiting without waiting for them',
                len(blocked), ', '.join(sorted(blocked)[:5]))
    logging.shutdown()
    for stream in (sys.stdout, sys.stderr):
        try: stream.flush()
        except (OSError, ValueError): pass
    os._exit(code)


def _running_jobs() -> set:
    """Jobs a stop waits for: those in flight and the Tasks and loops they started in the background."""
    loop = asyncio.get_running_loop()
    return _IN_FLIGHT | {job for job in RUNTIME._detached_runs if not job.done() and job.get_loop() is loop}


def _grace_seconds() -> float:
    try:
        return max(0.0, float(os.environ.get('MINA_SHUTDOWN_GRACE_SECONDS') or 30))
    except ValueError:
        return 30.0


async def _until_stopped(work):
    """Run the application until it ends or a stop signal arrives."""
    global _STOP
    import signal
    loop = asyncio.get_running_loop()
    _STOP = stop = asyncio.Event()

    def request_stop():
        if stop.is_set():  # a second signal does not wait for the grace period
            running = _running_jobs()
            LOG.warning('Second stop signal: cancelling %d in-flight job(s)', len(running))
            for job in running:
                job.cancel()
        stop.set()

    restore = []
    for name in ('SIGTERM', 'SIGINT', 'SIGBREAK'):
        number = getattr(signal, name, None)
        if number is None:
            continue
        try:
            loop.add_signal_handler(number, request_stop)
            restore.append(lambda number=number: loop.remove_signal_handler(number))
        except (NotImplementedError, RuntimeError, ValueError):
            try:  # Windows event loops have no add_signal_handler
                previous = signal.signal(number, lambda *_: loop.call_soon_threadsafe(request_stop))
                restore.append(lambda number=number, previous=previous: signal.signal(number, previous))
            except (OSError, ValueError):
                pass
    main = asyncio.ensure_future(work)
    stopped = asyncio.ensure_future(stop.wait())
    try:
        await asyncio.wait({main, stopped}, return_when=asyncio.FIRST_COMPLETED)
        if main.done():
            return main.result()
        grace = _grace_seconds()
        LOG.info('Shutdown requested: intake stopped; waiting up to %gs for %d in-flight job(s)', grace, len(_running_jobs()))
        deadline = loop.time() + grace
        while pending := _running_jobs():  # a job that ends may have started another in the background
            remaining = deadline - loop.time()
            if remaining > 0:
                await asyncio.wait(pending, timeout=remaining)
                continue
            for job in pending:
                job.cancel()
            LOG.warning('Cancelled %d job(s) still running after the %gs shutdown grace period', len(pending), grace)
            await asyncio.gather(*pending, return_exceptions=True)
            break
        main.cancel()
        await asyncio.gather(main, return_exceptions=True)
        _release_blocked_workers(loop)
        LOG.info('Shutdown complete')
        return None
    finally:
        stopped.cancel()
        for undo in restore:
            try: undo()
            except Exception: pass
        _STOP = None


class _Terminated(RuntimeError):
    """SIGTERM ended a command such as --task."""


async def _until_terminated(work):
    """Run one command; SIGTERM cancels it as Ctrl+C does, so programs and connections it opened are closed."""
    import signal
    loop = asyncio.get_running_loop()
    main = asyncio.ensure_future(work)
    terminated = False

    def terminate():
        nonlocal terminated
        terminated = True
        main.cancel()

    restore = []
    for name in ('SIGTERM', 'SIGBREAK'):
        number = getattr(signal, name, None)
        if number is None:
            continue
        try:
            loop.add_signal_handler(number, terminate)
            restore.append(lambda number=number: loop.remove_signal_handler(number))
        except (NotImplementedError, RuntimeError, ValueError):
            try:  # Windows event loops have no add_signal_handler
                previous = signal.signal(number, lambda *_: loop.call_soon_threadsafe(terminate))
                restore.append(lambda number=number, previous=previous: signal.signal(number, previous))
            except (OSError, ValueError):
                pass
    try:
        result = await main
    except BaseException:
        if not terminated:
            raise
    finally:
        for undo in restore:
            try: undo()
            except Exception: pass
    if terminated:
        _release_blocked_workers(loop)
        raise _Terminated('a stop signal ended the command')
    return result


def _secrets() -> dict[str, Any]:
    return deployment_overrides(os.environ.get('MINA_SECRET_FILE'), os.environ.get('MINA_SECRET_VALUES'))


class _FoldedOverrides(dict):
    """Environment overrides that also match a key case-insensitively."""

    def __init__(self, values, folded):
        super().__init__(values)
        self.folded = folded

    def __contains__(self, key):
        return dict.__contains__(self, key) or str(key).casefold() in self.folded

    def __getitem__(self, key):
        if dict.__contains__(self, key):
            return dict.__getitem__(self, key)
        return self.folded[str(key).casefold()]


class _MergedOverrides:
    """The command line wins over secrets and secrets win over environment
    values (``--set`` > ``MINA_SECRET_*`` > ``MINA_PROP_*``)."""

    def __init__(self, env, secrets, command=None):
        self.env, self.secrets, self.command = env, secrets, command or {}

    def __contains__(self, key):
        return key in self.command or key in self.secrets or key in self.env

    def __getitem__(self, key):
        if key in self.command:
            return self.command[key]
        return self.secrets[key] if key in self.secrets else self.env[key]


def _resource_overrides(value, path, overrides):
    # Follow the same field and list-index paths as the package manifest.
    # Walk the packaged shape so unknown keys cannot create arbitrary fields.
    if path in overrides:
        supplied = overrides[path]
        # Text stays text when it is supplied as a JSON number, so a password is still hidden in the logs.
        return property_text(supplied) if isinstance(value, str) and isinstance(supplied, (bool, int, float)) else supplied
    if isinstance(value, dict):
        return {k: _resource_overrides(v, f'{path}.{k}', overrides) for k, v in value.items()}
    if isinstance(value, list):
        return [_resource_overrides(v, f'{path}[{i}]', overrides) for i, v in enumerate(value)]
    return value


def _overrides():
    secrets = _secrets()
    env = environment_overrides()
    # Windows upper-cases environment variable names (MINA_PROP_app.limit is
    # seen as MINA_PROP_APP.LIMIT); match them case-insensitively there, as
    # the managed worker (run_deployment.apply_deployment_values) does.
    if os.name == 'nt':
        folded = {name.casefold(): value for name, value in env.items()}
        env = _FoldedOverrides(env, folded)
    return _MergedOverrides(env, secrets, _SETTINGS)


def prepare(environment: str | None = None):
    if environment is None:
        environment = os.environ.get('MINA_ENVIRONMENT') or DEFAULT_ENVIRONMENT  # set but empty means not set
    project = build_project()
    if environment not in PACKAGED_ENVIRONMENTS:
        raise ValueError(f'Unknown packaged environment {environment!r} (packaged: {", ".join(PACKAGED_ENVIRONMENTS)})')
    project.active_environment = environment
    overrides = _overrides()
    for prop in project.properties[environment]:
        if prop.key in overrides:
            value = overrides[prop.key]
            try:
                prop.value = typed_override(prop.data_type, value)
            except (TypeError, ValueError, RecursionError):
                raise ValueError(f'Invalid {prop.data_type} override for property {prop.key}') from None
    for resource in project.resources:
        for field, value in resource.config.items():
            key = f'resources.{resource.id}.config.{field}'
            resource.config[field] = _resource_overrides(value, key, overrides)
    if _SETTINGS:
        from .connection_probe import _paths
        known = {prop.key for prop in project.properties[environment]}
        for resource in project.resources:
            for field, value in resource.config.items():
                known.update(_paths(value, f'resources.{resource.id}.config.{field}'))
        if unknown := sorted(set(_SETTINGS) - known):
            raise ValueError(f'--set names unknown properties of environment {environment!r}: {", ".join(unknown)}. --show-config lists them')
    project.bind_memory_connections()
    return project


def _find_task(project, task_id):
    task = next((item for item in project.tasks if item.id == task_id), None)
    if task is None:
        names = [item.id for item in project.tasks]
        more = f' and {len(names) - 20} more, see --list-tasks' if len(names) > 20 else ''
        raise ValueError(f'Unknown task: {task_id} (packaged: {", ".join(names[:20])}{more})')
    return task


def _properties(project, environment: str) -> dict:
    return {value.key: value.value for value in project.properties[environment]}


class _Timings:
    """--timings: how often each step ran and how long it took, over every job of this command."""

    def __init__(self):
        self.steps: dict = {}

    def add(self, entry: dict) -> None:
        row = self.steps.setdefault((entry.get('taskId'), entry.get('runtimeActivityId')),
                                    [entry.get('activityName'), entry.get('activityType'), 0, 0, 0.0, 0.0])
        row[2] += 1
        row[3] += entry.get('level') == 'ERROR'
        row[4] += entry['durationMs']
        row[5] = max(row[5], entry['durationMs'])

    def report(self, tasks, limit=20) -> str:
        # The steps of a library Task are private, as in the job log.
        names = {task.id: task.name for task in tasks if not task.library_origin}
        rows = sorted(((f'{names[task]} / {row[0]}', *row[1:]) for (task, _), row in self.steps.items() if task in names),
                      key=lambda row: -row[4])
        lines = [f'Steps that took the most time ({min(limit, len(rows))} of {len(rows)}; a step that calls a Sub Task includes the time of that Sub Task)',
                 f'{"total ms":>12} {"runs":>8} {"failed":>7} {"average ms":>11} {"longest ms":>11}  step']
        lines += [f'{total:12.1f} {runs:8d} {failed:7d} {total / runs:11.2f} {longest:11.2f}  {name} ({kind})'
                  for name, kind, runs, failed, total, longest in rows[:limit]]
        return '\n'.join(lines)


_TIMINGS: _Timings | None = None


def _stream_log_entry(entry: dict) -> None:
    """Write Log activity entries as they happen, so a job that hangs, is
    cancelled or runs long still shows its log output. Timing and lifecycle
    entries are completed later and stay with _record."""
    if _TIMINGS is not None and entry.get('kind') == 'activity' and entry.get('durationMs') is not None:
        _TIMINGS.add(entry)
    if 'activityName' not in entry or entry.get('kind') not in (None, 'library_log', 'slowStep'):
        return
    LOG.log(getattr(logging, str(entry.get('level', 'INFO')).upper(), logging.INFO), _entry_text(entry))
    entry['_streamed'] = True


RUNTIME.log_sink = _stream_log_entry


def _entry_text(entry: dict) -> str:
    """One log entry as JSON. A value JSON cannot hold never fails the job that logged it."""
    try:
        return json.dumps(entry, ensure_ascii=False, default=str)
    except (TypeError, ValueError, RecursionError):
        def text(value):
            if value is None or isinstance(value, (str, int, float, bool)):
                return value
            try:
                return repr(value)[:4000]
            except Exception:
                return f'<{type(value).__name__}>'
        return json.dumps({str(key): text(value) for key, value in entry.items()}, ensure_ascii=False)


def _record(result) -> None:
    managed = bool(os.environ.get('MINA_DEPLOYMENT_ID'))
    for entry in result.logs:
        if entry.pop('_streamed', False):
            continue
        # The job's tracked fields (business keys) ride on its lifecycle entry and feed
        # the Control Plane search like activity timings, whatever the log level.
        timed = managed and (entry.get('kind') in ('activity', 'event') and entry.get('durationMs') is not None
                             or entry.get('kind') == 'lifecycle' and bool(entry.get('trackedFields')))
        logger = TIMING_LOG if timed else LOG
        level = getattr(logging, str(entry.get('level', 'INFO')).upper(), logging.INFO)
        if logger.isEnabledFor(level):  # building the text is most of the work
            logger.log(level, _entry_text(entry))


async def _record_background(_project, _task, _environment, result) -> None:
    """A Sub Task or loop started in the background reports its own result: no job waits for it."""
    _record(result)


RUNTIME.on_detached_result = _record_background


def _worker_threads() -> int:
    text = (os.environ.get('MINA_WORKER_THREADS') or '').strip()
    if not text:
        return max(32, (os.cpu_count() or 1) + 4)
    if not (text.isascii() and text.isdigit() and 1 <= int(text[:6]) <= 1024):
        raise ValueError(f'MINA_WORKER_THREADS must be a whole number between 1 and 1024, not {text!r}')
    return int(text)


def _run_async(work):
    """``asyncio.run`` with enough threads for blocking calls. Python itself allows only five of
    them on a machine or container with one CPU, whatever they wait for."""
    from concurrent.futures import ThreadPoolExecutor
    try:
        threads = _worker_threads()
    except ValueError:
        work.close()
        raise

    async def with_threads():
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(threads, thread_name_prefix='asyncio'))
        return await work
    return asyncio.run(with_threads())


def _job_timeout() -> float:
    """MINA_JOB_TIMEOUT_SECONDS (--job-timeout sets it too); 0 means no limit."""
    import argparse
    try:
        return job_seconds(os.environ.get('MINA_JOB_TIMEOUT_SECONDS') or '0')
    except argparse.ArgumentTypeError as error:
        raise ValueError(f'MINA_JOB_TIMEOUT_SECONDS: {error}') from None


def _timed_out(result) -> bool:
    return any(entry.get('kind') == 'timeout' for entry in result.logs[-2:])


async def _run_job(task, payload, *args, **options) -> RunResult:
    """``RUNTIME.run`` within the job time limit. A job over the limit is cancelled the way a
    stop cancels it (open transactions roll back) and ends as an ordinary failed job."""
    limit = _job_timeout()
    if not limit:
        return await RUNTIME.run(task, payload, *args, **options)
    capture = options.get('execution_capture')
    if capture is None:
        capture = options['execution_capture'] = {}
    job = asyncio.ensure_future(RUNTIME.run(task, payload, *args, **options))
    started = asyncio.get_running_loop().time()
    try:
        await asyncio.wait({job}, timeout=limit)
    finally:
        in_time = job.done()
        if not in_time:
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)
    if in_time or not job.cancelled():
        return job.result()
    logs, run_id = capture.get('logs', []), str(capture.get('run_id') or '')
    correlation_id = str(next((entry['correlationId'] for entry in logs if entry.get('correlationId')), run_id))
    # The last step that started is the one that was still running.
    step = next((entry for entry in reversed(logs) if entry.get('kind') == 'activity'), {})
    running = f' in {step["activityName"]}' if step.get('activityName') and 'durationMs' not in step else ''
    details = {key: step[key] for key in ('activityName', 'activityType') if running and step.get(key)}
    RUNTIME.log(logs, 'ERROR', f'Task {task.name} was stopped{running}: it took longer than {limit:g} seconds (MINA_JOB_TIMEOUT_SECONDS)',
                step.get('runtimeActivityId') if running else None, kind='timeout', faultType='JOB_TIMEOUT', taskId=task.id, **details)
    duration, ended = round((asyncio.get_running_loop().time() - started) * 1000, 3), log_timestamp()
    RUNTIME.log(logs, 'ERROR', f'Job failed: {task.name} in {duration:.3f} ms', kind='lifecycle', endedAt=ended, durationMs=duration)
    for entry in logs:
        entry.setdefault('correlationId', correlation_id); entry.setdefault('runId', run_id)
    return RunResult(run_id=run_id, correlation_id=correlation_id, started_at=str(capture.get('started_at') or ''), ended_at=ended,
                     duration_ms=duration, status='failed', output={}, logs=logs)


async def run_task(task_id: str, payload: Any = _MISSING, environment_name: str | None = None, *, raw_output: bool = False,
                   correlation_id: str | None = None) -> Any:
    """Callable directly from a notebook or other Python host."""
    return await _run_prepared(prepare(environment_name), task_id, {} if payload is _MISSING else payload, raw_output,
                               correlation_id=correlation_id)


async def _run_prepared(project, task_id, payload, raw_output=False, capture_failed=False, correlation_id=None):
    environment_name = project.active_environment
    task = _find_task(project, task_id)
    capture = {} if raw_output else None
    result = await _run_job(task, payload, {item.id: item for item in project.resources},
                            _properties(project, environment_name), project=project, branch_output=capture,
                            parent_correlation_id=correlation_id)
    _record(result)
    if result.status != 'completed':
        if capture_failed:
            OPS.capture_failure(task, None, payload, result, 'task')
        fault = next((entry for entry in reversed(result.logs)
                      if entry.get('level') == 'ERROR' and entry.get('kind') != 'lifecycle'
                      and entry.get('message')), None)
        raise RuntimeError(f'Task {task.name} failed: {fault["message"] if fault else "unknown error"}')
    return capture['last'] if raw_output else result.output


async def _drain_background(*, cancel=False) -> None:
    # Finite command-line runs must allow scheduled background work to finish
    # before asyncio closes their event loop.
    await RUNTIME.drain_background(cancel=cancel)


def _warn_missing_secrets(environment: str | None) -> None:
    """Name (never show) secrets removed from the archive that were not supplied."""
    from .diagnostics import missing_secrets
    try:
        absent = missing_secrets(environment or os.environ.get('MINA_ENVIRONMENT') or DEFAULT_ENVIRONMENT)
    except ValueError:
        return  # an unreadable MINA_SECRET_FILE / MINA_SECRET_VALUES is reported by prepare()
    absent = [key for key in absent if key not in _SETTINGS]
    if absent:
        LOG.warning('Secret values not supplied for environment %r: %s. Supply them in MINA_SECRET_VALUES or '
                    'MINA_SECRET_FILE, or as MINA_PROP_<key>; activities that use them will fail.',
                    environment, ', '.join(absent))


def _enabled_starters(value: str, project) -> set | None:
    try:
        selected = json.loads(value)
        if not isinstance(selected, list) or not all(isinstance(item, str) for item in selected):
            raise ValueError
    except (ValueError, RecursionError):
        # Same rule as the managed MINA worker (run_deployment.py).
        LOG.warning('Ignoring invalid MINA_ENABLED_STARTERS: expected a JSON list of Starter Task IDs, for example ["main"]')
        return None
    starters = {task.id for task in project.tasks if task.kind == 'starter'}
    unknown = sorted(set(selected) - starters)
    if unknown:
        LOG.warning('MINA_ENABLED_STARTERS names unknown Starter Tasks: %s (packaged: %s)',
                    ', '.join(unknown), ', '.join(sorted(starters)) or 'none')
    return set(selected)


async def _run_cli_task(task_id, payload, environment, raw_output=False, correlation_id=None):
    _warn_missing_secrets(environment)
    try:
        result = await run_task(task_id, payload, environment, raw_output=raw_output, correlation_id=correlation_id)
    except BaseException:
        await _drain_background(cancel=True)
        raise
    await _drain_background()
    return result


async def _run_cli_batch(args):
    from .batch_file import run_batch
    project = prepare(args.environment)
    _find_task(project, args.task)
    _warn_missing_secrets(args.environment)
    try:
        counts = await run_batch(lambda payload: _run_prepared(project, args.task, payload, args.raw_output),
                                 args.batch_file, args.output_file, args.concurrency, args.resume, console=args.results)
    except BaseException:
        await _drain_background(cancel=True)
        raise
    await _drain_background()
    return counts


def _release_intake(task_id, admitted, ok):
    if admitted:
        OPS.release(task_id, ok)
    return False


async def _replay_job(path, environment):
    """Run one failed (or manually triggered) job again, started the way its intake started it."""
    try:
        with open(path, encoding='utf-8-sig') as stream:
            job = loads_exact(stream.read())
    except OSError as error:
        raise ValueError(f'Cannot read --replay-file {path}: {error.strerror or error}') from None
    except (ValueError, RecursionError):  # the content can hold business data; do not repeat it
        raise ValueError(f'{path} is not a MINA failed-job record (not valid JSON)') from None
    if not isinstance(job, dict):
        raise ValueError(f'{path} is not a MINA failed-job record (expected a JSON object)')
    project = prepare(environment)
    if job.get('mode') == 'store':
        # An operator action from the Control Plane on message stores or golden records; no Task runs.
        try:
            from application.engine import integration_stores
        except ImportError:
            return {'status': 'failed', 'fault': {'message': 'This application does not use message stores or golden records'}}
        try:
            output = await asyncio.to_thread(integration_stores.control, integration_stores.scope_of(project.id, project.active_environment),
                                             job.get('input') if isinstance(job.get('input'), dict) else {})
        except integration_stores.StoreFault as error:
            return {'status': 'failed', 'fault': {'message': str(error), 'faultCode': error.fault_type}}
        return {'status': 'completed', 'output': output}
    task = _find_task(project, job.get('taskId'))
    payload, entry, extra = replay_arguments(job, task)
    try:
        result = await _run_job(task, payload, {item.id: item for item in project.resources},
                                _properties(project, project.active_environment), entry, project, **extra)
    except BaseException:
        await _drain_background(cancel=True)
        raise
    await _drain_background()
    _record(result)
    report = {'status': result.status, 'correlationId': result.correlation_id, 'runId': result.run_id,
              'durationMs': result.duration_ms}
    if result.status == 'completed':
        report['output'] = result.output
    else:
        report['fault'] = RuntimeOps.fault_of(result)
    return report


async def _run_startup_task(project, task, failures: list) -> None:
    """Run a Starter Task that has no listener once. Its failure is reported when
    the other Starter Tasks have finished; it never stops them."""
    try:
        await _job(_run_prepared(project, task.id, {}, capture_failed=True))
        OPS.count_job(task.id, 'startup', True)
    except Exception as error:
        OPS.count_job(task.id, 'startup', False)
        failures.append(error)
        LOG.error('Starter Task %s failed; the other Starter Tasks are not affected: %s', task.name, error)


async def _run_starter_jobs(jobs):
    workers = [asyncio.create_task(job) for job in jobs]
    try:
        return await asyncio.gather(*workers)
    finally:
        for worker in workers:
            if not worker.done() and not worker.cancelling():
                worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)


async def _qualify_task(args):
    from .qualification import qualify
    payload = _task_input(args)
    project = prepare(args.environment)
    _find_task(project, args.qualify_task)
    try:
        return await qualify(
            lambda: _run_prepared(project, args.qualify_task, deepcopy(payload)),
            iterations=args.iterations, concurrency=args.concurrency, duration_seconds=args.duration_seconds,
            max_error_rate=args.max_error_rate, max_p95_ms=args.max_p95_ms,
            max_memory_growth_mb=args.max_memory_growth_mb)
    finally:
        await _drain_background(cancel=bool(asyncio.current_task().cancelling()))


def _listener_context(project, task, resources, properties, environment: str) -> dict:
    return {'input': {}, 'vars': {}, 'last': {}, 'resources': resources, 'properties': properties,
            'project': project, 'runtime': RUNTIME, 'logs': [], 'activities': {},
            'tasks': {task.id: {'name': task.name, 'activities': {}}},
            'context': {'taskId': task.id, 'activityId': '', 'environment': environment},
            'transport': {}, '_deliveryScope': set(), '_eventReceive': True}


async def _receive_forever(project, task, event, environment: str) -> None:
    resources = {item.id: item for item in project.resources}
    properties = _properties(project, environment)
    context = {'properties': properties, 'input': {}, 'last': {}, 'vars': {}, 'context': {}, 'project': project}
    cfg = RUNTIME.resolve(event.config, context)
    sap = event.type == 'sap'
    resource = resources.get(cfg.get('resourceId')) if sap else None
    sap_cfg = {**RUNTIME.resolve_sap_connection(resource.config, context), **cfg} if resource else cfg
    source = str(sap_cfg.get('messagingSource') or '').strip().lower().replace(' ', '')
    native_sap = sap and (cfg.get('operation') != 'idoc_listener' or source in
                          ('', 'nomessaging', 'direct', 'sapjcorfc/idoc_inbound_asynchronous'))
    try:
        workers = max(1, min(64, int(sap_cfg.get('maxConcurrentIdocs') or sap_cfg.get('maximumConnections') or sap_cfg.get('connectionCount') or 8))) if native_sap else 1  # as in Studio Run, RFC callers do not wait for each other
    except (TypeError, ValueError):
        workers = 8
    mllp = event.type == 'basic' and cfg.get('operation') == 'mllp_receive'
    if event.type in ('kafka', 'pubsub', 'ems', 'jms') or mllp:
        workers = RUNTIME.listener_worker_count(event.type, cfg)
    receive_lock = asyncio.Lock()
    from uuid import uuid4
    owners = [uuid4().hex for _ in range(workers)]

    link = ListenerLink(event.name)
    if event.type != 'timer':
        OPS.watch_link(task.id, event.type, link)

    def note_gateway(output):
        """JCo registers again at the SAP gateway by itself; make that visible."""
        state = output.pop('gatewayState', None)
        for detail in output.get('jcoDiagnostics') or ():
            if detail.get('level') in ('WARNING', 'ERROR'):
                LOG.log(getattr(logging, detail['level']), '%s: %s%s', event.name, detail.get('message'), f": {detail['error']}" if detail.get('error') else '')
        message = None
        if state == 'lost':
            failure = link.failed('gateway', ConnectionError(output.get('gatewayMessage') or 'the SAP gateway connection was lost'))
            if failure.message: LOG.log(getattr(logging, failure.level), '%s', failure.message)
        elif state == 'connected' and (message := link.working('gateway')):
            LOG.info('%s', message)
        if state: OPS.write_status()

    async def worker(index: int):
        retry_delay = 1.0
        seen_files = None
        while not _stopping():
            context = _listener_context(project, task, resources, properties, environment)
            context['_listenerLoop'] = owners[index]  # keeps one broker connection for this worker
            delivery_id = listener_key = None
            transport: dict[str, Any] = {}
            admitted = False

            def timer_waiting(delay):
                """An idle timer reports its next run and does not count as work in progress."""
                nonlocal admitted
                admitted = _release_intake(task.id, admitted, None)
                OPS.note_next_run(task.id, delay)
            if event.type == 'timer':
                context['_timerWaiting'] = timer_waiting
            try:
                await OPS.admit(task.id, event.type)  # pause / limits / breaker: wait before receiving
                admitted = True
                if sap:
                    async with receive_lock:
                        output = await RUNTIME.execute_with_policy(event, context)
                else:
                    output = await RUNTIME.execute_with_policy(event, context)
                if event.type == 'timer':
                    # The wait for the scheduled time can take days: apply the intake controls again now.
                    admitted = _release_intake(task.id, admitted, None)
                    OPS.note_next_run(task.id, None)
                    if isinstance(output, dict) and output.get('triggerMode') == 'cron' and OPS.settings(task.id).get('paused') is True:
                        LOG.info('%s: the run of %s is skipped because the Starter Task is paused', event.name, output.get('scheduledTime'))
                        continue
                    await OPS.admit(task.id, event.type)
                    admitted = True
                if restored := link.working(index):
                    LOG.info('%s', restored)
                    OPS.write_status()
                if native_sap and isinstance(output, dict):
                    note_gateway(output)
                if event.type == 'file':
                    from .engine.file_operations import file_poll_events
                    output, seen_files = file_poll_events(output, cfg, seen_files)
                if not _event_available(output):
                    admitted = _release_intake(task.id, admitted, None)
                    retry_delay = 1.0  # nothing waits: the next message that fails is a new problem
                    await asyncio.sleep(max(.1, float(cfg.get('pollInterval') or 1)) if event.type in ('file', 'basic') and not mllp else .1)
                    continue
                if native_sap and isinstance(output, dict):
                    delivery_id = output.pop('_sapDeliveryId', None)
                    listener_key = output.pop('_sapListenerKey', None)
                    transport = {'deliveryId': delivery_id, 'listenerKey': listener_key,
                                 'functionName': output.get('functionName'), 'operation': event.config.get('operation'),
                                 'invocationProtocol': output.get('invocationProtocol')}
                if _stopping() and (context['_deliveryScope'] or delivery_id or event.type in ('timer', 'file')):
                    if delivery_id:  # SAP sends it again
                        sap_adapter.acknowledge_idoc(listener_key, delivery_id, False)
                        transport['completed'] = True
                    return  # received while shutting down: released (redelivered) below
                # A message that was acknowledged on receipt exists only here: its job still runs, within the shutdown time.
                try:
                    result = await _job(_run_job(task, output, resources, properties, event.id, project,
                                                 event_output=output, transport=transport,
                                                 delivery_scope=context['_deliveryScope']))
                finally:
                    await RUNTIME.release_delivery_scope(context['_deliveryScope'])
                if delivery_id and listener_key and not transport.get('completed'):
                    protocol = str(transport.get('invocationProtocol') or 'Request/Reply').lower().replace('-', '').replace('/', '')
                    needs_reply = transport['operation'] == 'rfc_bapi_listener' and protocol in ('requestreply', 'srfc')
                    sap_adapter.acknowledge_idoc(listener_key, delivery_id, result.status == 'completed' and not needs_reply)
                    transport['completed'] = True
                    if needs_reply and result.status == 'completed':
                        LOG.error('RFC/BAPI request completed without a Reply from RFC/BAPI activity and was rolled back')
                _record(result)
                if result.status != 'completed':
                    OPS.capture_failure(task, event, output, result, 'event')
                admitted = _release_intake(task.id, admitted, result.status == 'completed')
                if result.status != 'completed' and event.type == 'file':
                    # Report the files of a failed job again on the next poll.
                    from .engine.file_operations import file_poll_redeliver
                    seen_files = file_poll_redeliver(output, cfg, seen_files)
                if event.type == 'file' and event.config.get('operation') == 'poll':
                    from .engine.file_operations import file_poll_finish
                    for problem in await asyncio.to_thread(file_poll_finish, output, cfg, result.status == 'completed'):
                        LOG.warning('%s: %s', event.name, problem)
                if result.status != 'completed' and event.type not in ('timer', 'file') and not delivery_id and not mllp:
                    # A poisoned message can be redelivered immediately after recovery.
                    # SAP and HL7 senders already have their answer and resend on their own schedule, so others go on.
                    await asyncio.sleep(retry_delay)
                    retry_delay = min(30.0, retry_delay * 2)
                    continue
                retry_delay = 1.0
                if native_sap and isinstance(output, dict) and output.get('mock'):
                    await asyncio.sleep(.1)
                if event.type == 'timer':
                    repeat, delay = timer_repeat(cfg, output)
                    if not repeat: return
                    OPS.note_next_run(task.id, delay)
                    if delay: await asyncio.sleep(delay)
                elif event.type == 'file':
                    await asyncio.sleep(max(.1, float(cfg.get('pollInterval') or 1)))
            except asyncio.CancelledError:
                if delivery_id and listener_key and not transport.get('completed'):
                    sap_adapter.acknowledge_idoc(listener_key, delivery_id, False)
                raise
            except Exception as error:
                await RUNTIME.release_delivery_scope(context['_deliveryScope'])
                if delivery_id and listener_key and not transport.get('completed'):
                    try: sap_adapter.acknowledge_idoc(listener_key, delivery_id, False)
                    except Exception: LOG.exception('SAP rollback failed')
                failure = link.failed(index, error)
                if failure.message:
                    # The stack of a broken connection says nothing; that of a defect does.
                    LOG.log(getattr(logging, failure.level), '%s', failure.message,
                            exc_info=isinstance(error, (TypeError, AttributeError, LookupError, NameError, AssertionError)))
                else:
                    LOG.debug('%s listener is still failing', event.name, exc_info=True)
                admitted = _release_intake(task.id, admitted, None)  # nothing is in work while it waits
                OPS.write_status()
                await asyncio.sleep(failure.delay)
            finally:
                _release_intake(task.id, admitted, None)
                if context['_deliveryScope']:
                    await RUNTIME.release_delivery_scope(context['_deliveryScope'])

    try:
        await _run_starter_jobs(worker(index) for index in range(workers))
    finally:
        for owner in owners:
            await asyncio.shield(asyncio.to_thread(RUNTIME.close_listener_clients, owner=owner))
        if native_sap:
            try: sap_adapter.stop_listener(sap_cfg, sap_listener_owner(project.id, task.id, event.id))
            except Exception: LOG.exception('SAP listener shutdown failed')


def _http_listeners(project, listeners, environment: str) -> tuple[list, Any]:
    """(task and event, connection, activity settings) of every HTTP listener, and the function that runs a request."""
    resources = {item.id: item for item in project.resources}; properties = _properties(project, environment)
    context = {'properties': properties, 'input': {}, 'last': {}, 'vars': {}, 'context': {}, 'project': project}
    routes=[]
    port = (os.environ.get('MINA_HTTP_PORT') or '').strip()
    if port and not (port.isascii() and port.isdigit() and 1 <= int(port[:6]) <= 65535):
        raise ValueError(f'MINA_HTTP_PORT must be a port number between 1 and 65535, not {port}')
    for task,event in listeners:
        config=RUNTIME.resolve(event.config,context)
        resource=resources.get(str(config.get('resourceId') or ''))
        if config.get('resourceId') and resource is None:  # every request would fail
            raise ValueError(f'HTTP listener {event.name} of Task {task.name} uses the shared connection {config["resourceId"]!r}, which is not in this project')
        connection=RUNTIME.resolve(resource.config,context) if resource else {}
        if os.environ.get('MINA_HTTP_HOST'):config['host']=os.environ['MINA_HTTP_HOST']
        if port:config['port']=int(port)
        routes.append(((task,event),connection,config))
    async def handle(metadata,payload):
        task, event = metadata
        if _stopping():
            from .engine.http_transport import HTTPFault
            error = HTTPFault('Service is shutting down', 'HTTP_CAPACITY', 503)
            error.headers = {'Retry-After': '5', 'Connection': 'close'}
            raise error
        refused = OPS.try_admit(task.id, event.type)
        if refused:
            from .engine.http_transport import HTTPFault
            error = HTTPFault(f'Intake refused: {refused[0]}', 'HTTP_CAPACITY', refused[1])
            error.headers = {'Retry-After': str(max(1, int(refused[2] + .999)))}
            raise error
        capture = {} if os.environ.get('MINA_FORWARD_HTTP_STATUS') == '1' else None
        try:
            result = await _job(_run_job(task, payload, resources, properties, event.id, project, execution_capture=capture))
        except BaseException as error:
            OPS.release(task.id, None if isinstance(error, asyncio.CancelledError) else False)
            raise
        try:
            _record(result)
            if result.status != 'completed':
                OPS.capture_failure(task, event, payload, result, 'entry')
        finally:
            OPS.release(task.id, result.status == 'completed')
        if result.status != 'completed':
            if _timed_out(result):
                from .engine.http_transport import HTTPFault
                raise HTTPFault('The request took too long', 'HTTP_TIMEOUT', 504)
            if capture and 'httpStatus' in capture:
                from .engine.http_transport import http_status_fault
                raise http_status_fault(capture['httpStatus'], {})
            raise RuntimeError('HTTP integration failed')
        return result.output
    return routes, handle


async def _serve_http(project, listeners, environment: str) -> None:
    from .engine.http_server import serve
    from .runtime_heartbeat import mark_ready
    routes, handle = _http_listeners(project, listeners, environment)
    async def announce():
        await _HTTP_READY.wait()
        mark_ready()
    announcement = asyncio.create_task(announce())
    try:
        await serve(routes,handle,_HTTP_READY)
    finally:
        announcement.cancel()


def _starter_event(task):
    events = effective_event_activities(task.activities, task.transitions)
    event = events[0] if events and events[0].type != 'start' else None
    if event is None and task.id in EVENT_IDS:
        event = next(item for item in task.activities if item.id == EVENT_IDS[task.id])
    return event


async def _run_live(project, enabled_ids: set | None, environment: str) -> None:
    """Run the Starter Tasks that the Data Plane wants now, and start and stop them when it changes its mind."""
    global _STARTED, _HTTP_READY
    from .runtime_heartbeat import mark_ready
    tasks = [task for task in project.tasks if task.kind == 'starter']
    enabled = _LIVE.initial({task.id for task in tasks} if enabled_ids is None else enabled_ids)
    work, listeners, failures = {}, [], []
    for task in tasks:
        event = _starter_event(task)
        if event is None:
            work[task.id] = lambda task=task: _run_startup_task(prepare(environment), task, failures)
        elif event.type in ('http_listener', 'rest', 'soap'):
            listeners.append((task, event))
        else:
            work[task.id] = lambda task=task, event=event: _receive_forever(project, task, event, environment)
        OPS.metric_starters[task.id] = event.type if event is not None else 'startup'
    http, routes, handle = None, [], None
    if listeners:
        from .engine import http_server as http
        routes, handle = _http_listeners(project, listeners, environment)
    _HTTP_READY = asyncio.Event()

    def ready():
        _HTTP_READY.set()
        mark_ready()
        if not _LIVE.enabled:
            LOG.info('All Starter Tasks are stopped; Python application remains idle')

    async def finished():
        await _drain_background()
        if failures:
            raise failures[0]
    _STARTED = True
    status_reporter = asyncio.create_task(OPS.status_loop())
    try:
        await _LIVE.run({task.id: task.name for task in tasks}, enabled, work, {route[0][0].id: route for route in routes}, handle, http,
                        ready, lambda level, message: LOG.log(getattr(logging, level), '%s', message), OPS.stopped, finished)
    except BaseException:
        await _drain_background(cancel=True)
        raise
    finally:
        status_reporter.cancel()


async def run_application(environment_name: str | None = None) -> None:
    global _STARTED, _HTTP_READY, _LIVE
    from .runtime_heartbeat import mark_ready
    project = prepare(environment_name)
    environment_name = project.active_environment
    _job_timeout()  # refuse a bad value before the first job
    RUNTIME.slow_step_seconds()
    _warn_missing_secrets(environment_name)
    OPS.watch(project)
    enabled = os.environ.get('MINA_ENABLED_STARTERS')
    enabled_ids = _enabled_starters(enabled, project) if enabled else None
    _LIVE = LiveStarters.from_environment(_grace_seconds)
    if _LIVE is not None:
        return await _run_live(project, enabled_ids, environment_name)
    starters = [task for task in project.tasks if task.kind == 'starter' and (enabled_ids is None or task.id in enabled_ids)]
    if not starters:
        if not os.environ.get('MINA_DEPLOYMENT_ID'):
            raise ValueError('No Starter Tasks are enabled')
        LOG.info('All Starter Tasks are stopped; Python application remains idle')
        _STARTED = True
        mark_ready()
        await asyncio.Event().wait()
    jobs = []
    failures: list = []
    http_listeners = []
    for task in starters:
        event = _starter_event(task)
        if event is None:
            jobs.append(_run_startup_task(prepare(environment_name), task, failures))
        elif event.type in ('http_listener', 'rest', 'soap'):
            http_listeners.append((task, event))
        else:
            jobs.append(_receive_forever(project, task, event, environment_name))
        OPS.metric_starters[task.id] = event.type if event is not None else 'startup'
    _HTTP_READY = asyncio.Event() if http_listeners else None
    if http_listeners: jobs.append(_serve_http(project, http_listeners, environment_name))
    else: mark_ready()
    _STARTED = True
    status_reporter = asyncio.create_task(OPS.status_loop())  # returns at once unless a Data Plane asked for status
    try:
        await _run_starter_jobs(jobs)
    except BaseException:
        await _drain_background(cancel=True)
        raise
    await _drain_background()
    if failures:
        raise failures[0]
    if os.environ.get('MINA_DEPLOYMENT_ID'):
        await asyncio.Event().wait()


def _task_input(args):
    try:
        return _read_task_input(args)
    except RecursionError:
        raise ValueError('The input is nested too deeply') from None


def _read_task_input(args):
    if getattr(args, 'input_file', None) is None:
        try:
            return loads_exact(args.input)
        except ValueError as error:
            raise ValueError(f'--input is not valid JSON: {error}') from None
    if args.input_file == '-':
        try:  # UTF-8 whatever the console code page is, as for a file
            return loads_exact(sys.stdin.buffer.read().decode('utf-8-sig'))
        except ValueError as error:
            raise ValueError(f'The standard input is not valid JSON: {error}') from None
    try:
        with open(args.input_file, encoding='utf-8-sig') as stream:
            return loads_exact(stream.read())
    except OSError as error:
        raise ValueError(f'Cannot read --input-file {args.input_file}: {error.strerror or error}') from None
    except ValueError as error:
        raise ValueError(f'--input-file {args.input_file} is not valid JSON: {error}') from None


class _JsonLogFormatter(logging.Formatter):
    """One JSON object per line. Activity and job records are already JSON
    objects: they are written as they are, with the logger name added."""

    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        entry = None
        if message.startswith('{'):
            try:
                entry = json.loads(message, parse_constant=str)  # NaN and Infinity are not JSON
            except (ValueError, RecursionError):
                entry = None
        if not isinstance(entry, dict):
            entry = {'time': self.formatTime(record), 'level': record.levelname, 'message': message}
        # A JSON object logged by a Python Invoke or a library has no time or level of its own.
        entry.setdefault('time', self.formatTime(record))
        entry.setdefault('level', record.levelname)
        entry.setdefault('logger', record.name)
        if record.exc_info:
            entry['stackTrace'] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


def _hide_url_secrets(record: logging.LogRecord) -> bool:
    """httpx logs the whole URL of every request at INFO. API keys and signatures
    travel in the query string: keep the parameter names, drop the values."""
    if isinstance(record.args, tuple):
        record.args = tuple(_without_url_secrets(value) if type(value).__name__ == 'URL' else value for value in record.args)
    return True


def _without_url_secrets(url) -> str:
    import re
    base, mark, query = str(url).partition('?')
    base = re.sub(r'(?<=://)[^/]*@', '********@', base)
    return base + mark + re.sub(r'=[^&]*', '=********', query)


def _protect_library_logs() -> None:
    http = logging.getLogger('httpx')
    if _hide_url_secrets not in http.filters:
        http.addFilter(_hide_url_secrets)
    for name in ('hpack', 'websockets'):  # their DEBUG output lists Authorization headers
        logger = logging.getLogger(name)
        if logger.level == logging.NOTSET:
            logger.setLevel(logging.INFO if logging.getLogger().level < logging.INFO else logging.NOTSET)


def _log_setting(name: str, default: int, minimum: int, problems: list) -> int:
    value = os.environ.get(name)
    if value in (None, ''):
        return default
    try:
        number = int(value)
        if number < minimum:
            raise ValueError
        return number
    except ValueError:
        problems.append(f'{name}={value!r} is not a whole number of at least {minimum}; using {default}')
        return default


def _log_files_handler(path, max_bytes: int, files: int) -> logging.Handler:
    """MINA_LOG_MAX_FILES: at most ``files`` files (the active one included) of
    about ``max_bytes`` each: ``path``, ``path.1`` (newest rotated) ... ``path.<files-1>``.

    On Windows a file that another process holds open (a log viewer, the
    Control Plane reading the log, a virus scanner) cannot be renamed. Each
    rename is retried briefly; if the file stays busy the record still goes to
    the active file and rotation is tried again a second later. A reader can
    delay rotation but never stops logging or loses a record."""
    import time
    from logging.handlers import RotatingFileHandler

    class LogFiles(RotatingFileHandler):
        retry_seconds = 1.0

        def __init__(self):
            super().__init__(path, maxBytes=max_bytes, backupCount=files - 1, encoding='utf-8', errors='backslashreplace')
            self.retry_at = 0.0
            self.reported = False

        def shouldRollover(self, record):  # noqa: N802 - logging API
            if time.monotonic() < self.retry_at:
                return False
            return super().shouldRollover(record)

        @staticmethod
        def attempt(action, *args):
            for delay in (0.02, 0.05, 0.1, 0.2, None):
                try:
                    return action(*args)
                except PermissionError:
                    if delay is None:
                        raise
                    time.sleep(delay)

        @staticmethod
        def truncate(name):
            with open(name, 'w', encoding='utf-8'):
                pass

        def rotate_files(self):
            base = self.baseFilename
            if self.backupCount < 1:
                self.attempt(self.truncate, base)  # one file: start it again
                return
            # The active file is the one most likely held open by a reader:
            # move it aside first, so a busy file leaves the backups untouched.
            # A file left aside by an earlier, interrupted rotation is finished first.
            pending = f'{base}.rotating'
            if not os.path.exists(pending):
                self.attempt(os.replace, base, pending)
            for index in range(self.backupCount - 1, 0, -1):
                source = f'{base}.{index}'
                if os.path.exists(source):
                    self.attempt(os.replace, source, f'{base}.{index + 1}')
            self.attempt(os.replace, pending, f'{base}.1')

        def doRollover(self):  # noqa: N802 - logging API
            if self.stream:
                self.stream.close()
                self.stream = None
            try:
                self.rotate_files()
                self.reported = False
            except OSError as error:
                self.retry_at = time.monotonic() + self.retry_seconds
                if not self.reported:
                    self.reported = True
                    sys.stderr.write(f'MINA_LOG_FILE rotation delayed: {error}\n')
            self.stream = self._open()

    return LogFiles()


def _log_console(problems: list) -> bool:
    value = str(os.environ.get('MINA_LOG_CONSOLE') or '').strip().lower()
    if value in ('', '1', 'true', 'yes', 'on'):
        return True
    if value in ('0', 'false', 'no', 'off'):
        return False
    problems.append(f'MINA_LOG_CONSOLE={value!r} is not 0 or 1; using 1')
    return True


def _configure_logging() -> None:
    """MINA_LOG_LEVEL, MINA_LOG_FORMAT, MINA_LOG_FILE (rotated by size) and MINA_LOG_CONSOLE."""
    problems: list[str] = []
    # MINA_LOG_LEVEL is documented in lower case (info, warning) for the Studio
    # runtime; Python logging accepts only upper-case names and refused to start.
    requested = str(os.environ.get('MINA_LOG_LEVEL') or 'INFO').strip().upper()
    level = logging.getLevelName(requested)
    if not isinstance(level, int):
        problems.append(f'MINA_LOG_LEVEL={requested!r} is not DEBUG, INFO, WARNING, ERROR or CRITICAL; using INFO')
        level = logging.INFO
    style = str(os.environ.get('MINA_LOG_FORMAT') or 'text').strip().lower()
    if style not in ('text', 'json'):
        problems.append(f'MINA_LOG_FORMAT={style!r} is not text or json; using text')
        style = 'text'
    formatter = _JsonLogFormatter() if style == 'json' else logging.Formatter('%(asctime)s %(levelname)s %(message)s')
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    console = _log_console(problems)
    path = str(os.environ.get('MINA_LOG_FILE') or '').strip()
    if path:
        from logging.handlers import RotatingFileHandler
        from pathlib import Path
        max_bytes = _log_setting('MINA_LOG_MAX_BYTES', 10 * 1024 * 1024, 1024, problems)
        backups = _log_setting('MINA_LOG_BACKUP_COUNT', 5, 0, problems)
        files = 0
        if str(os.environ.get('MINA_LOG_MAX_FILES') or '').strip():
            files = _log_setting('MINA_LOG_MAX_FILES', backups + 1, 1, problems)
        if files > 100:
            problems.append(f'MINA_LOG_MAX_FILES={files} is more than 100; using 100')
            files = 100
        target = Path(path).expanduser()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            # MINA_LOG_BACKUP_COUNT=0 keeps one file that is never rotated.
            handlers.append(_log_files_handler(target, max_bytes, files or backups + 1) if files or backups else
                            RotatingFileHandler(target, maxBytes=0, backupCount=0, encoding='utf-8', errors='backslashreplace'))
        except OSError as error:
            problems.append(f'Cannot write MINA_LOG_FILE {path}: {error.strerror or error}; logging to the console only')
        else:
            if not console:
                handlers.pop(0)  # MINA_LOG_CONSOLE=0: the file is the log
    elif not console:
        problems.append('MINA_LOG_CONSOLE=0 needs MINA_LOG_FILE; logging to the console')
    for handler in handlers:
        handler.setFormatter(formatter)
    logging.basicConfig(level=level, handlers=handlers)
    _protect_library_logs()
    for problem in problems:
        LOG.warning(problem)


def _result_text(result) -> str:
    try:
        return dumps_exact(result, default=str)
    except (TypeError, ValueError, RecursionError) as error:
        raise RuntimeError(f'The Task completed, but its result cannot be written as JSON: {str(error).splitlines()[0]}') from error


def _report_failure(error: BaseException) -> int:
    """Log why the application stopped and return its exit code.

    A failed task (1) and a configuration problem (2) are reported in one line
    an operator can act on; any other error keeps its traceback, as does
    every failure at MINA_LOG_LEVEL=DEBUG.
    """
    configuration = isinstance(error, (ValueError, OSError))
    detail = f'{type(error).__name__}: {error}'
    if (configuration or isinstance(error, RuntimeError)) and not LOG.isEnabledFor(logging.DEBUG):
        LOG.error('Python application failed: %s', detail)
    else:
        LOG.error('Python application failed: %s', detail, exc_info=error)
    return 2 if configuration else 1


def main() -> int:
    parser = build_parser(PACKAGED_ENVIRONMENTS, os.environ.get('MINA_ENVIRONMENT') or DEFAULT_ENVIRONMENT)
    args = parser.parse_args()
    if args.input_file is not None and not (args.task or args.qualify_task):
        parser.error('--input-file requires --task or --qualify-task')
    if args.batch_file is not None and not args.task:
        parser.error('--batch-file requires --task')
    if args.correlation_id is not None and (not args.task or args.batch_file is not None):
        parser.error('--correlation-id requires --task and one input')
    if not 0 < args.timeout_seconds <= 300:
        parser.error('--timeout-seconds must be above 0 and at most 300')
    if args.output_file is not None and args.batch_file is None:
        parser.error('--output-file requires --batch-file')
    if args.resume and args.output_file is None:
        parser.error('--resume requires --batch-file and --output-file')
    if args.timings and not (args.task or args.qualify_task or args.replay_file):
        parser.error('--timings requires --task, --qualify-task or --replay-file')
    # Logs and results are UTF-8 whatever the OS locale: on Windows the ANSI code
    # page cannot encode every logged value, and Data Plane agents read UTF-8.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='backslashreplace')
        except (AttributeError, ValueError, OSError):
            pass
    _configure_logging()
    _SETTINGS.clear()
    _SETTINGS.update(args.settings)
    if args.job_timeout is not None:
        os.environ['MINA_JOB_TIMEOUT_SECONDS'] = str(args.job_timeout)
    code = 0
    global _TIMINGS
    _TIMINGS = _Timings() if args.timings else None
    # What a custom Python step prints must not mix with the JSON result of a command.
    args.results = sys.stdout
    if args.task or args.qualify_task or args.replay_file:
        sys.stdout = sys.stderr
    try:
        if args.check:
            from .diagnostics import check_runtime
            report = check_runtime(args.environment, _SETTINGS)
            print(json.dumps(report, indent=2))
            return 0 if report['ready'] else 2
        if args.version:
            project = build_project()
            print(f'{project.name} {project.packaging.get("version") or ""}'.strip(), f'({project.id}, Python {sys.version.split()[0]})')
            return 0
        if args.list_tasks:
            from .batch_file import task_list
            print(json.dumps(task_list(prepare(args.environment), _starter_event), indent=2))
            return 0
        if args.show_config:
            from .connection_probe import as_text, show_config
            print(as_text(show_config(prepare(args.environment), build_project(), _overrides(), os.environ)))
            return 0
        if args.check_connections:
            from .connection_probe import as_text, check_connections
            project = prepare(args.environment)
            report = check_connections(project, _properties(project, args.environment), _starter_event, timeout=args.timeout_seconds)
            print(as_text(report))
            return 0 if report['ready'] else 2
        if args.qualify_task:
            report = _run_async(_until_terminated(_qualify_task(args)))
            print(json.dumps(report, indent=2, default=str), file=args.results)
            return 0 if report['passed'] else 3
        if args.replay_file:
            report = _run_async(_until_terminated(_replay_job(args.replay_file, args.environment)))
            print(_result_text(report), file=args.results)
            return 0 if report['status'] == 'completed' else 4
        if args.batch_file is not None:
            return 1 if _run_async(_until_terminated(_run_cli_batch(args)))['failed'] else 0
        if args.task:
            print(_result_text(_run_async(_until_terminated(_run_cli_task(
                args.task, _task_input(args), args.environment, args.raw_output, args.correlation_id)))), file=args.results)
        else:
            from .runtime_heartbeat import with_runtime_heartbeat
            from .health_port import with_health_port

            async def application():  # built only when it starts: a refused health port leaves nothing behind
                await with_runtime_heartbeat(run_application(args.environment))
            _run_async(_until_stopped(with_health_port(application(), _health, _metrics, _jobs)))
    except KeyboardInterrupt:
        # Ctrl+C ends a running application cleanly; it interrupts a single job.
        code = 130 if (args.task or args.qualify_task or args.replay_file) else 0
    except _Terminated:
        LOG.warning('Stop signal received: the command was cancelled')
        code = 143
    except Exception as error:
        code = _report_failure(error)
    finally:
        sys.stdout = args.results
        if _TIMINGS is not None and _TIMINGS.steps:
            print(_TIMINGS.report(build_project().tasks), file=sys.stderr)
        RUNTIME.close_publishers()
        # Outbound SAP JCo pools, Dynamic Connection sessions and any listener
        # still registered are JVM child processes: stop them with the
        # application instead of leaving them to the agent's process-tree kill
        # (or orphaned when the engine runs without an agent). Only when the
        # SAP connector was loaded: exports without SAP do not ship it.
        loaded_sap = sys.modules.get(f'{__package__}.engine.sap')
        if loaded_sap is not None:
            try: loaded_sap.sap_adapter.close_all()
            except Exception: LOG.exception('SAP JCo processes could not be closed')
    if _STOP_REQUESTED:
        _exit_past_blocked_threads(code)
    return code


if __name__ == '__main__':
    raise SystemExit(main())
