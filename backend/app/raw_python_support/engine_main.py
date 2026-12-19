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


def _record(result) -> None:
    managed = bool(os.environ.get('MINA_DEPLOYMENT_ID'))
    for entry in result.logs:
        timed = managed and entry.get('kind') in ('activity', 'event') and entry.get('durationMs') is not None
        logger = TIMING_LOG if timed else LOG
        logger.log(getattr(logging, str(entry.get('level', 'INFO')).upper(), logging.INFO),
                   json.dumps(entry, ensure_ascii=False, default=str))


async def run_task(task_id: str, payload: Any = _MISSING, environment_name: str | None = None, *, raw_output: bool = False) -> Any:
    """Callable directly from a notebook or other Python host."""
    return await _run_prepared(prepare(environment_name), task_id, {} if payload is _MISSING else payload, raw_output)


async def _run_prepared(project, task_id, payload, raw_output=False):
    environment_name = project.active_environment
    task = next((item for item in project.tasks if item.id == task_id), None)
    if task is None: raise ValueError(f'Unknown task: {task_id}')
    capture = {} if raw_output else None
    result = await RUNTIME.run(task, payload, {item.id: item for item in project.resources},
                               _properties(project, environment_name), project=project, branch_output=capture)
    _record(result)
    if result.status != 'completed':
        fault = next((entry for entry in reversed(result.logs)
                      if entry.get('level') == 'ERROR' and entry.get('kind') != 'lifecycle'
                      and entry.get('message')), None)
        raise RuntimeError(f'Task {task.name} failed: {fault["message"] if fault else "unknown error"}')
    return capture['last'] if raw_output else result.output


async def _drain_background(*, cancel=False) -> None:
    # Finite command-line runs must allow scheduled background work to finish
    # before asyncio closes their event loop.
    await RUNTIME.drain_background(cancel=cancel)


async def _run_cli_task(task_id, payload, environment, raw_output=False):
    try:
        result = await run_task(task_id, payload, environment, raw_output=raw_output)
    except BaseException:
        await _drain_background(cancel=True)
        raise
    await _drain_background()
    return result


def _release_intake(task_id, admitted, ok):
    if admitted:
        OPS.release(task_id, ok)
    return False


async def _replay_job(path, environment):
    """Run one failed (or manually triggered) job again, started the way its intake started it."""
    with open(path, encoding='utf-8-sig') as stream:
        job = json.load(stream)
    project = prepare(environment)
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
        retry_delay = 1.0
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
                LOG.exception('%s listener failed; retrying in %s seconds', event.name, retry_delay)
                await asyncio.sleep(retry_delay)
                retry_delay = min(30.0, retry_delay * 2)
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
    for task,event in listeners:
        config=RUNTIME.resolve(event.config,context)
        resource=resources.get(str(config.get('resourceId') or ''))
        connection=RUNTIME.resolve(resource.config,context) if resource else {}
        if os.environ.get('MINA_HTTP_HOST'):config['host']=os.environ['MINA_HTTP_HOST']
        if os.environ.get('MINA_HTTP_PORT'):config['port']=int(os.environ['MINA_HTTP_PORT'])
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
    await serve(routes,handle)


async def run_application(environment_name: str | None = None) -> None:
    project = prepare(environment_name)
    environment_name = project.active_environment
    enabled = os.environ.get('MINA_ENABLED_STARTERS')
    enabled_ids = set(json.loads(enabled)) if enabled else None
    starters = [task for task in project.tasks if task.kind == 'starter' and (enabled_ids is None or task.id in enabled_ids)]
    if not starters:
        if not os.environ.get('MINA_DEPLOYMENT_ID'):
            raise ValueError('No Starter Tasks are enabled')
        LOG.info('All Starter Tasks are stopped; Python application remains idle')
        await asyncio.Event().wait()
    jobs = []
    http_listeners = []
    for task in starters:
        events = effective_event_activities(task.activities, task.transitions)
        event = events[0] if events and events[0].type != 'start' else None
        if event is None and task.id in EVENT_IDS:
            event = next(item for item in task.activities if item.id == EVENT_IDS[task.id])
        if event is None:
            jobs.append(_job(run_task(task.id, {}, environment_name)))
        elif event.type in ('http_listener', 'rest', 'soap'):
            http_listeners.append((task, event))
        else:
            jobs.append(_receive_forever(project, task, event, environment_name))
    if http_listeners: jobs.append(_serve_http(project, http_listeners, environment_name))
    status_reporter = asyncio.create_task(OPS.status_loop())  # returns at once unless a Data Plane asked for status
    try:
        await _run_starter_jobs(jobs)
    except BaseException:
        await _drain_background(cancel=True)
        raise
    await _drain_background()
    if os.environ.get('MINA_DEPLOYMENT_ID'):
        await asyncio.Event().wait()


def _task_input(args):
    if getattr(args, 'input_file', None) is None:
        return json.loads(args.input)
    with open(args.input_file, encoding='utf-8-sig') as stream:
        return json.load(stream)


def main() -> int:
    parser = argparse.ArgumentParser(description='Run an exported Python integration application')
    parser.add_argument('--environment', default=os.environ.get('MINA_ENVIRONMENT', DEFAULT_ENVIRONMENT))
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
    inputs.add_argument('--input', default='{}')
    inputs.add_argument('--input-file', help='Read task input from a UTF-8 JSON file instead of a command-line argument')
    action.add_argument('--check', action='store_true', help='Validate target runtime dependencies without starting the application')
    action.add_argument('--replay-file', help='Run one job described by a MINA failed-job JSON file (Data Plane replay and run-now)')
    args = parser.parse_args()
    if args.input_file is not None and not (args.task or args.qualify_task):
        parser.error('--input-file requires --task or --qualify-task')
    logging.basicConfig(level=os.environ.get('MINA_LOG_LEVEL', 'INFO'), format='%(asctime)s %(levelname)s %(message)s')
    try:
        if args.check:
            from .diagnostics import check_runtime
            report = check_runtime(args.environment)
            print(json.dumps(report, indent=2))
            return 0 if report['ready'] else 2
        if args.qualify_task:
            report = asyncio.run(_qualify_task(args))
            print(json.dumps(report, indent=2, default=str))
            return 0 if report['passed'] else 3
        if args.replay_file:
            report = asyncio.run(_replay_job(args.replay_file, args.environment))
            print(dumps_exact(report, default=str))
            return 0 if report['status'] == 'completed' else 4
        if args.task:
            print(dumps_exact(asyncio.run(_run_cli_task(args.task, _task_input(args), args.environment, args.raw_output)), default=str))
        else:
            from .runtime_heartbeat import with_runtime_heartbeat
            asyncio.run(_until_stopped(with_runtime_heartbeat(run_application(args.environment))))
    except KeyboardInterrupt:
        return 0
    except Exception:
        LOG.exception('Python application failed')
        return 1
    finally:
        RUNTIME.close_publishers()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
