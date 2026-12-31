"""Standalone MINA deployment worker.

This entry point is intentionally separate from ``run_sidecar.py``.  The
sidecar serves Studio's HTTP API; this worker executes one packaged
application under Control Plane lifecycle management.
"""
from __future__ import annotations

import argparse
import asyncio
import contextvars
import hashlib
import importlib.util
import json
import os
import signal
import sys
from threading import Lock
from pathlib import Path
from app.library_overrides import activate, diagnostic
from app.runtime_heartbeat import mark_ready, with_runtime_heartbeat
activate()
if __name__ == '__main__' and sys.argv[1:] == ['--mina-library-info']:
    diagnostic()
    raise SystemExit(0)


def load_project(application: Path):
    from app.models import Project

    python_descriptor = application / "python" / "project.py"
    if python_descriptor.is_file():
        # Python archives are a deliberate executable artifact type. The
        # Control Plane authorizes their upload through application-manager
        # RBAC before this worker imports the generated source package.
        try:
            package_name = f'_mina_generated_{hashlib.sha256(str(application).encode()).hexdigest()[:16]}'
            spec = importlib.util.spec_from_file_location(package_name, python_descriptor, submodule_search_locations=[str(python_descriptor.parent)])
            if not spec or not spec.loader: raise ValueError('Python application module could not be loaded')
            module = importlib.util.module_from_spec(spec)
            sys.modules[package_name] = module
            spec.loader.exec_module(module)
            builder = getattr(module, 'build_project', None)
            project = builder() if callable(builder) else None
        except (OSError, SyntaxError, ValueError, TypeError, ImportError) as exc:
            raise ValueError(f"Invalid generated Python application descriptor: {exc}") from exc
        if not isinstance(project, Project):
            raise ValueError("Generated Python application descriptor must define build_project() returning Project")
        return project
    project_file = application / "project.json"
    if not project_file.is_file():
        raise FileNotFoundError(f"Packaged application descriptor not found: {project_file}")
    project = Project.model_validate(json.loads(project_file.read_text(encoding="utf-8")))
    return project


PROPERTY_ENV_PREFIX = 'MINA_PROP_'
LEGACY_ENV_OVERRIDES = 'MINA_ENV_PROPERTY_OVERRIDES'


def environment_overrides(environ=None) -> dict:
    """Deployment values supplied as process environment variables.

    Shared with Engine Python archives; see
    ``app.raw_python_support.deployment_values.environment_overrides``.
    ``MINA_PROP_<key>`` always wins; reserved OS variables (PATH, HOME,
    USERNAME, HOSTNAME ...) never replace a same-named property.
    """
    from app.raw_python_support.deployment_values import environment_overrides as shared
    return shared(environ)


def apply_deployment_values(project, environment: str) -> None:
    """Overlay packaged properties and config fields with deployment values.

    Precedence: MINA_SECRET_VALUES, then MINA_SECRET_FILE, then MINA_PROP_*
    environment variables, then the packaged value.
    """
    from app.raw_python_support.deployment_values import deployment_overrides, typed_override
    environment_values = environment_overrides()
    overrides = {**environment_values,
                 **deployment_overrides(os.environ.get('MINA_SECRET_FILE'), os.environ.get('MINA_SECRET_VALUES'))}
    # Windows upper-cases environment names; match those names case-insensitively.
    folded = {name.casefold(): value for name, value in environment_values.items()} if os.name == 'nt' else {}
    missing = object()

    def lookup(key):
        if key in overrides:
            return overrides[key]
        return folded.get(key.casefold(), missing)

    for prop in project.properties[environment]:
        value = lookup(prop.key)
        if value is not missing:
            try:
                prop.value = typed_override(prop.data_type, value)
            except (TypeError, ValueError, RecursionError):
                raise ValueError(f'Invalid {prop.data_type} override for property {prop.key}') from None

    def apply_config(value, paths):
        for path in paths:
            override = lookup(path)
            if override is not missing:
                return override
        if isinstance(value, dict):
            return {key: apply_config(child, [f'{path}.{key}' for path in paths]) for key, child in value.items()}
        if isinstance(value, list):
            return [apply_config(child, [f'{path}[{index}]' for path in paths]) for index, child in enumerate(value)]
        return value

    for index, resource in enumerate(project.resources):
        resource.config = apply_config(resource.config, [f'resources.{resource.id}.config', f'resources[{index}].config'])
    for index, task in enumerate(project.tasks):
        for category in ('activities', 'groups'):
            for offset, member in enumerate(getattr(task, category)):
                member.config = apply_config(member.config, [f'tasks[{index}].{category}[{offset}].config'])


