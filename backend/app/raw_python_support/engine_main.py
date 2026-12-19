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
from .engine.sap import sap_adapter
from .diagnostics import deployment_overrides, typed_override
from .project import DEFAULT_ENVIRONMENT, EVENT_IDS, PACKAGED_ENVIRONMENTS, build_project


LOG = logging.getLogger('mina.python')
TIMING_LOG = LOG.getChild('timing')
TIMING_LOG.setLevel(logging.INFO)
RUNTIME = WorkflowRuntime()
_MISSING = object()


def _secrets() -> dict[str, Any]:
    return deployment_overrides(os.environ.get('MINA_SECRET_FILE'), os.environ.get('MINA_SECRET_VALUES'))


def _resource_overrides(value, path, overrides):
    # Follow the same field and list-index paths as the package manifest.
    # Walk the packaged shape so unknown keys cannot create arbitrary fields.
    if path in overrides:
        return overrides[path]
    if path in os.environ:
        return os.environ[path]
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
    for prop in project.properties[environment]:
        if prop.key in secrets or prop.key in os.environ:
            value = secrets.get(prop.key, os.environ.get(prop.key))
            try:
                prop.value = typed_override(prop.data_type, value)
            except (TypeError, ValueError, RecursionError):
                raise ValueError(f'Invalid {prop.data_type} override for property {prop.key}') from None
    for resource in project.resources:
        for field, value in resource.config.items():
            key = f'resources.{resource.id}.config.{field}'
            resource.config[field] = _resource_overrides(value, key, secrets)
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
            'transport': {}, '_deliveryScope': set()}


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
        while True:
            context = _listener_context(project, task, resources, properties, environment)
            delivery_id = listener_key = None
            transport: dict[str, Any] = {}
            try:
                if sap:
                    async with receive_lock:
                        output = await RUNTIME.execute_with_policy(event, context)
                else:
                    output = await RUNTIME.execute_with_policy(event, context)
                if event.type == 'file':
                    from .engine.file_operations import file_poll_events
                    output, seen_files = file_poll_events(output, cfg, seen_files)
                if not _event_available(output):
                    await asyncio.sleep(max(.1, float(cfg.get('pollInterval') or 1)) if event.type in ('file', 'basic') else .1)
                    continue
                if native_sap and isinstance(output, dict):
                    delivery_id = output.pop('_sapDeliveryId', None)
                    listener_key = output.pop('_sapListenerKey', None)
                    transport = {'deliveryId': delivery_id, 'listenerKey': listener_key,
                                 'functionName': output.get('functionName'), 'operation': event.config.get('operation'),
                                 'invocationProtocol': output.get('invocationProtocol')}
                try:
                    result = await RUNTIME.run(task, output, resources, properties, event.id, project,
                                               event_output=output, transport=transport,
                                               delivery_scope=context['_deliveryScope'])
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
        capture = {} if os.environ.get('MINA_FORWARD_HTTP_STATUS') == '1' else None
        result = await RUNTIME.run(task, payload, resources, properties, event.id, project, execution_capture=capture)
        _record(result)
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
            jobs.append(run_task(task.id, {}, environment_name))
        elif event.type in ('http_listener', 'rest', 'soap'):
            http_listeners.append((task, event))
        else:
            jobs.append(_receive_forever(project, task, event, environment_name))
    if http_listeners: jobs.append(_serve_http(project, http_listeners, environment_name))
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
        if args.task:
            print(json.dumps(asyncio.run(_run_cli_task(args.task, _task_input(args), args.environment, args.raw_output)), default=str))
        else:
            from .runtime_heartbeat import with_runtime_heartbeat
            asyncio.run(with_runtime_heartbeat(run_application(args.environment)))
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
