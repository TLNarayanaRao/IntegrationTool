"""Python-native deployment entry point for full-fidelity exported workflows.

The bundled execution engine is the same Python engine Studio uses. The
project, tasks, resources, and profiles are constructed by Python modules;
no Mina JSON descriptor or source DSL is read at runtime.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import asyncio
import json
import logging
import os
import sys
from typing import Any

from .engine.models import effective_event_activities
from .engine.flow_intake import event_available as _event_available, timer_repeat
from .engine.runtime import WorkflowRuntime
from .engine.json_exact import dumps_exact
from .engine.sap import sap_adapter
from .diagnostics import deployment_overrides, typed_override
from .deployment_values import environment_overrides
from .project import DEFAULT_ENVIRONMENT, EVENT_IDS, PACKAGED_ENVIRONMENTS, build_project
from .runtime_ops import RuntimeOps, replay_arguments


LOG = logging.getLogger('mina.python')
TIMING_LOG = LOG.getChild('timing')
TIMING_LOG.setLevel(logging.INFO)
RUNTIME = WorkflowRuntime()
OPS = RuntimeOps.from_environment()  # Data Plane intake controls and failed-job capture; inert when unset
_MISSING = object()


# Graceful shutdown. SIGTERM (containers), SIGINT (Ctrl+C) and SIGBREAK
# (Windows Ctrl+Break) stop intake; jobs already running finish within
# MINA_SHUTDOWN_GRACE_SECONDS (default 30) before anything is cancelled.
_STOP: asyncio.Event | None = None
_IN_FLIGHT: set = set()
# Read by the optional health port: starters running, HTTP listeners bound, receivers retrying.
_STARTED = False
_HTTP_READY: asyncio.Event | None = None
_RETRYING: set = set()


def _health() -> dict[str, Any]:
    ready = _STARTED and not _stopping() and (_HTTP_READY is None or _HTTP_READY.is_set())
    return {'status': 'ready' if ready else 'stopping' if _stopping() else 'starting',
            'jobsInFlight': len(_IN_FLIGHT), 'startersRetrying': len(_RETRYING)}


def _stopping() -> bool:
    return _STOP is not None and _STOP.is_set()


async def _job(work):
    """Run one job so a shutdown request lets it finish instead of cancelling it."""
    job = asyncio.ensure_future(work)
    _IN_FLIGHT.add(job)
    job.add_done_callback(_IN_FLIGHT.discard)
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
            LOG.warning('Second stop signal: cancelling %d in-flight job(s)', len(_IN_FLIGHT))
            for job in list(_IN_FLIGHT):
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
        LOG.info('Shutdown requested: intake stopped; waiting up to %gs for %d in-flight job(s)', grace, len(_IN_FLIGHT))
        if _IN_FLIGHT:
            _done, pending = await asyncio.wait(set(_IN_FLIGHT), timeout=grace)
            for job in pending:
                job.cancel()
            if pending:
                LOG.warning('Cancelled %d job(s) still running after the %gs shutdown grace period', len(pending), grace)
                await asyncio.gather(*pending, return_exceptions=True)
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
    """Secrets win over environment values (``MINA_SECRET_*`` > ``MINA_PROP_*``)."""

    def __init__(self, env, secrets):
        self.env, self.secrets = env, secrets

    def __contains__(self, key):
        return key in self.secrets or key in self.env

    def __getitem__(self, key):
        return self.secrets[key] if key in self.secrets else self.env[key]


def _resource_overrides(value, path, overrides):
    # Follow the same field and list-index paths as the package manifest.
    # Walk the packaged shape so unknown keys cannot create arbitrary fields.
    if path in overrides:
        return overrides[path]
    if isinstance(value, dict):
        return {k: _resource_overrides(v, f'{path}.{k}', overrides) for k, v in value.items()}
    if isinstance(value, list):
        return [_resource_overrides(v, f'{path}[{i}]', overrides) for i, v in enumerate(value)]
    return value


def prepare(environment: str | None = None):
    if environment is None:
        environment = os.environ.get('MINA_ENVIRONMENT', DEFAULT_ENVIRONMENT)
    project = build_project()
    if environment not in PACKAGED_ENVIRONMENTS:
        raise ValueError(f'Unknown packaged environment {environment!r}')
    project.active_environment = environment
    secrets = _secrets()
    env = environment_overrides()
    # Windows upper-cases environment variable names (MINA_PROP_app.limit is
    # seen as MINA_PROP_APP.LIMIT); match them case-insensitively there, as
    # the managed worker (run_deployment.apply_deployment_values) does.
    if os.name == 'nt':
        folded = {name.casefold(): value for name, value in env.items()}
        env = _FoldedOverrides(env, folded)
    overrides = _MergedOverrides(env, secrets)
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
    project.bind_memory_connections()
    return project


def _properties(project, environment: str) -> dict:
    return {value.key: value.value for value in project.properties[environment]}


def _stream_log_entry(entry: dict) -> None:
    """Write Log activity entries as they happen, so a job that hangs, is
    cancelled or runs long still shows its log output. Timing and lifecycle
    entries are completed later and stay with _record."""
    if 'activityName' not in entry or entry.get('kind') not in (None, 'library_log'):
        return
    LOG.log(getattr(logging, str(entry.get('level', 'INFO')).upper(), logging.INFO),
            json.dumps(entry, ensure_ascii=False, default=str))
    entry['_streamed'] = True


RUNTIME.log_sink = _stream_log_entry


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
        logger.log(getattr(logging, str(entry.get('level', 'INFO')).upper(), logging.INFO),
                   json.dumps(entry, ensure_ascii=False, default=str))


async def run_task(task_id: str, payload: Any = _MISSING, environment_name: str | None = None, *, raw_output: bool = False) -> Any:
    """Callable directly from a notebook or other Python host."""
    return await _run_prepared(prepare(environment_name), task_id, {} if payload is _MISSING else payload, raw_output)


async def _run_prepared(project, task_id, payload, raw_output=False, capture_failed=False):
    environment_name = project.active_environment
    task = next((item for item in project.tasks if item.id == task_id), None)
    if task is None: raise ValueError(f'Unknown task: {task_id}')
    capture = {} if raw_output else None
    result = await RUNTIME.run(task, payload, {item.id: item for item in project.resources},
                               _properties(project, environment_name), project=project, branch_output=capture)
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
        absent = missing_secrets(environment or os.environ.get('MINA_ENVIRONMENT', DEFAULT_ENVIRONMENT))
    except ValueError:
        return  # an unreadable MINA_SECRET_FILE / MINA_SECRET_VALUES is reported by prepare()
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


async def _run_cli_task(task_id, payload, environment, raw_output=False):
    _warn_missing_secrets(environment)
    try:
        result = await run_task(task_id, payload, environment, raw_output=raw_output)
    except BaseException:
        await _drain_background(cancel=True)
        raise
    await _drain_background()
    return result


async def _run_cli_batch(args):
    from .batch_file import run_batch
    project = prepare(args.environment)
    if not any(task.id == args.task for task in project.tasks):
        raise ValueError(f'Unknown task: {args.task}')
    _warn_missing_secrets(args.environment)
    try:
        counts = await run_batch(lambda payload: _run_prepared(project, args.task, payload, args.raw_output),
                                 args.batch_file, args.output_file, args.concurrency)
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
    with open(path, encoding='utf-8-sig') as stream:
        job = json.load(stream)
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
    task = next((item for item in project.tasks if item.id == job.get('taskId')), None)
    if task is None:
        raise ValueError(f'Unknown task: {job.get("taskId")}')
    payload, entry, extra = replay_arguments(job, task)
    try:
        result = await RUNTIME.run(task, payload, {item.id: item for item in project.resources},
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
    except Exception as error:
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
    if not any(task.id == args.qualify_task for task in project.tasks):
        raise ValueError(f'Unknown task: {args.qualify_task}')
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
    context = {'properties': properties, 'input': {}, 'last': {}, 'vars': {}, 'context': {}}
    cfg = RUNTIME.resolve(event.config, context)
    sap = event.type == 'sap'
    resource = resources.get(cfg.get('resourceId')) if sap else None
    sap_cfg = {**RUNTIME.resolve_sap_connection(resource.config, context), **cfg} if resource else cfg
    source = str(sap_cfg.get('messagingSource') or '').strip().lower().replace(' ', '')
    native_sap = sap and (cfg.get('operation') != 'idoc_listener' or source in
                          ('', 'nomessaging', 'direct', 'sapjcorfc/idoc_inbound_asynchronous'))
    parallel_idocs = native_sap and cfg.get('operation') == 'idoc_listener'
    try:
        workers = max(1, min(64, int(sap_cfg.get('maxConcurrentIdocs') or sap_cfg.get('maximumConnections') or sap_cfg.get('connectionCount') or 8))) if parallel_idocs else 1
    except (TypeError, ValueError):
        workers = 8
    receive_lock = asyncio.Lock()

    async def worker(index: int):
        retry_delay = receive_delay = 1.0
        seen_files = None
        while not _stopping():
            context = _listener_context(project, task, resources, properties, environment)
            delivery_id = listener_key = None
            transport: dict[str, Any] = {}
            admitted = False
            try:
                await OPS.admit(task.id, event.type)  # pause / limits / breaker: wait before receiving
                admitted = True
                if sap:
                    async with receive_lock:
                        output = await RUNTIME.execute_with_policy(event, context)
                else:
                    output = await RUNTIME.execute_with_policy(event, context)
                _RETRYING.discard(task.id)
                receive_delay = 1.0
                if event.type == 'file':
                    from .engine.file_operations import file_poll_events
                    output, seen_files = file_poll_events(output, cfg, seen_files)
                if not _event_available(output):
                    admitted = _release_intake(task.id, admitted, None)
                    await asyncio.sleep(max(.1, float(cfg.get('pollInterval') or 1)) if event.type in ('file', 'basic') else .1)
                    continue
                if native_sap and isinstance(output, dict):
                    delivery_id = output.pop('_sapDeliveryId', None)
                    listener_key = output.pop('_sapListenerKey', None)
                    transport = {'deliveryId': delivery_id, 'listenerKey': listener_key,
                                 'functionName': output.get('functionName'), 'operation': event.config.get('operation'),
                                 'invocationProtocol': output.get('invocationProtocol')}
                if _stopping():
                    return  # received while shutting down: released (redelivered) below
                try:
                    result = await _job(RUNTIME.run(task, output, resources, properties, event.id, project,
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
                if result.status != 'completed' and event.type not in ('timer', 'file'):
                    # A poisoned message can be redelivered immediately after recovery.
                    await asyncio.sleep(retry_delay)
                    retry_delay = min(30.0, retry_delay * 2)
                    continue
                retry_delay = 1.0
                if native_sap and isinstance(output, dict) and output.get('mock'):
                    await asyncio.sleep(.1)
                if event.type == 'timer':
                    repeat, delay = timer_repeat(cfg)
                    if not repeat: return
                    OPS.note_next_run(task.id, delay)
                    if delay: await asyncio.sleep(delay)
                elif event.type == 'file':
                    await asyncio.sleep(max(.1, float(cfg.get('pollInterval') or 1)))
            except asyncio.CancelledError:
                if delivery_id and listener_key and not transport.get('completed'):
                    sap_adapter.acknowledge_idoc(listener_key, delivery_id, False)
                raise
            except Exception:
                await RUNTIME.release_delivery_scope(context['_deliveryScope'])
                if delivery_id and listener_key and not transport.get('completed'):
                    try: sap_adapter.acknowledge_idoc(listener_key, delivery_id, False)
                    except Exception: LOG.exception('SAP rollback failed')
                _RETRYING.add(task.id)
                LOG.exception('%s listener failed; retrying in %s seconds', event.name, receive_delay)
                await asyncio.sleep(receive_delay)
                receive_delay = min(30.0, receive_delay * 2)
            finally:
                _release_intake(task.id, admitted, None)
                if context['_deliveryScope']:
                    await RUNTIME.release_delivery_scope(context['_deliveryScope'])

    try:
        await _run_starter_jobs(worker(index) for index in range(workers))
    finally:
        if native_sap:
            try: sap_adapter.stop_listener(sap_cfg)
            except Exception: LOG.exception('SAP listener shutdown failed')


async def _serve_http(project, listeners, environment: str) -> None:
    from .engine.http_server import serve
    resources = {item.id: item for item in project.resources}; properties = _properties(project, environment)
    context = {'properties': properties, 'input': {}, 'last': {}, 'vars': {}, 'context': {}}
    routes=[]
    port = (os.environ.get('MINA_HTTP_PORT') or '').strip()
    if port and not (port.isascii() and port.isdigit() and 1 <= int(port[:6]) <= 65535):
        raise ValueError(f'MINA_HTTP_PORT must be a port number between 1 and 65535, not {port}')
    for task,event in listeners:
        config=RUNTIME.resolve(event.config,context)
        resource=resources.get(str(config.get('resourceId') or ''))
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
            result = await _job(RUNTIME.run(task, payload, resources, properties, event.id, project, execution_capture=capture))
        except BaseException as error:
            OPS.release(task.id, None if isinstance(error, asyncio.CancelledError) else False)
            raise
        _record(result)
        if result.status != 'completed':
            OPS.capture_failure(task, event, payload, result, 'entry')
        OPS.release(task.id, result.status == 'completed')
        if result.status != 'completed':
            if capture and 'httpStatus' in capture:
                from .engine.http_transport import http_status_fault
                raise http_status_fault(capture['httpStatus'], {})
            raise RuntimeError('HTTP integration failed')
        return result.output
    await serve(routes,handle,_HTTP_READY)


def _starter_event(task):
    events = effective_event_activities(task.activities, task.transitions)
    event = events[0] if events and events[0].type != 'start' else None
    if event is None and task.id in EVENT_IDS:
        event = next(item for item in task.activities if item.id == EVENT_IDS[task.id])
    return event


async def run_application(environment_name: str | None = None) -> None:
    global _STARTED, _HTTP_READY
    project = prepare(environment_name)
    environment_name = project.active_environment
    _warn_missing_secrets(environment_name)
    OPS.watch(project)
    enabled = os.environ.get('MINA_ENABLED_STARTERS')
    enabled_ids = _enabled_starters(enabled, project) if enabled else None
    starters = [task for task in project.tasks if task.kind == 'starter' and (enabled_ids is None or task.id in enabled_ids)]
    if not starters:
        if not os.environ.get('MINA_DEPLOYMENT_ID'):
            raise ValueError('No Starter Tasks are enabled')
        LOG.info('All Starter Tasks are stopped; Python application remains idle')
        _STARTED = True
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
    _HTTP_READY = asyncio.Event() if http_listeners else None
    if http_listeners: jobs.append(_serve_http(project, http_listeners, environment_name))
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
    if getattr(args, 'input_file', None) is None:
        try:
            return json.loads(args.input)
        except ValueError as error:
            raise ValueError(f'--input is not valid JSON: {error}') from None
    try:
        with open(args.input_file, encoding='utf-8-sig') as stream:
            return json.load(stream)
    except OSError as error:
        raise ValueError(f'Cannot read --input-file {args.input_file}: {error.strerror or error}') from None
    except ValueError as error:
        raise ValueError(f'--input-file {args.input_file} is not valid JSON: {error}') from None


_HELP_EPILOG = '''\
Without --task, --qualify-task, --check, --list-tasks or --replay-file the application runs
its Starter Tasks (listeners, timers and one-shot tasks) until they finish or
a stop signal (Ctrl+C, Ctrl+Break, SIGTERM) arrives. Jobs in flight get
MINA_SHUTDOWN_GRACE_SECONDS to finish; a second signal cancels them at once.

Environment variables:
  MINA_ENVIRONMENT              packaged environment profile (default: --environment)
  MINA_PROP_<key>               override property <key>, for example MINA_PROP_api.port=9090
  MINA_SECRET_VALUES            JSON object of property and connection secret values
  MINA_SECRET_FILE              UTF-8 JSON file with the same object (MINA_SECRET_VALUES wins)
  MINA_HTTP_HOST, MINA_HTTP_PORT
                                bind address and port of every HTTP listener
  MINA_ENABLED_STARTERS         JSON list of Starter Task IDs to run (default: all)
  MINA_SHUTDOWN_GRACE_SECONDS   time jobs in flight get to finish on stop (default 30)
  MINA_LOG_LEVEL                DEBUG, INFO (default), WARNING, ERROR; DEBUG adds tracebacks
  MINA_LOG_FORMAT               text (default) or json: one JSON object per line
  MINA_LOG_FILE                 also write the log to this file, rotated by size
  MINA_LOG_MAX_BYTES            size at which MINA_LOG_FILE rotates (default 10485760)
  MINA_LOG_BACKUP_COUNT         rotated files kept (default 5)
  MINA_LOG_MAX_FILES            files kept in all, the active one included (1-100);
                                overrides MINA_LOG_BACKUP_COUNT; a busy file
                                (open in a viewer) delays rotation, never logging
  MINA_LOG_CONSOLE              0 writes the log to MINA_LOG_FILE only, not also to
                                the console (default 1)
  MINA_HEALTH_PORT              answer GET /live and /ready on this port (default: off)
  MINA_HEALTH_HOST              address of the health port (default 127.0.0.1;
                                use 0.0.0.0 for container probes)
  MINA_DATA_DIR                local state (message receipts, watermarks; default ~/.mina)

Exit codes:
  0  completed, or stopped by a signal
  1  a task failed, or at least one line of --batch-file failed
  2  configuration error: unknown environment or task, invalid property
     override, unreadable input, listener settings; --check found a problem
  3  --qualify-task thresholds were not met
  4  --replay-file job failed
  130 interrupted while running --task, --qualify-task or --replay-file
'''


class _JsonLogFormatter(logging.Formatter):
    """One JSON object per line. Activity and job records are already JSON
    objects: they are written as they are, with the logger name added."""

    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        entry = None
        if message.startswith('{'):
            try:
                entry = json.loads(message)
            except ValueError:
                entry = None
        if not isinstance(entry, dict):
            entry = {'time': self.formatTime(record), 'level': record.levelname, 'message': message}
        entry.setdefault('logger', record.name)
        if record.exc_info:
            entry['stackTrace'] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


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
            super().__init__(path, maxBytes=max_bytes, backupCount=files - 1, encoding='utf-8')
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
            handlers.append(_log_files_handler(target, max_bytes, files) if files else
                            RotatingFileHandler(target, maxBytes=max_bytes, backupCount=backups, encoding='utf-8'))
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
    for problem in problems:
        LOG.warning(problem)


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
    parser = argparse.ArgumentParser(description='Run an exported Python integration application',
                                     epilog=_HELP_EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--environment', default=os.environ.get('MINA_ENVIRONMENT', DEFAULT_ENVIRONMENT),
                        help=f'Packaged environment profile: {", ".join(PACKAGED_ENVIRONMENTS)} (default %(default)s)')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--task', help='Run an individual task')
    action.add_argument('--qualify-task', help='Exercise a task repeatedly using its configured connections')
    parser.add_argument('--raw-output', action='store_true', help='Return the original value of a task, including arrays and scalars')
    parser.add_argument('--iterations', type=int, default=100)
    parser.add_argument('--concurrency', type=int, default=1)
    parser.add_argument('--duration-seconds', type=float, default=0)
    parser.add_argument('--max-error-rate', type=float, default=0)
    parser.add_argument('--max-p95-ms', type=float, default=0)
    parser.add_argument('--max-memory-growth-mb', type=float, default=0)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument('--input', default='{}', help='Task input as JSON (default {})')
    inputs.add_argument('--input-file', help='Read task input from a UTF-8 JSON file instead of a command-line argument')
    inputs.add_argument('--batch-file', help='Run --task once per line of a JSON Lines file, --concurrency lines at a time')
    parser.add_argument('--output-file', help='Write --batch-file results here as JSON Lines instead of to the console')
    action.add_argument('--list-tasks', action='store_true', help='List the tasks of this application as JSON')
    action.add_argument('--check', action='store_true', help='Validate target runtime dependencies without starting the application')
    action.add_argument('--replay-file', help='Run one job described by a MINA failed-job JSON file (Data Plane replay and run-now)')
    args = parser.parse_args()
    if args.input_file is not None and not (args.task or args.qualify_task):
        parser.error('--input-file requires --task or --qualify-task')
    if args.batch_file is not None and not args.task:
        parser.error('--batch-file requires --task')
    if args.output_file is not None and args.batch_file is None:
        parser.error('--output-file requires --batch-file')
    # Logs and results are UTF-8 whatever the OS locale: on Windows the ANSI code
    # page cannot encode every logged value, and Data Plane agents read UTF-8.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='backslashreplace')
        except (AttributeError, ValueError, OSError):
            pass
    _configure_logging()
    code = 0
    try:
        if args.check:
            from .diagnostics import check_runtime
            report = check_runtime(args.environment)
            print(json.dumps(report, indent=2))
            return 0 if report['ready'] else 2
        if args.list_tasks:
            from .batch_file import task_list
            print(json.dumps(task_list(prepare(args.environment), _starter_event), indent=2))
            return 0
        if args.qualify_task:
            report = asyncio.run(_qualify_task(args))
            print(json.dumps(report, indent=2, default=str))
            return 0 if report['passed'] else 3
        if args.replay_file:
            report = asyncio.run(_replay_job(args.replay_file, args.environment))
            print(dumps_exact(report, default=str))
            return 0 if report['status'] == 'completed' else 4
        if args.batch_file is not None:
            return 1 if asyncio.run(_run_cli_batch(args))['failed'] else 0
        if args.task:
            print(dumps_exact(asyncio.run(_run_cli_task(args.task, _task_input(args), args.environment, args.raw_output)), default=str))
        else:
            from .runtime_heartbeat import with_runtime_heartbeat
            from .health_port import with_health_port
            asyncio.run(_until_stopped(with_health_port(with_runtime_heartbeat(run_application(args.environment)), _health)))
    except KeyboardInterrupt:
        # Ctrl+C ends a running application cleanly; it interrupts a single job.
        code = 130 if (args.task or args.qualify_task or args.replay_file) else 0
    except Exception as error:
        code = _report_failure(error)
    finally:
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