async def run_deployment(application: Path, environment: str) -> None:
    from app.main import (
        _continuous_event_loop,
        _continuous_sap_event_loop,
        _environment_values,
        _event_subscription,
        append_project_logs as persist_logs,
        effective_event_activities,
        runtime,
    )
    import app.main as runtime_api
    from app.http_server import serve

    project = load_project(application)
    manifest_file = application.parent / 'manifest.json'
    if manifest_file.is_file():
        manifest = json.loads(manifest_file.read_text(encoding='utf-8'))
        packaged = manifest.get('environments') or ([manifest['environment']] if manifest.get('environment') else [])
        if packaged and environment not in packaged:
            raise ValueError(f"Environment {environment!r} is not present in the packaged application")
    profile_file = application.parent / "environments" / f"{environment}.json"
    if profile_file.is_file():
        try:
            profile_values = json.loads(profile_file.read_text(encoding="utf-8"))
            from app.models import EnvironmentProperty
            if not isinstance(profile_values, list): raise ValueError("profile must be an array")
            project.properties[environment] = [EnvironmentProperty.model_validate(value) for value in profile_values]
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid deployment environment profile {profile_file}: {exc}") from exc
    if environment not in project.properties:
        raise ValueError(f"Environment {environment!r} is not present in the packaged application")
    project.active_environment = environment

    apply_deployment_values(project, environment)

    # The Control Plane redirects stdout/stderr to the per-instance log. Also
    # persist structured records using the same bounded logger as Studio and
    # mirror them to stdout so deployment logs work for packaged workers.
    stdout_lock = Lock()

    def record_logs(project_id, project_name, entries, configured_directory=""):
        persist_logs(project_id, project_name, entries, configured_directory)
        if entries:
            lines = '\n'.join(json.dumps({"projectId": project_id, "project": project_name, **entry}, ensure_ascii=False, default=str) for entry in entries)
            with stdout_lock:
                print(lines, flush=True)

    runtime_api.append_project_logs = record_logs
    track_runtime_jobs(runtime)
    resources = {resource.id: resource for resource in project.resources}
    starters = tasks = [task for task in project.tasks if task.kind == "starter"]
    from app.live_starters import LiveStarters
    global _LIVE
    _LIVE = LiveStarters.from_environment(_grace_seconds)
    enabled = os.environ.get("MINA_ENABLED_STARTERS", "").strip()
    if enabled:
        try:
            enabled_ids = set(json.loads(enabled))
            tasks = [task for task in tasks if task.id in enabled_ids]
        except (TypeError, ValueError, json.JSONDecodeError):
            print(json.dumps(_worker_record("WARNING", "configuration", "Ignoring invalid MINA_ENABLED_STARTERS")), flush=True)
    if _LIVE is not None and starters:
        initially_enabled = _LIVE.initial({task.id for task in tasks})
        tasks = starters  # the stopped ones too: they can be started while the application runs
    if not tasks:
        if not (enabled and os.environ.get("MINA_DEPLOYMENT_ID") and any(task.kind == "starter" for task in project.tasks)):
            raise ValueError("The packaged application has no enabled Starter Tasks")
        # Every Starter Task was stopped in the Control Plane: stay up, as Engine Python does.
        print(json.dumps(_worker_record("INFO", "lifecycle", "All Starter Tasks are stopped; the application remains idle")), flush=True)
        mark_ready()
        await asyncio.Event().wait()

    startup = {"time": runtime_api.log_timestamp(), "level": "INFO", "kind": "lifecycle", "message": f"Deployment worker started: {project.name}", "environment": environment}
    record_logs(project.id, project.name, [startup], str(_environment_values(project, environment).get("runtime.logDirectory") or ""))

    async def run_one(task, event):
        if event is not None:
            subscription = _event_subscription(project, task, event, environment)
            print(json.dumps({"projectId": project.id, "project": project.name, "level": "INFO", "kind": "endpoint", "message": f"{event.name} listener ready", "subscription": subscription}, ensure_ascii=False, default=str), flush=True)
            if event.type == "sap":
                await _continuous_sap_event_loop(project, task, event, environment)
            else:
                await _continuous_event_loop(project, task, event, environment)
            return
        result = await runtime.run(task, {}, resources, _environment_values(project, environment), project=project, environment=environment)
        record_logs(project.id, project.name, result.logs, str(_environment_values(project, environment).get("runtime.logDirectory") or ""))
        if result.status != "completed":
            raise RuntimeError(f"Starter Task {task.name} finished with status {result.status}")

    startup_failures = []

    async def run_starter(task, event):
        """A failed one-time Starter Task does not stop the listeners and jobs beside it."""
        try:
            await run_one(task, event)
        except Exception as error:
            if event is not None:
                raise
            startup_failures.append(error)
            print(json.dumps(_worker_record("ERROR", "lifecycle", f"{error}; the other Starter Tasks are not affected"),
                             ensure_ascii=False), flush=True)

    async def finished():
        if startup_failures:
            raise startup_failures[0]

    properties = _environment_values(project, environment)
    context = {'input': {}, 'last': {}, 'vars': {}, 'properties': properties}
    routes = []
    other_tasks = []
    http_host = os.environ.get('MINA_HTTP_HOST')
    http_port = os.environ.get('MINA_HTTP_PORT')
    for task in tasks:
        events = effective_event_activities(task.activities, task.transitions)
        event = events[0] if events and events[0].type != 'start' else None
        if event and event.type in ('http_listener', 'rest', 'soap'):
            config = runtime.resolve(event.config, context)
            resource = resources.get(str(config.get('resourceId') or ''))
            connection = runtime.resolve(resource.config, context) if resource else {}
            if http_host:
                config['host'] = http_host
            if http_port:
                config['port'] = int(http_port)
            routes.append(((task, event), connection, config))
        else:
            other_tasks.append((task, event))

    handle_http = http_handler(runtime, project, environment, resources, properties, runtime_api._write_runtime_logs)

    if _LIVE is not None:
        import app.http_server as http
        await _LIVE.run({task.id: task.name for task in tasks}, initially_enabled,
                        {task.id: lambda task=task, event=event: run_starter(task, event) for task, event in other_tasks},
                        {route[0][0].id: route for route in routes}, handle_http, http, mark_ready,
                        lambda level, message: _lifecycle(message, level), finished=finished)
        return

    async with asyncio.TaskGroup() as jobs:
        for task, event in other_tasks:
            jobs.create_task(run_starter(task, event))
        if routes:
            listening = asyncio.Event()
            jobs.create_task(serve(routes, handle_http, listening))
            await listening.wait()  # a listener that cannot open ends the group instead
        mark_ready()
    if startup_failures:
        raise startup_failures[0]
    # A one-shot application remains managed until Control Plane stops it.
    await asyncio.Event().wait()


