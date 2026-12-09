"""Standalone MINA deployment worker.

This entry point is intentionally separate from ``run_sidecar.py``.  The
sidecar serves Studio's HTTP API; this worker executes one packaged
application under Control Plane lifecycle management.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.util
import json
import os
import signal
import sys
from threading import Lock
from pathlib import Path
from app.library_overrides import activate, diagnostic
from app.runtime_heartbeat import with_runtime_heartbeat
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


def apply_deployment_values(project, environment: str) -> None:
    """Overlay packaged properties and config fields with deployment values."""
    overrides = dict(os.environ)
    for variable in ('MINA_SECRET_FILE', 'MINA_SECRET_VALUES'):
        source = os.environ.get(variable)
        if not source:
            continue
        try:
            values = json.loads(Path(source).read_text(encoding='utf-8') if variable == 'MINA_SECRET_FILE' else source)
        except (OSError, ValueError):
            raise ValueError(f'{variable} must provide a readable JSON object') from None
        if not isinstance(values, dict):
            raise ValueError(f'{variable} must provide a readable JSON object')
        overrides.update(values)
    for prop in project.properties[environment]:
        if prop.key in overrides:
            prop.value = overrides[prop.key]

    def apply_config(value, paths):
        for path in paths:
            if path in overrides:
                return overrides[path]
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
    resources = {resource.id: resource for resource in project.resources}
    tasks = [task for task in project.tasks if task.kind == "starter"]
    enabled = os.environ.get("MINA_ENABLED_STARTERS", "").strip()
    if enabled:
        try:
            enabled_ids = set(json.loads(enabled))
            tasks = [task for task in tasks if task.id in enabled_ids]
        except (TypeError, ValueError, json.JSONDecodeError):
            print(json.dumps({"level": "WARNING", "kind": "configuration", "message": "Ignoring invalid MINA_ENABLED_STARTERS"}), flush=True)
    if not tasks:
        raise ValueError("The packaged application has no enabled Starter Tasks")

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

    async def handle_http(metadata, payload):
        task, event = metadata
        result = await runtime.run(task, payload, resources, properties, event.id, project, environment=environment)
        await runtime_api._write_runtime_logs(project, environment, result.logs)
        if result.status != 'completed':
            raise RuntimeError('HTTP integration failed')
        return result.output

    async with asyncio.TaskGroup() as jobs:
        for task, event in other_tasks:
            jobs.create_task(run_one(task, event))
        if routes:
            jobs.create_task(serve(routes, handle_http))
    # A one-shot application remains managed until Control Plane stops it.
    await asyncio.Event().wait()


async def run_until_stopped(application: Path, environment: str) -> None:
    if os.name == 'nt':
        await run_deployment(application, environment)
        return
    loop = asyncio.get_running_loop()
    worker = asyncio.current_task()
    loop.add_signal_handler(signal.SIGTERM, worker.cancel)
    try:
        await run_deployment(application, environment)
    except asyncio.CancelledError:
        pass
    finally:
        loop.remove_signal_handler(signal.SIGTERM)


def main() -> int:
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
        print(json.dumps({"level": "ERROR", "kind": "runtime", "message": str(exc)}, ensure_ascii=False), file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ['--mina-xslt-worker']:
        from app.mapper_xml import xslt_worker
        raise SystemExit(xslt_worker())
    raise SystemExit(main())