# Graceful shutdown, matching the exported engine (raw_python_support/engine_main.py).
# SIGTERM, SIGINT and SIGBREAK (Windows Ctrl+Break) stop intake; jobs already
# running finish within MINA_SHUTDOWN_GRACE_SECONDS (default 30) before anything
# is cancelled. HTTP requests arriving while stopping get 503 + Retry-After, and
# a message received while stopping is released (redelivered) instead of run.
_STOP: asyncio.Event | None = None
_LIVE = None  # app.live_starters.LiveStarters when the Control Plane starts and stops Starter Tasks in this process
_IN_FLIGHT: set = set()
_IN_JOB: contextvars.ContextVar[bool] = contextvars.ContextVar('mina_worker_in_job', default=False)
_RESPONSE_FLUSH_SECONDS = 0.5


def _stopping() -> bool:
    """The application stops, or the Starter Task of the current coroutine does."""
    return _STOP is not None and _STOP.is_set() or _LIVE is not None and _LIVE.stopping()


def _grace_seconds() -> float:
    try:
        return max(0.0, float(os.environ.get('MINA_SHUTDOWN_GRACE_SECONDS') or 30))
    except ValueError:
        return 30.0


def _worker_record(level: str, kind: str, message: str, **extra) -> dict:
    """A worker log record with a time zone-aware timestamp and the deployment
    and worker identity, so lifecycle and fatal records can be correlated."""
    from datetime import datetime, timezone
    record = {'time': datetime.now(timezone.utc).astimezone().isoformat(), 'level': level, 'kind': kind, 'message': message}
    for key, variable in (('deploymentId', 'MINA_DEPLOYMENT_ID'), ('instanceId', 'MINA_INSTANCE_ID')):
        if os.environ.get(variable):
            record[key] = os.environ[variable]
    record.update(extra)
    return record


def _lifecycle(message: str, level: str = 'INFO') -> None:
    print(json.dumps(_worker_record(level, 'lifecycle', message), ensure_ascii=False), flush=True)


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


def track_runtime_jobs(runtime) -> None:
    """Make every top-level ``runtime.run`` an in-flight job the shutdown drains.

    The Studio listener loops in ``app.main`` call ``runtime.run`` directly, so
    the job boundary is drawn here. Nested runs (Call Task) execute inside the
    job's context and pass straight through.
    """
    original = runtime.run
    if getattr(original, '_mina_tracked', False):
        return

    async def run(*args, **kwargs):
        if _IN_JOB.get():
            return await original(*args, **kwargs)
        if _stopping():
            # Intake is stopped: listener loops release the received message.
            raise asyncio.CancelledError()
        return await _as_job(original, *args, **kwargs)

    run._mina_tracked = True
    runtime.run = run


async def _as_job(function, *args, **kwargs):
    async def job():
        _IN_JOB.set(True)  # only this job's task context (and its children)
        return await function(*args, **kwargs)
    return await _job(job())


def http_handler(runtime, project, environment, resources, properties, write_logs):
    async def respond(task, event, payload):
        result = await runtime.run(task, payload, resources, properties, event.id, project, environment=environment)
        await write_logs(project, environment, result.logs)
        if result.status != 'completed':
            raise RuntimeError('HTTP integration failed')
        return result.output

    async def handle_http(metadata, payload):
        task, event = metadata
        if _stopping():
            from app.http_transport import HTTPFault
            error = HTTPFault('Service is shutting down', 'HTTP_CAPACITY', 503)
            error.headers = {'Retry-After': '5', 'Connection': 'close'}
            raise error
        # The whole request (job and its log write) is one in-flight job, so a
        # shutdown waits until the response is ready to be sent.
        return await _as_job(respond, task, event, payload)
    return handle_http


async def run_until_stopped(application: Path, environment: str) -> None:
    global _STOP
    loop = asyncio.get_running_loop()
    _STOP = stop = asyncio.Event()

    def request_stop():
        if stop.is_set():  # a second signal does not wait for the grace period
            _lifecycle(f'Second stop signal: cancelling {len(_IN_FLIGHT)} in-flight job(s)', 'WARNING')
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
    main = asyncio.ensure_future(run_deployment(application, environment))
    stopped = asyncio.ensure_future(stop.wait())
    try:
        await asyncio.wait({main, stopped}, return_when=asyncio.FIRST_COMPLETED)
        if main.done():
            return main.result()
        grace = _grace_seconds()
        _lifecycle(f'Shutdown requested: intake stopped; waiting up to {grace:g}s for {len(_IN_FLIGHT)} in-flight job(s)')
        if _IN_FLIGHT:
            _done, pending = await asyncio.wait(set(_IN_FLIGHT), timeout=grace)
            for job in pending:
                job.cancel()
            if pending:
                _lifecycle(f'Cancelled {len(pending)} job(s) still running after the {grace:g}s shutdown grace period', 'WARNING')
                await asyncio.gather(*pending, return_exceptions=True)
            # Let HTTP listeners write the responses of the drained jobs
            # before the server is cancelled.
            await asyncio.sleep(_RESPONSE_FLUSH_SECONDS)
        main.cancel()
        await asyncio.gather(main, return_exceptions=True)
        _lifecycle('Shutdown complete')
        return None
    finally:
        stopped.cancel()
        if not main.done():
            main.cancel()
            await asyncio.gather(main, return_exceptions=True)
        await release_runtime_resources()
        for undo in restore:
            try: undo()
            except Exception: pass
        _STOP = None


async def release_runtime_resources() -> None:
    """Release what the Studio runtime holds once the worker stops.

    The worker reuses Studio's runtime (app.main), whose cleanup is a FastAPI
    shutdown handler that never runs here: buffered Kafka records were not
    flushed, Pub/Sub publishers and HTTP client pools were not closed, and SAP
    JCo JVM pools and persistent JMS senders outlived the job loop."""
    runtime_api = sys.modules.get('app.main')
    if runtime_api is None:
        return  # the application never loaded (configuration error)
    try:
        await runtime_api.shutdown_native_connectors()
    except Exception as error:  # the worker is exiting; report and carry on
        _lifecycle(f'Runtime resources could not be released: {type(error).__name__}: {error}', 'WARNING')


def utf8_output() -> None:
    """Write the worker log as UTF-8 whatever the OS locale.

    The Control Plane and the agents redirect stdout/stderr into the instance
    log and read it as UTF-8. On Windows the pipe/file encoding is the ANSI code
    page, so a record holding text outside it (for example 東京 in a payload or
    a message) raised UnicodeEncodeError from print, and other non-ASCII text
    was written in the code page instead of UTF-8."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError, OSError):
            pass


def main() -> int:
    utf8_output()
    parser = argparse.ArgumentParser(description="Run a packaged MINA application")
    parser.add_argument("--application", required=True, help="Path to the packaged application directory")
    parser.add_argument("--environment", "--env", dest="environment", default=None)
    # Accept the environment as a positional fallback as well. This keeps
    # deployments compatible with Windows command-line wrappers that can
    # separate a quoted option value while CreateProcess parses the command.
    parser.add_argument("environment_positional", nargs="?")
    args = parser.parse_args()
    environment = args.environment or args.environment_positional or os.environ.get("MINA_ENVIRONMENT", "local")
    try:
        asyncio.run(with_runtime_heartbeat(run_until_stopped(Path(args.application).resolve(), environment)))
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        import traceback
        # The worker is exiting: keep the cause and the stack, not only the text.
        print(json.dumps(_worker_record("ERROR", "runtime", str(exc) or exc.__class__.__name__,
                                        errorType=exc.__class__.__name__, stackTrace=traceback.format_exc()),
                         ensure_ascii=False, default=str), file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ['--mina-xslt-worker']:
        from app.mapper_xml import xslt_worker
        raise SystemExit(xslt_worker())
    raise SystemExit(main())
