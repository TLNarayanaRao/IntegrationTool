import asyncio, hashlib, base64, io, json, os, socket, sys, tarfile, traceback, zipfile
import re
import platform
import logging
import time
import sqlite3
import threading
from contextvars import ContextVar
from functools import wraps
from typing import Annotated, Literal
import httpx
from ipaddress import ip_address
from .faults import MinaFault
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, unquote
from uuid import uuid4
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.encoders import ENCODERS_BY_TYPE, jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse as _StarletteJSONResponse, Response, StreamingResponse
from .json_exact import dumps_exact as _dumps_exact


def _bytes_text(value: bytes) -> str:
    """Bytes in an API answer: text when they are UTF-8, otherwise Base64."""
    try: return value.decode()
    except UnicodeDecodeError:
        import base64
        return base64.b64encode(value).decode('ascii')


# FastAPI only decodes UTF-8, so a database BLOB failed the whole answer.
ENCODERS_BY_TYPE[bytes] = _bytes_text


class JSONResponse(_StarletteJSONResponse):
    """JSONResponse that writes Decimal payload values as exact JSON numbers
    (e.g. an xs:decimal returned by the Studio HTTP receiver) instead of 500."""

    def render(self, content) -> bytes:
        # Half of an emoji has no UTF-8 form; it goes out as the JSON escape it came in as.
        return _dumps_exact(content, ensure_ascii=False, allow_nan=False, indent=None, separators=(',', ':')).encode('utf-8', 'backslashreplace')
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
import zlib
from pydantic import BaseModel, Field, StrictInt, ValidationError
from .models import AIBuildAssetInspection, AIBuildRequest, CONTINUOUS_EVENT_OPERATIONS, DebugAction, DebugInputCasesRequest, DebugRequest, LibraryPin, ProcessDefinition, Project, ProjectFile, RunRequest, SharedResource, SubtaskInputRequest, SubtaskRunRequest, PackagePath, effective_event_activities, find_subtask, mcp_tool_tasks, transport_placeholder_message
from . import integration_libraries as libraries
from . import execution_history
from . import project_locks
from .store import (STORE_LOCK, InvalidIdentifierError, ProjectRevisionConflict, WorkspaceReadError, backup_project, copy_project,
                    delete_project, get_project, list_projects, list_project_summaries, password_cipher, project_dir,
                    project_exists, project_revision, save_project, safe_component)
from .password_properties import PasswordProtectionError
from .project_import import MAX_IMPORT_BYTES, project_payload, read_project_document, validate_member_paths
from .runtime import WorkflowRuntime, application_identity
from .schedule_preview import preview_cron
from .file_operations import file_poll_events, file_poll_finish, file_poll_redeliver
from .flow_intake import event_available as _event_available, timer_repeat
from .retry_policy import ListenerLink
from .http_transport import HTTPFault
from .debugger import DebugManager
from .mapper import active_mapping_rules, execute as execute_mapping, recommend
from .mapper_learning import shared_paths
from .raw_python_support.deployment_values import property_text
from .mapper_binding import generate_binding, reopen_binding
from .script_transform import ScriptTransformError, execute_details as execute_script_transform
from .transform_compat import LEGACY_SCRIPT_KIND
from .sap import idoc_delivery_details, sap_adapter, sap_listener_owner, sap_settings
from .snowflake import snowflake_adapter
from .jdbc import jdbc_adapter
from .amqp import amqp_adapter
from .java_bridge import JavaBridgeError, is_jboss, jboss_config, terminate_execution_processes, test_jms
from .google_pubsub import client_configuration as pubsub_client_configuration, create_client as create_pubsub_client, credential_summary as pubsub_credential_summary
from .ai_rule_fields import RuleFieldError
from .ai_build_service import build_design
from .ai_builder import ProviderResponseError
from .ai_flow_design import FlowDesignRequest, design_existing_flow
from .jira_story import router as jira_story_router
from .project_logging import append_project_logs, close_project_log_handlers, project_log_info, read_project_logs
from .observability import telemetry_status
from .time_utils import log_timestamp
from .studio_diagnostics import STUDIO_EVENTS, diagnostics

app = FastAPI(title='MINA Runtime', version='0.1.0')

@app.exception_handler(RequestValidationError)
async def invalid_request(_request, exc):
    # The rejected body is echoed back; NaN and Infinity in it cannot be written as JSON.
    detail = json.loads(json.dumps(jsonable_encoder(exc.errors()), default=str), parse_constant=str)
    return JSONResponse({'detail': detail}, status_code=422)


def _half_character_text(error: UnicodeEncodeError) -> str:
    """JavaScript can cut an emoji in two; neither half can be stored or sent."""
    # In a project this names the setting, such as config inputMappings message.
    before = ' '.join(re.sub(r'[^\w.-]+', ' ', str(error.object)[max(0, error.start - 40):error.start]).split())
    return ('The text contains half of a character, for example an emoji that was cut in two'
            + (f', near: {before}' if before else '') + '. Delete that character and try again.')


@app.exception_handler(UnicodeEncodeError)
async def half_character_fault(request: Request, error: UnicodeEncodeError):
    return JSONResponse({'detail': _half_character_text(error)}, status_code=400, headers={'Cache-Control': 'no-store'})

@app.exception_handler(HTTPFault)
async def http_configuration_fault(request: Request,error: HTTPFault):
    return JSONResponse({'detail':str(error),'faultType':error.fault_type},status_code=error.status)

@app.exception_handler(WorkspaceReadError)
async def workspace_read_fault(request: Request, error: WorkspaceReadError):
    return JSONResponse({'detail': str(error)}, status_code=409, headers={'Cache-Control': 'no-store'})

@app.exception_handler(InvalidIdentifierError)
async def invalid_identifier_fault(request: Request, error: InvalidIdentifierError):
    # A malformed id in the URL names no saved project. Other invalid ids are input errors.
    project_id = request.path_params.get('project_id')
    try:
        if project_id is not None:
            safe_component(project_id)
    except InvalidIdentifierError:
        return JSONResponse({'detail': 'Project not found'}, status_code=404, headers={'Cache-Control': 'no-store'})
    return JSONResponse({'detail': str(error)}, status_code=400, headers={'Cache-Control': 'no-store'})

@app.exception_handler(RuleFieldError)
async def rule_field_fault(request: Request, error: RuleFieldError):
    """A rule names a field the source schema does not settle: AI Build offers the schema's fields."""
    return JSONResponse({'detail': str(error), 'ruleField': error.detail()}, status_code=422)

@app.exception_handler(ProjectRevisionConflict)
async def project_revision_fault(request: Request, error: ProjectRevisionConflict):
    return JSONResponse({'detail': {'code': 'project_revision_conflict', 'message': str(error),
                                    'currentRevision': error.current}},
                        status_code=409, headers={'Cache-Control': 'no-store', 'ETag': f'"{error.current}"'})

@app.exception_handler(project_locks.ProjectLocked)
async def project_locked_fault(request: Request, error: project_locks.ProjectLocked):
    return JSONResponse({'detail': error.detail}, status_code=423, headers={'Cache-Control': 'no-store'})

@app.exception_handler(PasswordProtectionError)
async def password_protection_fault(request: Request, error: PasswordProtectionError):
    return JSONResponse({'detail': str(error)}, status_code=409, headers={'Cache-Control': 'no-store'})
runtime = WorkflowRuntime()
debugger = DebugManager(runtime)
from .shared_listeners import START_TIMEOUT as SHARED_START_TIMEOUT, SharedListener
runtime_states: dict[str, dict] = {}
active_runs: dict[str, asyncio.Task] = {}
# Keep preview routing on the live revision, including its selected profile.
_http_snapshots: dict[str, tuple[asyncio.Task, Project, str, set[tuple[str, str]]]] = {}
debug_runs: dict[str, asyncio.Task] = {}
execution_batches: dict[str, dict] = {}
execution_owner: ContextVar[tuple[str, str] | None] = ContextVar('execution_owner', default=None)
terminal_execution_states = frozenset({'completed', 'failed', 'stopped'})


def _execution_key(project_id: str) -> str:
    owner = execution_owner.get()
    return owner[1] if owner and owner[0] == project_id else project_id


def _batch_active(project_id: str) -> bool:
    batch = execution_batches.get(project_id)
    return bool(batch and (batch.get('stopping') or any(
        _batch_task_status(row) not in terminal_execution_states for row in batch['tasks'].values()
    )))


def _single_debug_active(project_id: str) -> bool:
    return any(state['project'].id == project_id and not state.get('_retainForBatch')
               and state['status'] not in terminal_execution_states for state in tuple(debugger.sessions.values()))

async def _write_runtime_logs(project, environment, entries):
    if entries:
        await asyncio.to_thread(append_project_logs, project.id, project.name, list(entries),
                                _project_log_directory(project, environment))

async def _record_execution(operation, *args, **kwargs):
    try:
        await asyncio.to_thread(operation, *args, **kwargs)
        return True
    except (OSError, sqlite3.Error, ValueError, TypeError):
        logging.getLogger(__name__).exception('Unable to update Studio execution history')
        return False


async def _persist_debug_logs(state):
    lock = state.get('_logWriteLock')
    if lock is None:
        lock = state['_logWriteLock'] = asyncio.Lock()
    async with lock:
        logs = state['logs']
        dropped = getattr(logs, 'dropped', 0)
        cursor = max(0, int(state.get('persistedLogCount', 0)) - dropped)
        total = dropped + len(logs)
        if cursor < len(logs):
            # Details hold the data of the job. They are for the open session and do not go to the log file.
            entries = [{key: value for key, value in entry.items() if key != 'details'} if 'details' in entry else entry for entry in logs[cursor:]]
            write = asyncio.create_task(_write_runtime_logs(state['project'], state.get('environment', 'local'), entries))
            try:
                await asyncio.shield(write)
            except asyncio.CancelledError:
                await write
                state['persistedLogCount'] = total
                raise
        state['persistedLogCount'] = total
        if state['status'] in ('completed', 'failed', 'stopped') and not state.get('historyRecorded'):
            state['historyRecorded'] = await _record_execution(execution_history.save_debug, state)


async def _cancel_and_wait(task: asyncio.Task | None, timeout: float = 3.0) -> None:
    """Cancel an owned runtime task and observe its cleanup before returning."""
    if not task or task.done() or task is asyncio.current_task(): return
    # A caller may have signalled cancellation before releasing a connector.
    # Do not interrupt the task again while its cleanup is already running.
    if not task.cancelling(): task.cancel()
    try:
        await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
    except (asyncio.CancelledError, asyncio.TimeoutError):
        pass
    except Exception:
        # Runtime errors have already been captured in the execution log. Stop
        # remains a lifecycle operation and must not be blocked by them.
        pass

async def _stop_debug_session(session_id: str, *, release_listener: bool = True) -> dict:
    """Stop every task owned by a debug session, then rollback its resources.

    ``release_listener=False`` leaves the project's active run alone: an abandoned
    non-listener session does not own it, and it may be another execution's listener.
    """
    state = debugger.sessions.get(session_id)
    if not state: raise ValueError('Debug session not found')
    lock = state.get('_stopLock')
    if lock is None:
        lock = state['_stopLock'] = asyncio.Lock()
    async with lock:
        if state.get('status') == 'stopped': return debugger.view(state)
        project = state['project']
        # Publish the stop intent synchronously. Listener/debug loops inspect
        # this flag, so they cannot re-arm while cancellation is delivered.
        state['stopRequested'] = True
        state['status'] = 'stopping'
        from .debug_http import finish_request
        finish_request(state,'HTTP debug session stopped')
        debug_task = debug_runs.pop(session_id, None)
        listener_task = active_runs.pop(state.get('_executionKey', project.id), None) if release_listener else None
        await asyncio.gather(
            _cancel_and_wait(debug_task),
            _cancel_and_wait(listener_task),
            asyncio.to_thread(terminate_execution_processes, session_id),
        )
        pending = state.pop('pendingSapDelivery', None)
        if pending and not pending.get('transport', {}).get('completed'):
            try: sap_adapter.acknowledge_idoc(pending['listenerKey'], pending['deliveryId'], False)
            except Exception: pass
        view = await debugger.stop(session_id)
        await asyncio.to_thread(runtime.close_jms_delivery_listeners, project.id, session_id)
        await _persist_debug_logs(state)
        return view

class StudioEntryCache:
    """Keep the Studio shell fresh without wrapping API request streams."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (diagnostics.settings and scope['type'] == 'http' and scope['path'].startswith('/api/')
                and not scope['path'].startswith('/api/studio-diagnostics')):
            reported = False

            async def send_api(message):
                nonlocal reported
                if message['type'] == 'http.response.start' and message['status'] >= 500:
                    diagnostics.count('runtime.server_error')
                    reported = True
                await send(message)

            try:
                await self.app(scope, receive, send_api)
            except Exception:
                if not reported:
                    diagnostics.count('runtime.server_error')
                raise
            return
        if scope['type'] != 'http' or scope['path'] not in ('/', '/index.html'):
            await self.app(scope, receive, send)
            return

        async def send_entry(message):
            if message['type'] == 'http.response.start':
                headers = MutableHeaders(scope=message)
                headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
                headers['Pragma'] = 'no-cache'
                headers['Expires'] = '0'
            await send(message)

        await self.app(scope, receive, send_entry)


app.add_middleware(StudioEntryCache)


# Studio API request guard (CSRF and DNS rebinding).
# Inbound preview listeners serve external callers and apply their own policy.
_EXTERNAL_API_PREFIXES = ('/api/listeners/', '/api/listener-tasks/')
_LOOPBACK_HOSTS = frozenset({'localhost', '127.0.0.1', '::1'})
_SAFE_API_METHODS = frozenset({'GET', 'HEAD', 'OPTIONS'})
_DEFAULT_PORTS = {'http': 80, 'https': 443, 'ws': 80, 'wss': 443}


def _split_authority(value: str) -> tuple[str, int | None] | None:
    """Return the lower-case hostname and optional port of a Host/authority value."""
    from urllib.parse import urlsplit
    value = (value or '').strip()
    if not value or any(character in value for character in '/\\@?# '):
        return None
    try:
        parsed = urlsplit('//' + value)
        port = parsed.port
    except ValueError:
        return None
    if not parsed.hostname:
        return None
    return parsed.hostname.rstrip('.').casefold(), port


def _env_entries(name: str) -> list[str]:
    return [entry.strip().casefold() for entry in os.environ.get(name, '').replace(',', ' ').split() if entry.strip()]


def _trusted_studio_host(host_header: str, peer: str | None) -> bool:
    """Allow loopback names plus hosts configured for server/container deployments.

    ``MINA_ALLOWED_HOSTS`` accepts ``name``, ``name:port``, ``.suffix`` or ``*``.
    A rebinding attacker cannot make a browser send a loopback or reserved name.
    """
    authority = _split_authority(host_header)
    if authority is None:
        return False
    hostname, port = authority
    if hostname in _LOOPBACK_HOSTS or hostname.endswith('.localhost'):
        return True
    # RFC 6761 reserves .test; it is never delegated in public DNS. Starlette's
    # in-process TestClient uses a non-IP peer that no real socket can present.
    if hostname.endswith('.test') or (hostname == 'testserver' and peer == 'testclient'):
        return True
    for entry in _env_entries('MINA_ALLOWED_HOSTS'):
        if entry == '*':
            return True
        if entry.startswith('.') and hostname.endswith(entry):
            return True
        allowed = _split_authority(entry)
        if allowed and allowed[0] == hostname and (allowed[1] is None or allowed[1] == port):
            return True
    return False


def _ip_literal_host(host_header: str) -> bool:
    authority = _split_authority(host_header)
    if authority is None:
        return False
    try:
        ip_address(authority[0])
    except ValueError:
        return False
    return True


def _same_origin_headers(origin: str | None, site: str | None, host_header: str) -> bool:
    """Reject browser requests from another site or origin."""
    if site is not None and site not in ('same-origin', 'none'):
        return False
    if not origin:
        return True
    from urllib.parse import urlsplit
    if origin.strip().casefold() in _env_entries('MINA_ALLOWED_ORIGINS'):
        return True
    try:
        parsed = urlsplit(origin.strip())
        origin_port = parsed.port or _DEFAULT_PORTS.get(parsed.scheme)
    except ValueError:
        return False
    authority = _split_authority(host_header)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.path not in ('', '/')
            or authority is None):
        return False
    hostname, port = authority
    return (parsed.hostname.rstrip('.').casefold() == hostname
            and origin_port == (port or _DEFAULT_PORTS.get(parsed.scheme)))


class StudioRequestGuard:
    """Protect the Studio API from cross-site requests and DNS rebinding.

    Every ``/api`` request must name a trusted host. State-changing requests
    must also come from the same origin. The desktop token middleware in
    ``run_sidecar.py`` still runs first for installed Studio.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] not in ('http', 'websocket'):
            await self.app(scope, receive, send)
            return
        path = scope.get('path') or ''
        # /api/health returns static data and is probed by Kubernetes/Docker
        # using the pod IP as Host, so it must not require a trusted host.
        health_probe = path == '/api/health' and scope.get('method', 'GET').upper() in _SAFE_API_METHODS
        if (not (path == '/api' or path.startswith('/api/')) or path.startswith(_EXTERNAL_API_PREFIXES)
                or health_probe):
            await self.app(scope, receive, send)
            return
        hosts = [value for key, value in scope.get('headers', []) if key == b'host']
        host = hosts[0].decode('latin-1') if len(hosts) == 1 else ''
        peer = (scope.get('client') or (None, None))[0]
        detail = None
        if not _trusted_studio_host(host, peer):
            detail = 'Untrusted Host header. Open Studio from its local address or add the host to MINA_ALLOWED_HOSTS.'
        elif scope['type'] == 'websocket' or scope.get('method', 'GET').upper() not in _SAFE_API_METHODS:
            headers = {}
            for key, value in scope.get('headers', []):
                if key in (b'origin', b'sec-fetch-site'):
                    headers.setdefault(key.decode('latin-1'), []).append(value.decode('latin-1'))
            if any(len(values) > 1 for values in headers.values()) or not _same_origin_headers(
                    (headers.get('origin') or [None])[0], (headers.get('sec-fetch-site') or [None])[0], host):
                detail = 'Cross-site request rejected. Use the Studio page served by this runtime.'
        if detail is None:
            await self.app(scope, receive, send)
            return
        if scope['type'] == 'websocket':
            await send({'type': 'websocket.close', 'code': 1008})
            return
        await JSONResponse({'detail': detail, 'code': 'untrusted_request'}, status_code=403,
                           headers={'Cache-Control': 'no-store'})(scope, receive, send)


app.add_middleware(StudioRequestGuard)


def _local_studio_request(request: Request) -> bool:
    try:
        local = request.client is not None and ip_address(request.client.host).is_loopback
    except ValueError:
        local = False
    site, origin = request.headers.get('sec-fetch-site'), request.headers.get('origin')
    return bool(local and request.url.hostname in ('localhost', '127.0.0.1', '::1')
                and site in (None, 'same-origin')
                and (site is not None or not origin or origin == str(request.base_url).rstrip('/')))


class PortCheckRequest(BaseModel):
    host: str = Field(min_length=1, max_length=255)
    port: StrictInt = Field(ge=1, le=65535)
    timeout_seconds: StrictInt = Field(default=3, ge=1, le=10)


@app.post('/api/studio/port-check')
async def port_check(request: Request, payload: PortCheckRequest):
    from .port_check import check_port

    headers = {'Cache-Control': 'no-store'}
    if not _local_studio_request(request):
        raise HTTPException(403, 'Open TCP Port Check from the local Studio runtime.', headers=headers)
    try:
        result = await check_port(payload.host, payload.port, payload.timeout_seconds)
    except ValueError as error:
        raise HTTPException(400, str(error), headers=headers) from None
    return JSONResponse(result, headers=headers)


@app.post('/api/studio/passwords')
async def password_tool(request: Request):
    headers = {'Cache-Control': 'no-store'}
    if not _local_studio_request(request):
        raise HTTPException(403, 'Open the password tool from the local Studio runtime.', headers=headers)
    if request.headers.get('content-type', '').split(';', 1)[0].lower() != 'application/json':
        raise HTTPException(415, 'Expected a JSON request.', headers=headers)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 2 * 1024 * 1024:
            raise HTTPException(413, 'Password tool input is too large.', headers=headers)
        body.extend(chunk)
    try:
        payload = json.loads(body.decode('utf-8'))
    except (ValueError, RecursionError):
        raise HTTPException(400, 'Enter a password or encrypted value.', headers=headers) from None
    if (not isinstance(payload, dict) or payload.get('mode') not in ('encrypt', 'decrypt')
            or not isinstance(payload.get('value'), str) or not payload['value']):
        raise HTTPException(400, 'Enter a password or encrypted value.', headers=headers)
    value = payload['value']
    cipher = password_cipher()
    if payload['mode'] == 'encrypt':
        if len(value.encode('utf-8', errors='surrogatepass')) > 1024 * 1024:
            raise HTTPException(413, 'Use a password of up to 1 MiB.', headers=headers)
        result = cipher.encrypt(value)
    else:
        result = cipher.decrypt(value.strip())
        if not isinstance(result, str):
            result = json.dumps(result, ensure_ascii=False)
    return JSONResponse({'value': result}, headers=headers)


@app.get('/api/studio-diagnostics')
async def studio_diagnostics_status():
    return JSONResponse({'enabled': bool(diagnostics.settings), 'status': diagnostics.status},
                        headers={'Cache-Control': 'no-store'})


@app.post('/api/studio-diagnostics/events', status_code=204)
async def studio_diagnostics_event(request: Request):
    if not diagnostics.settings:
        return Response(status_code=204)
    site, origin = request.headers.get('sec-fetch-site'), request.headers.get('origin')
    if site not in (None, 'same-origin') or (site is None and origin and origin != str(request.base_url).rstrip('/')):
        return Response(status_code=403)
    if request.headers.get('content-type', '').split(';', 1)[0].lower() != 'application/json':
        return Response(status_code=415)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 128:
            return Response(status_code=413)
        body.extend(chunk)
    try:
        event = json.loads(body)
    except (ValueError, UnicodeError):
        return Response(status_code=400)
    if not isinstance(event, str) or event not in STUDIO_EVENTS:
        return Response(status_code=400)
    diagnostics.count(event)
    return Response(status_code=204)


async def _flush_studio_diagnostics():
    while True:
        await asyncio.to_thread(diagnostics.flush)
        await asyncio.sleep(5)


def _debug_idle_timeout() -> float:
    try:
        return max(0.0, float(os.environ.get('MINA_DEBUG_IDLE_TIMEOUT', 1800)))
    except ValueError:
        return 1800.0


def _touch_debug_session(state: dict | None) -> None:
    if state is not None:
        state['_lastSeen'] = time.monotonic()


async def _expire_idle_debug_sessions(now: float | None = None) -> list[str]:
    """Stop paused or listening debug sessions that no Studio has looked at for a while.

    A closed browser otherwise leaves a paused job holding JDBC transactions,
    unacknowledged deliveries and listeners until the runtime restarts.
    Studio polls an open session every second, so only abandoned ones expire.
    """
    timeout = _debug_idle_timeout()
    if not timeout:
        return []
    now = time.monotonic() if now is None else now
    expired = [session_id for session_id, state in list(debugger.sessions.items())
               if state.get('status') in ('paused', 'listening') and not state.get('stopRequested')
               and not state.get('_retainForBatch') and now - state.setdefault('_lastSeen', now) >= timeout]
    for session_id in expired:
        state = debugger.sessions.get(session_id)
        if state is None:
            continue
        state['logs'].append({'time': log_timestamp(), 'level': 'WARN', 'kind': 'lifecycle', 'sessionId': session_id,
                              'message': f'Debug session stopped after {int(timeout)} s without a Studio connection'})
        try:
            await _stop_debug_session(session_id)
        except Exception:
            logging.getLogger(__name__).exception('Unable to stop idle debug session %s', session_id)
    return expired


async def _sweep_idle_debug_sessions():
    while True:
        await asyncio.sleep(60)
        await _expire_idle_debug_sessions()


def _studio_worker_threads() -> int:
    """Blocking calls that run at the same time: the rule and default of an exported application."""
    default = max(32, (os.cpu_count() or 1) + 4)
    text = (os.getenv('MINA_WORKER_THREADS') or '').strip()
    if not text or text.lower() == 'auto':
        return default
    if text.isascii() and text.isdigit() and 1 <= int(text[:6]) <= 1024:
        return int(text)
    logging.getLogger(__name__).warning('MINA_WORKER_THREADS must be a whole number between 1 and 1024; using %d', default)
    return default


@app.on_event('startup')
async def size_worker_threads():
    # Python's own default is 5 on a one-CPU container: a few flows that wait
    # for slow servers would then hold up saving and every other Run.
    from concurrent.futures import ThreadPoolExecutor
    asyncio.get_running_loop().set_default_executor(
        ThreadPoolExecutor(_studio_worker_threads(), thread_name_prefix='asyncio'))


@app.on_event('startup')
async def start_debug_idle_sweeper():
    app.state.debug_sweeper = asyncio.create_task(_sweep_idle_debug_sessions())


@app.on_event('shutdown')
async def stop_debug_idle_sweeper():
    task = getattr(app.state, 'debug_sweeper', None)
    if task:
        await _cancel_and_wait(task)
        app.state.debug_sweeper = None


@app.on_event('startup')
async def start_studio_diagnostics():
    await asyncio.to_thread(diagnostics.configure)
    if diagnostics.settings:
        app.state.diagnostics_task = asyncio.create_task(_flush_studio_diagnostics())


@app.on_event('shutdown')
async def stop_studio_diagnostics():
    task = getattr(app.state, 'diagnostics_task', None)
    if task:
        await _cancel_and_wait(task)
        app.state.diagnostics_task = None
        await asyncio.to_thread(diagnostics.flush, deliver=False)


@app.on_event('shutdown')
async def shutdown_native_connectors():
    """Stop persistent JCo processes before the runtime exits/reloads."""
    launches = (row['launch'] for batch in execution_batches.values() for row in batch['tasks'].values())
    pending = list({task for task in [*active_runs.values(), *debug_runs.values(), *launches] if task and not task.done()})
    for task in pending: task.cancel()
    if pending: await asyncio.gather(*pending, return_exceptions=True)
    await runtime.drain_background(cancel=True)
    active_runs.clear()
    _http_snapshots.clear()
    debug_runs.clear()
    for project_id in list(execution_batches):
        _discard_batch(project_id)
    sap_adapter.close_all()
    await asyncio.to_thread(runtime.close_publishers)
    await asyncio.to_thread(close_project_log_handlers)
    from .http_transport import close_clients
    await asyncio.to_thread(close_clients)

INBOUND_OPERATIONS = {None, 'listen', 'receiver', 'service'}


@app.post('/api/event-contracts/review')
def review_event_contract(body: dict):
    from .event_contracts import review_contract
    if not isinstance(body.get('document'), str):
        raise HTTPException(400, 'An AsyncAPI JSON or YAML document is required')
    try:
        return review_contract(body['document'])
    except (ValueError, TypeError, RecursionError) as error:
        raise HTTPException(400, str(error)) from None

_PRODUCTION_PROFILE = re.compile(r'(?<![a-z])(?:prod|production|prd)(?![a-z])')
_NON_PRODUCTION_PROFILE = re.compile(r'(?<![a-z])(?:pre|non)[\s_.-]*(?:prod|production|prd)(?![a-z])')


def production_profile(environment: str) -> bool:
    """Treat prod/production/prd as whole words: PRD, prod-eu, "Production EU", eu_prod2.

    Staging names such as pre-prod and non-prod remain available in Studio.
    """
    name = _NON_PRODUCTION_PROFILE.sub(' ', str(environment or '').casefold())
    return bool(_PRODUCTION_PROFILE.search(name))


def require_studio_environment(environment: str):
    if production_profile(environment):
        raise HTTPException(403, 'Production cannot be used to run, debug or test in Studio. Select a non-production environment.')


def _environment_values(item: Project, environment: str) -> dict:
    return {prop.key: prop.value for prop in item.properties.get(environment, [])}

def _project_log_directory(item: Project, environment: str) -> str:
    return str(_environment_values(item, environment).get('runtime.logDirectory') or '').strip()

def _resolved_resource_config(item: Project, activity, properties: dict) -> dict:
    context = {'properties': properties, 'input': {}, 'last': {}, 'vars': {}, 'context': {}, 'project': item}
    resource_id = runtime.resolve(activity.config.get('resourceId'), context)
    resource = next((value for value in item.resources if value.id == resource_id), None)
    if not resource: return {}
    return runtime.resolve(resource.config,context)

def _http_listener_members(item,task,event):
    blueprint=event.config.get('apiBlueprintId')
    if not blueprint or _execution_key(item.id) != item.id:return [(task,event)]
    members=[]
    for candidate in item.tasks:
        events=effective_event_activities(candidate.activities,candidate.transitions)
        if (candidate.kind=='starter' and len(events)==1 and events[0].type=='rest'
                and events[0].config.get('operation')=='receiver' and events[0].config.get('apiBlueprintId')==blueprint
                and events[0].config.get('resourceId')==event.config.get('resourceId')):
            members.append((candidate,events[0]))
    return members

async def _start_http_listener(item,task,event,environment,debug_handler=None):
    from .http_server import serve
    resources={value.id:value for value in item.resources};properties=_environment_values(item,environment)
    context={'properties':properties,'input':{},'last':{},'vars':{},'context':{},'project':item}
    members=_http_listener_members(item,task,event)
    routes=[((selected.id,starter.id),{**_resolved_resource_config(item,starter,properties),'_httpScope':item.id},runtime.resolve(starter.config,context)) for selected,starter in members]
    by_task={selected.id:selected for selected,_ in members}
    key = _execution_key(item.id)
    previous=active_runs.pop(key,None)
    if previous:await _cancel_and_wait(previous)
    application_variables = runtime.shared_variables.bind_application(item.id, item.shared_variables)
    async def handle(metadata,payload):
        task_id,event_id=metadata
        result=await runtime.run(by_task[task_id],payload,resources,properties,event_id,item,environment=environment,
                                 application_variables=application_variables)
        await _write_runtime_logs(item, environment, result.logs)
        _publish_runtime_state(item.id,status='listening',logs=(runtime_states.get(key,{}).get('logs',[])+result.logs)[-500:],result=result,environment=environment)
        await _record_execution(execution_history.save_run, item, by_task[task_id], environment, result)
        if result.status!='completed':raise RuntimeError('HTTP integration failed')
        return result.output
    ready=asyncio.Event()
    shared=(execution_batches.get(item.id) or {}).get('listeners',{}).get(key) if key!=item.id else None
    if shared:
        # Requests arrive in the context of the common server. Give each one the owner of its task.
        owner=execution_owner.get()
        async def owned(metadata,payload):
            token=execution_owner.set(owner)
            try:return await (debug_handler or handle)(metadata,payload)
            finally:execution_owner.reset(token)
        hosted=shared.serve(task.id,routes,owned,ready)
    else:hosted=serve(routes,debug_handler or handle,ready)
    job=asyncio.create_task(hosted);active_runs[key]=job
    if debug_handler is None:
        _http_snapshots[key] = (job, item, environment, {route[0] for route in routes})

        def release_snapshot(finished):
            snapshot = _http_snapshots.get(key)
            if snapshot and snapshot[0] is finished:
                _http_snapshots.pop(key, None)

        job.add_done_callback(release_snapshot)
    waiter=asyncio.create_task(ready.wait())
    try:
        # Tasks on one port wait for each other before their server starts.
        timeout=SHARED_START_TIMEOUT if shared else 15
        done,_=await asyncio.wait([job,waiter],timeout=timeout,return_when=asyncio.FIRST_COMPLETED)
        if job in done:await job
        if not ready.is_set():raise RuntimeError(f'HTTP listener did not start within {timeout} seconds')
    except BaseException:
        if active_runs.get(key) is job:
            active_runs.pop(key, None)
        await _cancel_and_wait(job)
        raise
    finally:
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)


def _listener_endpoints(item: Project, task, environment: str, base_url: str = '') -> list[dict]:
    properties = {prop.key: prop.value for prop in item.properties.get(environment, [])}
    endpoints = []
    for activity in effective_event_activities(task.activities, task.transitions):
        if activity.type not in ('http_listener', 'rest', 'soap') or activity.config.get('operation') not in INBOUND_OPERATIONS: continue
        cfg = _resolved_resource_config(item, activity, properties)
        from .http_server import listener_config, server_tls
        effective=listener_config(cfg,runtime.resolve(activity.config,{'properties':properties,'input':{},'last':{},'vars':{},'context':{}}))
        path = effective['path']
        tls = server_tls(effective)
        from .api_docs import public_base,document_urls,methods_for
        from .http_transport import boolean
        live = {**effective, 'apiPublicBaseUrl': ''}
        configured_url = public_base(effective) + path
        live_url = public_base(live) + path
        relative_url = (f'/api/listener-tasks/{quote(item.id, safe="")}/{quote(task.id, safe="")}{path}' if _execution_key(item.id) != item.id
                        else f'/api/listeners/{item.id}{path}')
        methods = methods_for(effective)
        endpoints.append({'taskId': task.id, 'activityId': activity.id, 'name': activity.name, 'type': activity.type,
                          'methods': methods, 'path': path, 'url': live_url, 'previewUrl': base_url.rstrip('/') + relative_url if base_url else relative_url,
                          'relativeUrl': relative_url, 'configuredUrl': configured_url, 'tlsEnabled': tls,
                          'authentication': cfg.get('authentication', 'None'),
                          **(document_urls(live) if activity.type!='soap' and boolean(effective.get('apiDocsEnabled'),True) else {}),
                          'collectionDownloadUrl':f'/api/projects/{item.id}/http-docs/postman?environment={environment}&task_id={task.id}'})
    return endpoints

def _lifecycle_logs(item: Project, endpoints: list[dict]) -> list[dict]:
    now = log_timestamp()
    logs = [
        {'time': now, 'level': 'INFO', 'kind': 'lifecycle', 'message': f'MINA runtime initializing application {item.name}', 'startedAt': now},
        {'time': now, 'level': 'INFO', 'kind': 'lifecycle', 'message': f'Application module loaded: {item.name} ({len(item.tasks)} task(s), {len(item.resources)} shared resource(s))'},
        {'time': now, 'level': 'INFO', 'kind': 'lifecycle', 'message': f'Application {item.name} started', 'startedAt': now},
    ]
    logs.extend({'time': now, 'level': 'INFO', 'kind': 'endpoint', 'message': (f'{endpoint["name"]} is ready and waiting on {endpoint["url"]}' if endpoint.get('kind') == 'subscription' else f'{", ".join(endpoint["methods"])} listener ready at {endpoint["url"]}')} for endpoint in endpoints)
    return logs

def _startup_diagnostics(item: Project, task, resources: dict, properties: dict, environment: str, mode: str) -> list[dict]:
    """Create production-safe startup diagnostics without logging secrets."""
    now = log_timestamp()
    entries: list[dict] = []
    emit = lambda phase, message, **details: entries.append({'time': now, 'level': 'INFO', 'kind': 'startup', 'phase': phase, 'message': message, **details})
    emit('application', f'Integration solution kickoff: {item.name}', mode=mode, buildVersion=os.getenv('MINA_BUILD_VERSION', 'source'), taskId=task.id, environment=environment)
    loaded_modules = []
    for name, module in sorted(sys.modules.items()):
        if module is None: continue
        loaded_modules.append({'name': name, 'package': getattr(module, '__package__', '') or '', 'file': str(getattr(module, '__file__', '') or '')})
    emit('python', 'Python runtime modules loaded at startup', pythonVersion=platform.python_version(), executable=sys.executable, frozen=bool(getattr(sys, '_MEIPASS', None)), moduleCount=len(loaded_modules), modules=loaded_modules)
    property_source = project_dir(item.id) / 'properties' / f'{safe_component(environment)}.json'
    emit('properties', 'Environment properties loaded', source=str(property_source) if property_source.exists() else 'project model / environment store', propertyCount=len(properties), secretValuesRedacted=True)
    emit('threads', 'Runtime thread configuration resolved', configuredWorkers=str(_studio_worker_threads()), processThreads=threading.active_count(), cpuCount=os.cpu_count() or 1)
    otel = telemetry_status()
    emit('telemetry', 'OpenTelemetry status inspected', **otel, status='registered' if otel.get('registered') else 'not_registered')
    used_ids = {activity.config.get('resourceId') for solution_task in item.tasks for activity in solution_task.activities if activity.config.get('resourceId')}
    connector_inventory = []
    for resource in resources.values():
        if resource.id not in used_ids: continue
        context = {'properties': properties, 'input': {}, 'last': {}, 'vars': {}, 'context': {}}
        resolved = {key: runtime.resolve(value, context) for key, value in resource.config.items()}
        endpoint = _connector_endpoint(resource.type, resolved)
        connector_inventory.append({'id': resource.id, 'name': resource.name, 'type': resource.type, 'status': 'pending', 'connectionPolicy': 'lazy / opened when the activity executes', 'endpoint': endpoint})
    emit('connectors', 'Connectors used by the integration solution discovered', count=len(connector_inventory), connectors=connector_inventory, unusedResourceCount=len(resources) - len(connector_inventory))
    errors = []
    for resource in resources.values():
        if resource.type == 'sap' and str(resource.config.get('mode') or 'external').lower() == 'external':
            if not str(resource.config.get('driverDirectory') or '').strip(): errors.append(f'{resource.name}: SAP JCo driver directory uses default search locations')
    if errors:
        entries.append({'time': now, 'level': 'WARN', 'kind': 'configuration', 'phase': 'validation', 'message': 'Application configuration warnings detected', 'issues': errors})
    emit('configuration', 'Application configuration validation completed', status='warnings' if errors else 'valid', taskCount=len(item.tasks), resourceCount=len(resources), activityCount=sum(len(value.activities) for value in item.tasks))
    emit('application', f'Application startup sequence prepared for {mode} mode', status='starting')
    return entries

def _connector_endpoint(connector_type: str, config: dict) -> dict:
    """Return connection targets without credentials or secret query values."""
    kind = str(connector_type or '').lower()
    if kind in ('http', 'rest', 'soap'):
        from .http_server import server_tls
        scheme = 'https' if server_tls(config) else 'http'
        host, port = config.get('host') or config.get('hostname') or '', config.get('port')
        base = f'{scheme}://{host}{f":{port}" if port and str(port) not in ("80", "443") else ""}'
        return {'protocol': scheme, 'url': base + str(config.get('basePath') or config.get('path') or '')}
    if kind in ('sap', 'sap_tid'):
        return {'protocol': 'sap-jco', 'applicationServer': config.get('applicationServerHost'), 'systemNumber': config.get('systemNumber'), 'gateway': f'{config.get("gatewayHost") or ""}:{config.get("gatewayService") or ""}', 'programId': config.get('programId')}
    if kind in ('kafka',): return {'protocol': 'kafka', 'bootstrapServers': config.get('bootstrapServers') or config.get('serverUrl'), 'topic': config.get('topic')}
    if kind == 'jms' and is_jboss(config):
        config = jboss_config(config)
        return {'protocol': 'jboss-mq', 'provider': config.get('provider'), 'url': config.get('jndiProviderUrl'), 'connectionFactory': config.get('connectionFactory')}
    if kind in ('ems', 'jms') and str(config.get('connectionFactoryType') or '').lower() == 'jndi':
        return {'protocol': kind, 'url': config.get('jndiProviderUrl'), 'connectionFactory': config.get('connectionFactory'), 'destination': config.get('destination') or config.get('queue') or config.get('topic')}
    if kind in ('ems', 'jms', 'amqp'): return {'protocol': kind, 'url': config.get('serverUrl') or config.get('brokerUrl'), 'destination': config.get('destination') or config.get('queue') or config.get('topic')}
    if kind in ('jdbc', 'snowflake'): return {'protocol': 'jdbc', 'url': config.get('url') or config.get('serverUrl') or config.get('account'), 'database': config.get('database'), 'schema': config.get('schema')}
    if kind == 'pubsub': return {'protocol': 'gcp-pubsub', 'project': config.get('projectId'), 'subscription': config.get('subscription'), 'topic': config.get('topic')}
    return {'protocol': kind}

def _publish_runtime_state(project_id: str, *, status: str, logs: list[dict], endpoints=None, result=None,
                           environment: str | None = None, detached_task: str | None = None, clear_outputs: bool = False):
    from .execution_analytics import activity_timings
    key = _execution_key(project_id)
    previous = runtime_states.get(key, {})
    executions = list(previous.get('executions', []))
    last_execution = previous.get('lastExecution')
    if result is not None:
        execution = {
            'runId': result.run_id, 'correlationId': result.correlation_id, 'status': result.status,
            'startedAt': result.started_at, 'endedAt': result.ended_at, 'durationMs': result.duration_ms,
            'activityOutputs': result.activity_outputs if detached_task is None else {},
            'taskOutputs': result.task_outputs if detached_task is None else {},
            'activityTimings': activity_timings(result.logs),
        }
        idoc = next((entry['sapIDoc'] for entry in result.logs if 'sapIDoc' in entry), None)
        if idoc is not None:
            execution['sapIDoc'] = idoc
        if getattr(result, 'tracked_fields', None):
            execution['trackedFields'] = result.tracked_fields  # business keys of the job
        if detached_task is not None:
            execution['detachedTask'] = detached_task
        else:
            last_execution = execution
        executions = ([execution] + executions)[:(100 if key == project_id else 10)]
    update_outputs = result is not None and detached_task is None
    clear_outputs = clear_outputs or status == 'stopped'
    state = {
        'status': status, 'updatedAt': log_timestamp(),
        'environment': environment or previous.get('environment', 'local'),
        'logs': logs, 'endpoints': endpoints if endpoints is not None else previous.get('endpoints', []),
        'activityOutputs': {} if clear_outputs else result.activity_outputs if update_outputs else previous.get('activityOutputs', {}),
        'taskOutputs': {} if clear_outputs else result.task_outputs if update_outputs else previous.get('taskOutputs', {}),
        'lastExecution': last_execution, 'executions': executions,
    }
    runtime_states[key] = state
    return state

async def _record_detached_execution(project, task, environment, result):
    previous = runtime_states.get(_execution_key(project.id))
    if previous is None:
        return
    logs = (previous.get('logs', []) + result.logs)[-500:]
    _publish_runtime_state(project.id, status=previous.get('status', 'idle'), logs=logs,
                           result=result, detached_task=task.name)
    await _write_runtime_logs(project, environment or project.active_environment, result.logs)


runtime.on_detached_result = _record_detached_execution


def _is_continuous_event(activity) -> bool:
    return activity.config.get('operation') in CONTINUOUS_EVENT_OPERATIONS.get(activity.type, set())

def _event_subscription(item: Project, task, activity, environment: str) -> dict:
    properties = _environment_values(item, environment)
    context = {'properties': properties, 'input': {}, 'last': {}, 'vars': {}, 'context': {}, 'project': item}
    config = runtime.resolve(activity.config, context)
    resource = next((value for value in item.resources if value.id == config.get('resourceId')), None)
    resource_config = _resolved_resource_config(item, activity, properties)
    # Display and runtime diagnostics must use the effective configuration:
    # SAP gateway/program settings usually live on the shared resource, not
    # on the listener activity itself.
    effective = {**resource_config, **config}
    resource_name = resource.name if resource else str(config.get('resourceId') or ('' if activity.type in ('timer', 'file') else 'unconfigured connection'))
    if activity.type == 'sap':
        messaging_source = str(effective.get('messagingSource') or 'NoMessaging')
        if messaging_source.lower().replace(' ', '') not in ('', 'nomessaging', 'direct'):
            destination = f"{messaging_source} · {effective.get('messagingDestination') or 'unconfigured destination'}"
            messaging_resource = next((value for value in item.resources if value.id == effective.get('messagingResourceId')), None)
            if messaging_resource: resource_name = f'{resource.name if resource else "SAP"} / {messaging_resource.name}'
        else:
            gateway = f"{effective.get('gatewayHost') or effective.get('gwhost') or 'unknown-host'}:{effective.get('gatewayService') or effective.get('gwserv') or 'unknown-service'}"
            program_id = effective.get('programId') or effective.get('progid') or 'unconfigured-program-id'
            destination = f"{program_id} · gateway {gateway}"
    else:
        destination = effective.get('destination') or effective.get('queue') or effective.get('topic') or effective.get('subscription') or effective.get('programId') or effective.get('path') or ('configured schedule' if activity.type == 'timer' else 'default')
    technology = activity.type.upper()
    if effective.get('operation') == 'mllp_receive':
        technology, resource_name, destination = 'HL7 MLLP', '', f"{effective.get('host') or 'all addresses'}:{effective.get('port') or 'no port'}"
    return {
        'taskId': task.id, 'activityId': activity.id, 'name': activity.name, 'type': activity.type,
        'kind': 'subscription', 'methods': ['EVENT'], 'status': 'ready', 'destination': str(destination),
        'resourceName': resource_name, 'url': ' · '.join(filter(None, (technology, resource_name, str(destination)))),
    }

def _listener_context(item: Project, task, resources: dict, properties: dict, environment: str, debug_session_id: str | None = None) -> dict:
    return {
        'input': {}, 'vars': {}, 'last': {}, 'resources': resources, 'properties': properties,
        'project': item, 'runtime': runtime, 'logs': [], 'activities': {},
        'captureSapIntakeTiming': True,
        'tasks': {task.id: {'name': task.name, 'activities': {}}},
        'context': {'taskId': task.id, 'activityId': '', 'environment': environment, 'debugSessionId': debug_session_id, 'executionId': debug_session_id or item.id,
                    **application_identity(item)},
    }

async def _parallel_event_loops(item: Project, task, activity, environment: str, count: int):
    """Run `count` independent receivers of one message starter (consumer, session or pull loop each)."""
    link = ListenerLink(activity.name)  # one outage is one log line, not one for each receiver
    try:
        await asyncio.gather(*(_continuous_event_loop(item, task, activity, environment, link=link) for _ in range(count)))
    finally:
        state_key = _execution_key(item.id)
        if active_runs.get(state_key) is asyncio.current_task(): active_runs.pop(state_key, None)

def _link_entry(level: str, message: str, activity, task) -> list[dict]:
    """The log line of a lost or restored listener connection, if there is anything new to say."""
    return [{'time': log_timestamp(), 'level': level, 'kind': 'listener', 'message': message,
             'activityId': activity.id, 'taskId': task.id}] if message else []


def _gateway_entry(link: ListenerLink, output, activity, task) -> list[dict]:
    """SAP JCo registers again at the gateway by itself; show when it is gone and when it is back."""
    state = output.pop('gatewayState', None) if isinstance(output, dict) else None
    if state == 'lost':
        failure = link.failed('gateway', ConnectionError(output.get('gatewayMessage') or 'the SAP gateway connection was lost'))
        return _link_entry(failure.level, failure.message, activity, task)
    return _link_entry('INFO', link.working('gateway') if state == 'connected' else '', activity, task)


async def _continuous_event_loop(item: Project, task, activity, environment: str, debug_session_id: str | None = None,
                                 link: ListenerLink | None = None):
    link = link or ListenerLink(activity.name)
    listener_owner = uuid4().hex
    application_variables = runtime.shared_variables.bind_application(item.id, item.shared_variables)
    project_id = item.id
    state_key = _execution_key(project_id)
    resources = {resource.id: resource for resource in item.resources}
    properties = _environment_values(item, environment)
    retry_delay = 1.0
    seen_files = None
    failed_debug_jobs = 0
    current = asyncio.current_task()
    try:
        while True:
            sap_delivery_id = None
            sap_listener_key = None
            sap_intake_ms = 0.0
            if debug_session_id:
                session = debugger.sessions.get(debug_session_id)
                if not session or session.get('status') == 'stopped': return
                if session.get('status') not in ('listening',):
                    await asyncio.sleep(.1)
                    continue
                if session.get('failedEventJobs', 0) != failed_debug_jobs:
                    # Like Run: the released message comes back at once and must not spin the listener.
                    failed_debug_jobs = session.get('failedEventJobs', 0)
                    if activity.type not in ('timer', 'file') and activity.config.get('operation') != 'mllp_receive':
                        await asyncio.sleep(retry_delay)
                        retry_delay = min(30.0, retry_delay * 2)
                elif not session.get('lastJobStatus'):
                    retry_delay = 1.0
            context = _listener_context(item, task, resources, properties, environment, debug_session_id)
            context['_listenerLoop'] = listener_owner  # keeps one broker connection for this loop
            if not debug_session_id:
                # "Auto" Kafka/Pub/Sub receipts wait for the job outcome: run()
                # confirms them on success; anything left is released below.
                context['_deliveryScope'] = set()
                context['_eventReceive'] = True  # this receipt triggers the job
            try:
                output = await runtime.execute_with_policy(activity, context)
                resolved_config = runtime.resolve(activity.config, context)
                if activity.type == 'file' and activity.config.get('operation') == 'poll':
                    output, seen_files = file_poll_events(output, resolved_config, seen_files)
                jco_diagnostics = output.pop('jcoDiagnostics', []) if isinstance(output, dict) else []
                if jco_diagnostics:
                    diagnostic_logs = []
                    for detail in jco_diagnostics:
                        diagnostic_logs.append({'time': log_timestamp(), 'level': 'INFO', 'kind': 'connector', 'connector': 'SAP JCo', **detail, 'activityId': activity.id, 'taskId': task.id})
                link_logs = _link_entry('INFO', link.working(listener_owner), activity, task) + _gateway_entry(link, output, activity, task)
                if jco_diagnostics or link_logs:
                    diagnostic_logs = (diagnostic_logs if jco_diagnostics else []) + link_logs
                    if debug_session_id:
                        session = debugger.sessions.get(debug_session_id)
                        if session: session['logs'].extend(diagnostic_logs)
                    else:
                        previous = runtime_states.get(state_key, {})
                        logs = (list(previous.get('logs', [])) + diagnostic_logs)[-500:]
                        _publish_runtime_state(project_id, status='listening', logs=logs, environment=environment)
                    append_project_logs(project_id, item.name, diagnostic_logs, _project_log_directory(item, environment))
                if not _event_available(output):
                    retry_delay = 1.0  # no failed message is waiting
                    await asyncio.sleep(max(.1, float(resolved_config.get('pollInterval', 1) or 1)) if activity.type in ('file', 'basic') and activity.config.get('operation') != 'mllp_receive' else .1)
                    continue
                repeat, timer_delay = timer_repeat(resolved_config, output) if activity.type == 'timer' else (True, 0.0)
                if activity.type == 'sap' and isinstance(output, dict):
                    # These are transport-control values, not business payload.
                    # Keep them out of mappings and logs while retaining them
                    # until the workflow has committed or rolled back the SAP
                    # transaction.
                    sap_delivery_id = output.pop('_sapDeliveryId', None)
                    sap_listener_key = output.pop('_sapListenerKey', None)
                    sap_intake_ms = output.pop('_sapIntakeMs', 0.0)
                if debug_session_id:
                    delivery_transport = {
                        'deliveryId': sap_delivery_id,
                        'listenerKey': sap_listener_key,
                        'sapIntakeMs': sap_intake_ms,
                        'functionName': output.get('functionName') if isinstance(output, dict) else None,
                        'operation': activity.config.get('operation'),
                        'invocationProtocol': output.get('invocationProtocol') if isinstance(output, dict) else None,
                    }
                    session = debugger.sessions.get(debug_session_id)
                    if session and session.get('frames'):
                        session['frames'][-1]['context']['transport'] = delivery_transport
                        if not repeat:
                            session['oneShotEvent'] = True
                    polled = json.loads(json.dumps(output, default=str)) if activity.type == 'file' else None
                    await debugger.trigger_event(debug_session_id, output)
                    session = debugger.sessions.get(debug_session_id)
                    if polled and session and session.get('status') == 'listening':
                        for problem in await asyncio.to_thread(file_poll_finish, polled, resolved_config, not delivery_transport.get('eventFailed')):
                            session['logs'].append({'time': log_timestamp(), 'level': 'WARNING', 'kind': 'connector', 'message': problem, 'activityId': activity.id, 'taskId': task.id})
                    if sap_delivery_id and sap_listener_key and not delivery_transport.get('completed'):
                        if session and session.get('status') == 'listening':
                            request_reply = activity.config.get('operation') == 'rfc_bapi_listener' and str(delivery_transport.get('invocationProtocol') or 'Request/Reply').lower().replace('-', '').replace('/', '') in ('requestreply', 'srfc')
                            sap_adapter.acknowledge_idoc(sap_listener_key, sap_delivery_id, not request_reply and not delivery_transport.get('eventFailed'))
                            if request_reply:
                                session['status'] = 'failed'
                                session['logs'].append({'time': log_timestamp(), 'level': 'ERROR', 'kind': 'connector', 'message': 'RFC/BAPI request completed without a Reply from RFC/BAPI activity; SAP request was rolled back.', 'activityId': activity.id, 'taskId': task.id})
                        elif session and session.get('status') in ('failed', 'stopped'):
                            sap_adapter.acknowledge_idoc(sap_listener_key, sap_delivery_id, False)
                        elif session:
                            # A breakpoint pauses before completion. Hold the
                            # SAP transaction until the user resumes or stops.
                            session['pendingSapDelivery'] = {'listenerKey': sap_listener_key, 'deliveryId': sap_delivery_id, 'transport': delivery_transport}
                    if session:
                        await _persist_debug_logs(session)
                        _publish_runtime_state(project_id, status=session.get('status', 'listening'), logs=session['logs'][-500:], endpoints=session.get('endpoints', []), environment=environment)
                    if activity.type == 'timer':
                        if not repeat: return
                        if timer_delay: await asyncio.sleep(timer_delay)
                    elif activity.type == 'file':
                        await asyncio.sleep(max(.1, float(resolved_config.get('pollInterval', 1) or 1)))
                    elif activity.type == 'sap' and isinstance(output, dict) and output.get('mock'):
                        await asyncio.sleep(.1)  # a mock connection always has an event
                    continue
                try:
                    result = await runtime.run(task, output, resources, properties, activity.id, item, event_output=output,
                                               transport={'sapIntakeMs': sap_intake_ms} if sap_intake_ms else None,
                                               environment=environment, application_variables=application_variables,
                                               delivery_scope=context.get('_deliveryScope'))
                    if sap_delivery_id and sap_listener_key:
                        sap_adapter.acknowledge_idoc(sap_listener_key, sap_delivery_id, result.status == 'completed')
                except Exception:
                    if sap_delivery_id and sap_listener_key:
                        try: sap_adapter.acknowledge_idoc(sap_listener_key, sap_delivery_id, False)
                        except Exception: pass
                    raise
                finally:
                    # Release (nack) every receipt the job did not confirm.
                    if context.get('_deliveryScope'):
                        await runtime.release_delivery_scope(context['_deliveryScope'])
                previous = runtime_states.get(state_key, {})
                combined_logs = list(previous.get('logs', [])) + result.logs
                append_project_logs(project_id, item.name, result.logs, _project_log_directory(item, environment))
                _publish_runtime_state(project_id, status='listening' if repeat else result.status,
                                       logs=combined_logs[-500:], result=result, environment=environment,
                                       endpoints=None if repeat else [])
                await _record_execution(execution_history.save_run, item, task, environment, result)
                if result.status != 'completed' and activity.type == 'file' and activity.config.get('operation') == 'poll':
                    # Report the files of a failed job again on the next poll.
                    seen_files = file_poll_redeliver(output, resolved_config, seen_files)
                if activity.type == 'file' and activity.config.get('operation') == 'poll':
                    problems = await asyncio.to_thread(file_poll_finish, output, resolved_config, result.status == 'completed')
                    if problems:
                        notes = [{'time': log_timestamp(), 'level': 'WARNING', 'kind': 'connector', 'message': problem, 'activityId': activity.id, 'taskId': task.id} for problem in problems]
                        append_project_logs(project_id, item.name, notes, _project_log_directory(item, environment))
                        _publish_runtime_state(project_id, status='listening', logs=(combined_logs + notes)[-500:], environment=environment)
                if (result.status != 'completed' and activity.type not in ('timer', 'file')
                        and activity.config.get('operation') != 'mllp_receive'):  # an HL7 sender already has its AE
                    # The released message is redelivered; back off so a poison
                    # message cannot spin the listener (matches engine_main).
                    await asyncio.sleep(retry_delay)
                    retry_delay = min(30.0, retry_delay * 2)
                    continue
                retry_delay = 1.0
                if activity.type == 'timer':
                    if not repeat: return
                    if timer_delay: await asyncio.sleep(timer_delay)
                elif activity.type == 'file':
                    await asyncio.sleep(max(.1, float(resolved_config.get('pollInterval', 1) or 1)))
            except asyncio.CancelledError:
                if context.get('_deliveryScope'):
                    await asyncio.shield(runtime.release_delivery_scope(context['_deliveryScope']))
                raise
            except Exception as exc:
                if context.get('_deliveryScope'):
                    try: await runtime.release_delivery_scope(context['_deliveryScope'])
                    except Exception: pass
                failure = link.failed(listener_owner, exc)
                if entries := _link_entry(failure.level, failure.message, activity, task):
                    if debug_session := debugger.sessions.get(debug_session_id):
                        debug_session['logs'].extend(entries)
                    previous = runtime_states.get(state_key, {})
                    logs = (list(previous.get('logs', [])) + entries)[-500:]
                    append_project_logs(project_id, item.name, entries, _project_log_directory(item, environment))
                    _publish_runtime_state(project_id, status='listening', logs=logs, environment=environment)
                await asyncio.sleep(failure.delay)
    finally:
        await asyncio.shield(asyncio.to_thread(runtime.close_listener_clients, owner=listener_owner))
        if activity.type == 'sap':
            # Cancelling the Python listener task does not automatically stop
            # the persistent Java/JCo process. Close it when a Debug session
            # ends so a restarted session cannot share the old stdout stream.
            try:
                cfg = runtime.resolve(activity.config, {'properties': properties, 'input': {}, 'last': {}, 'vars': {}, 'context': {}, 'project': item})
                resource = resources.get(cfg.get('resourceId'))
                if resource: cfg = sap_settings(runtime.resolve(resource.config, {'properties': properties, 'input': {}, 'last': {}, 'vars': {}, 'context': {}, 'project': item}), cfg)
                sap_adapter.stop_listener(cfg, sap_listener_owner(item.id, task.id, activity.id))
            except Exception:
                pass
        if active_runs.get(state_key) is current: active_runs.pop(state_key, None)

async def _continuous_sap_event_loop(item: Project, task, activity, environment: str):
    """Process SAP IDocs concurrently while keeping one TID per workflow.

    JCo invokes callbacks concurrently.  The old deployment loop consumed one
    callback only after the complete workflow finished, which could leave SAP
    callbacks waiting long enough to hit CPIC/tRFC timeouts during a batch.
    Each worker below owns one delivery and acknowledges it only after the
    workflow succeeds; the bounded worker count provides backpressure without
    dropping IDocs.
    """
    application_variables = runtime.shared_variables.bind_application(item.id, item.shared_variables)
    project_id = item.id
    state_key = _execution_key(project_id)
    resources = {resource.id: resource for resource in item.resources}
    properties = _environment_values(item, environment)
    sap_config = {}
    try:
        configured = runtime.resolve(activity.config, {'properties': properties, 'input': {}, 'last': {}, 'vars': {}, 'context': {}, 'project': item})
        resource = resources.get(configured.get('resourceId'))
        sap_config = sap_settings(runtime.resolve(resource.config, {'properties': properties, 'input': {}, 'last': {}, 'vars': {}, 'context': {}, 'project': item}) if resource else {}, configured)
        worker_count = max(1, min(64, int(sap_config.get('maxConcurrentIdocs') or sap_config.get('maximumConnections') or sap_config.get('connectionCount') or 8)))
    except (TypeError, ValueError):
        worker_count = 8
    source = str(sap_config.get('messagingSource') or '').strip().lower().replace(' ', '')
    if activity.config.get('operation') == 'idoc_listener' and source not in ('', 'nomessaging', 'direct', 'sapjcorfc/idoc_inbound_asynchronous'):
        worker_count = 1  # IDocs from a broker keep the order and the acknowledgement of that broker
    listener_owner = uuid4().hex
    retry_delay = 1.0
    link = ListenerLink(activity.name)
    stop = asyncio.Event()
    # A JCo server is one registered RFC listener, not one listener per
    # application worker.  Reading its event stream concurrently lets workers
    # consume each other's startup/log events and can make the bridge appear
    # to exit while SAP is still connected.  Serialize only the receive call;
    # the workflow itself remains concurrently processed below.
    receive_lock = asyncio.Lock()

    async def worker(index: int):
        nonlocal retry_delay
        while not stop.is_set():
            context = _listener_context(item, task, resources, properties, environment)
            # A broker-sourced IDoc is confirmed only after its job succeeds.
            context.update({'_listenerLoop': listener_owner, '_deliveryScope': set(), '_eventReceive': True})
            delivery_id = None
            listener_key = None
            sap_intake_ms = 0.0
            transport = {}
            try:
                async with receive_lock:
                    output = await runtime.execute_with_policy(activity, context)
                diagnostics = output.pop('jcoDiagnostics', []) if isinstance(output, dict) else []
                if isinstance(output, dict):
                    delivery_id = output.pop('_sapDeliveryId', None)
                    listener_key = output.pop('_sapListenerKey', None)
                    sap_intake_ms = output.pop('_sapIntakeMs', 0.0)
                entries = [{'time': log_timestamp(), 'level': 'INFO', 'kind': 'connector', 'connector': 'SAP JCo', **detail, 'activityId': activity.id, 'taskId': task.id} for detail in diagnostics]
                entries += _link_entry('INFO', link.working(index), activity, task) + _gateway_entry(link, output, activity, task)
                if entries:
                    previous = runtime_states.get(state_key, {})
                    combined = (list(previous.get('logs', [])) + entries)[-500:]
                    _publish_runtime_state(project_id, status='listening', logs=combined, environment=environment)
                    await _write_runtime_logs(item, environment, entries)
                if not _event_available(output):
                    await asyncio.sleep(.1)
                    continue
                transport = {
                    'deliveryId': delivery_id,
                    'listenerKey': listener_key,
                    'sapIntakeMs': sap_intake_ms,
                    'functionName': output.get('functionName') if isinstance(output, dict) else None,
                    'operation': activity.config.get('operation'),
                    'invocationProtocol': output.get('invocationProtocol') if isinstance(output, dict) else None,
                }
                result = await runtime.run(task, output, resources, properties, activity.id, item, event_output=output,
                                           transport=transport, environment=environment, application_variables=application_variables,
                                           delivery_scope=context['_deliveryScope'])
                await runtime.release_delivery_scope(context['_deliveryScope'])
                request_reply = activity.config.get('operation') == 'rfc_bapi_listener' and str(transport.get('invocationProtocol') or 'Request/Reply').lower().replace('-', '').replace('/', '') in ('requestreply', 'srfc')
                if delivery_id and listener_key and request_reply and result.status == 'completed' and not transport.get('completed'):
                    result.status = 'failed'
                    result.output = {}
                    result.logs.append({'time': log_timestamp(), 'level': 'ERROR', 'kind': 'connector', 'message': 'RFC/BAPI request completed without a Reply from RFC/BAPI activity; SAP request was rolled back.', 'activityId': activity.id, 'taskId': task.id})
                ack_error = None
                try:
                    if delivery_id and listener_key and not transport.get('completed'):
                        sap_adapter.acknowledge_idoc(listener_key, delivery_id, result.status == 'completed')
                        transport['completed'] = True
                except Exception as exc:
                    if activity.config.get('operation') != 'idoc_listener':
                        raise
                    ack_error = exc
                    result.status = 'failed'
                    result.logs.append({'time': log_timestamp(), 'level': 'ERROR', 'kind': 'listener',
                                        'message': str(exc), 'activityId': activity.id, 'taskId': task.id})
                if activity.config.get('operation') == 'idoc_listener':
                    details = idoc_delivery_details(output)
                    result.logs.append({'time': log_timestamp(), 'kind': 'sap-idoc',
                        'level': 'INFO' if result.status == 'completed' else 'ERROR',
                        'message': f"SAP IDoc {details['documentNumber'] or '(document number unavailable)'}: workflow {result.status}",
                        'activityId': activity.id, 'taskId': task.id, 'sapIDoc': details})
                previous = runtime_states.get(state_key, {})
                combined_logs = (list(previous.get('logs', [])) + result.logs)[-500:]
                _publish_runtime_state(project_id, status='listening', logs=combined_logs, result=result, environment=environment)
                await _record_execution(execution_history.save_run, item, task, environment, result)
                await _write_runtime_logs(item, environment, result.logs)
                if ack_error is not None:
                    raise ack_error
                if isinstance(output, dict) and output.get('mock'):
                    await asyncio.sleep(.1)  # a mock connection always has an event; as in the exported engine
                if worker_count == 1 and result.status != 'completed' and not delivery_id:
                    await asyncio.sleep(retry_delay)  # the broker redelivers the IDoc at once
                    retry_delay = min(30.0, retry_delay * 2)
                    continue
                retry_delay = 1.0
            except asyncio.CancelledError:
                if context['_deliveryScope']:
                    await asyncio.shield(runtime.release_delivery_scope(context['_deliveryScope']))
                if delivery_id and listener_key and not transport.get('completed'):
                    try: sap_adapter.acknowledge_idoc(listener_key, delivery_id, False)
                    except Exception: pass
                raise
            except Exception as exc:
                await runtime.release_delivery_scope(context['_deliveryScope'])
                if delivery_id and listener_key and not transport.get('completed'):
                    try: sap_adapter.acknowledge_idoc(listener_key, delivery_id, False)
                    except Exception: pass
                failure = link.failed(index, exc)
                if entries := _link_entry(failure.level, failure.message, activity, task):
                    entries[0].update(worker=index, deliveryId=delivery_id)
                    previous = runtime_states.get(state_key, {})
                    logs = (list(previous.get('logs', [])) + entries)[-500:]
                    _publish_runtime_state(project_id, status='listening', logs=logs, environment=environment)
                    await _write_runtime_logs(item, environment, entries)
                await asyncio.sleep(failure.delay)

    workers = [asyncio.create_task(worker(index), name=f'sap-idoc-worker-{index}') for index in range(worker_count)]
    try:
        await asyncio.gather(*workers)
    finally:
        stop.set()
        for task_handle in workers:
            if not task_handle.done(): task_handle.cancel()
        try:
            await asyncio.gather(*workers, return_exceptions=True)
            await asyncio.shield(asyncio.to_thread(runtime.close_listener_clients, owner=listener_owner))
        finally:
            try:
                sap_adapter.stop_listener(sap_config, sap_listener_owner(item.id, task.id, activity.id))
            except Exception:
                pass

def _start_continuous_listener(item: Project, task, activity, environment: str, debug_session_id: str | None = None):
    key = _execution_key(item.id)
    previous = active_runs.get(key)
    if previous and not previous.done(): previous.cancel()
    if activity.type == 'sap':
        # Close an existing JCo server before starting the replacement. This
        # avoids two reader threads competing for one inbound event stream
        # when Debug is stopped and started quickly.
        properties = _environment_values(item, environment)
        context = {'properties': properties, 'input': {}, 'last': {}, 'vars': {}, 'context': {}, 'project': item}
        cfg = runtime.resolve(activity.config, context)
        resource = next((value for value in item.resources if value.id == cfg.get('resourceId')), None)
        if resource: cfg = sap_settings(runtime.resolve(resource.config, context), cfg)
        sap_adapter.stop_listener(cfg)
    receivers = 1
    if not debug_session_id and (activity.type in ('kafka', 'pubsub', 'ems', 'jms') or activity.config.get('operation') == 'mllp_receive'):
        receivers = runtime.listener_worker_count(activity.type, runtime.resolve(
            activity.config, {'properties': _environment_values(item, environment), 'input': {}, 'last': {}, 'vars': {}, 'context': {}, 'project': item}))
    listener = asyncio.create_task(
        _parallel_event_loops(item, task, activity, environment, receivers) if receivers > 1
        else _continuous_event_loop(item, task, activity, environment, debug_session_id)
        if debug_session_id or activity.type != 'sap'
        else _continuous_sap_event_loop(item, task, activity, environment),
        name=f'{item.id}-{task.id}-{activity.id}-listener',
    )
    active_runs[key] = listener
    return listener

@app.get('/api/health')
def health(): return {'status': 'ok', 'runtime': 'python'}

@app.get('/api/diagnostics/threads')
def runtime_threads():
    """Live threads by owner and the runtime registries, to spot what outlived a Stop."""
    from .runtime_heartbeat import thread_inventory
    from . import java_bridge
    return {**thread_inventory(), 'registries': {
        'activeRuns': sorted(active_runs), 'debugRuns': sorted(debug_runs),
        'sapListeners': len(sap_adapter.listeners), 'sapClientPools': len(sap_adapter.client_pools),
        'sapSessions': len(sap_adapter.sessions), 'jmsSenders': len(java_bridge._jms_senders),
        'bridgeProcesses': sum(len(group) for group in java_bridge._active_processes.values()),
        'pendingAcknowledgements': len(runtime.acknowledgements), 'detachedRuns': len(runtime._detached_runs)}}

@app.get('/api/projects/{project_id}/runtime-progress')
async def runtime_progress(project_id: str):
    activities = runtime.active_activities(project_id)
    previous = runtime_states.get(project_id, {}).get('status', 'idle')
    status = 'running' if activities or (project_id in active_runs and previous != 'listening') else previous
    return {'status': status, 'activities': activities}

@app.get('/api/ai/status')
def ai_status():
    from .ai_activity_catalog import PALETTE, eligibility
    return {'available': True, 'provider': 'openai' if os.getenv('OPENAI_API_KEY') else 'local-blueprint',
            'model': os.getenv('MINA_AI_MODEL', 'gpt-5') if os.getenv('OPENAI_API_KEY') else None,
            'credentialsStoredInProject': False,
            'activities': [{'label': 'Script Transform' if row['type'] == 'script_transform' else row['label'],
                            'kind': row['type'], 'eligibility': eligibility(row)} for row in PALETTE]}

app.include_router(jira_story_router)
from .ai_understanding_api import router as ai_understanding_router  # noqa: E402
app.include_router(ai_understanding_router)
from .ai_insights_api import router as ai_insights_router  # noqa: E402
app.include_router(ai_insights_router)
from .mypyunit_studio import router as mypyunit_studio_router  # noqa: E402
app.include_router(mypyunit_studio_router)

@app.post('/api/ai/design-assets/inspect')
async def ai_inspect_design_assets(request: AIBuildAssetInspection):
    from .ai_build_assets import inspect_assets

    saved = await asyncio.to_thread(get_project, request.project_id) if request.project_id else None
    try:
        return await asyncio.to_thread(inspect_assets, request.design_assets, saved.schemas if saved else ())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.post('/api/ai/generate')
async def ai_generate(request: AIBuildRequest):
    try:
        # Free-form English the literal requirement parser cannot resolve is built from its understanding.
        from .ai_understanding_api import generate_design
        return await generate_design(request)
    except RuleFieldError:
        raise
    except httpx.HTTPStatusError as exc:
        raise HTTPException(502, f'AI provider rejected the design request (HTTP {exc.response.status_code}). Check the runtime AI configuration.') from None
    except httpx.RequestError:
        raise HTTPException(502, 'AI Build could not reach its model provider. Check the runtime connection and try again.') from None
    except ProviderResponseError as exc:
        raise HTTPException(502, str(exc)) from None
    except ValidationError as exc:
        issue = exc.errors(include_input=False, include_context=False)[0]
        location = '.'.join(str(part) for part in issue['loc']) or 'project'
        raise HTTPException(422, f'AI Build returned an invalid design at {location}. Review the requirement and try again.') from None
    except (TypeError, KeyError, AttributeError, json.JSONDecodeError):
        raise HTTPException(422, 'AI Build returned an unreadable design. Narrow the requirement and generate another preview.') from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.post('/api/ai/flow')
async def ai_review_flow(request: FlowDesignRequest):
    try:
        return await design_existing_flow(request)
    except httpx.HTTPError:
        raise HTTPException(502, 'The configured AI provider could not review the flow.') from None
    except (ValidationError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
        raise HTTPException(422, 'The generated flow change did not pass MINA validation.') from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


from .ai_developer import DeveloperRequest, JobLimitError, developer_jobs  # noqa: E402


@app.post('/api/ai/develop', status_code=202)
async def ai_develop(request: DeveloperRequest):
    """Start a cancellable autonomous developer run. Poll GET /api/ai/develop/{jobId}."""
    try:
        job = developer_jobs.start(request)
    except JobLimitError as exc:
        raise HTTPException(429, str(exc)) from None
    return {'jobId': job.id, 'status': job.status}


@app.get('/api/ai/develop/{job_id}')
async def ai_develop_status(job_id: str, since: int = 0):
    job = developer_jobs.get(job_id)
    if not job:
        raise HTTPException(404, 'This autonomous developer run is unknown or has expired.')
    return JSONResponse(job.view(max(0, since)), headers={'Cache-Control': 'no-store'})


@app.post('/api/ai/develop/{job_id}/cancel')
async def ai_develop_cancel(job_id: str):
    job = developer_jobs.cancel(job_id)
    if not job:
        raise HTTPException(404, 'This autonomous developer run is unknown or has expired.')
    return {'jobId': job.id, 'status': job.status}


@app.get('/api/ai/develop/{job_id}/package')
async def ai_develop_package(job_id: str):
    """Delivery package of a finished run: mpackage, Python engine export, runbook and test report. Never deploys."""
    job = developer_jobs.get(job_id)
    if not job:
        raise HTTPException(404, 'This autonomous developer run is unknown or has expired.')
    if job.result is None or job.package_project is None or not job.result.get('proposal'):
        raise HTTPException(409, 'The run has not delivered a draft yet.')
    from .ai_autonomy import delivery_package
    body, info = await asyncio.to_thread(delivery_package, job.package_project, job.result)
    return StreamingResponse(io.BytesIO(body), media_type='application/zip',
                             headers={'Content-Disposition': f'attachment; filename="{info["name"]}"',
                                      'Cache-Control': 'no-store'})

@app.get('/api/projects')
def projects(response: Response):
    unavailable = []
    items = list_projects(reveal_passwords=False, unavailable=unavailable)
    if unavailable:
        response.headers['X-MINA-Unavailable-Projects'] = str(len(unavailable))
    return _plain_json_response([libraries.studio_project(item) for item in items], response)

@app.get('/api/workspace/projects')
def workspace_projects(request: Request):
    opened = project_locks.opened_elsewhere(_studio_window(request))
    return [{**item, **opened.get(item['id'].casefold(), {})} for item in list_project_summaries()]


def _studio_window(request: Request) -> project_locks.Window | None:
    """The Studio window that sent the request; None for scripts and other API clients."""
    return project_locks.window(request.headers.get(project_locks.SESSION_HEADER),
                                name=unquote(request.headers.get('x-mina-studio-user', '')[:400]),
                                address=request.client.host if request.client else '',
                                desktop=bool(request.scope.get('mina.desktop')))


class ProjectLockRequest(BaseModel):
    projectIds: list[str] = Field(max_length=500)
    takeOver: bool = False


def _lock_window(request: Request) -> project_locks.Window:
    item = _studio_window(request)
    if item is None:
        raise HTTPException(400, 'The request does not name a Studio window.')
    return item


@app.post('/api/project-locks/open')
def open_project_locks(body: ProjectLockRequest, request: Request):
    """Reserve projects for this window before it opens them. Refused (423) while another window has one open."""
    item = _lock_window(request)
    try:
        for project_id in body.projectIds:
            project_locks.acquire(project_id, item, take_over=body.takeOver)
    except OSError as error:
        raise HTTPException(500, 'Studio could not lock the project for you, so it was not opened. Check that the workspace '
                                 f'folder is writable and has free space ({error.strerror or type(error).__name__}).') from error
    return {'opened': body.projectIds}


@app.post('/api/project-locks/refresh')
def refresh_project_locks(body: ProjectLockRequest, request: Request):
    """Sent every minute by an open window. ``lost`` names the projects another window has now."""
    try:
        return {'lost': project_locks.refresh(body.projectIds, _lock_window(request))}
    except OSError as error:
        raise HTTPException(500, 'Studio could not renew the project locks.') from error


@app.post('/api/project-locks/release')
def release_project_locks(body: ProjectLockRequest, request: Request):
    item = _lock_window(request)
    return {'released': [project_id for project_id in body.projectIds if project_locks.release(project_id, item)]}

def _set_project_revision(response: Response, revision: str) -> None:
    """Expose the saved revision; send it back as If-Match (or expectedRevision) when saving."""
    if revision:
        response.headers['ETag'] = f'"{revision}"'
        response.headers['X-MINA-Project-Revision'] = revision


def _expected_project_revision(request: Request, item: dict) -> str | None:
    """Read the client's base revision from If-Match or the body's expectedRevision field."""
    supplied = item.pop('expectedRevision', None)
    header = request.headers.get('if-match')
    if header is not None and header.strip() != '*':
        values = [value.strip() for value in header.split(',') if value.strip()]
        if len(values) != 1:
            raise HTTPException(400, 'If-Match must name one project revision.')
        supplied = values[0].removeprefix('W/').strip('"')
    if supplied is None:
        return None
    if not isinstance(supplied, str) or len(supplied) > 128:
        raise HTTPException(400, 'expectedRevision must be a project revision string.')
    return supplied


@app.get('/api/projects/{project_id}')
def project(project_id: str, response: Response):
    with STORE_LOCK:
        item = get_project(project_id, reveal_passwords=False)
        if not item: raise HTTPException(404, 'Project not found')
        _set_project_revision(response, project_revision(project_id))
    return _plain_json_response(libraries.studio_project(item), response)

def _plain_json_response(payload, response: Response | None = None):
    """Send a plain-JSON payload without FastAPI's recursive jsonable_encoder walk.

    For a 2,300-activity project that walk took about three quarters of the
    request. The bytes are identical; anything json.dumps cannot encode as is
    (datetimes, decimals, models, NaN, SQLAlchemy keys) keeps the framework path.
    Headers set on the injected ``response`` are carried over as FastAPI would."""
    try:
        result = JSONResponse(payload)
    except (TypeError, ValueError, OverflowError):
        return payload
    if b'"_sa' in result.body:
        return payload
    if response is not None:
        if response.status_code:
            result.status_code = response.status_code
        result.headers.raw.extend(response.headers.raw)
    return result


def _json_pieces(value, dump, depth=6):
    """The JSON of ``value`` in small pieces.

    One call of the JSON writer holds the interpreter until it ends, also in a worker
    thread. Between pieces, listeners and other requests get their turn.
    """
    if depth and type(value) is dict and value and all(type(key) is str for key in value):
        separator = '{'
        for key, child in list(value.items()):
            yield f'{separator}{dump(key)}:'
            yield from _json_pieces(child, dump, depth - 1)
            separator = ','
        yield '}'
    elif type(value) is list and len(value) > 50:
        separator = '['
        for start in range(0, len(value), 50):
            if part := value[start:start + 50]:
                yield separator + dump(part)[1:-1]
                separator = ','
        yield ']'
    else:
        yield dump(value)


class _SnapshotResponse(JSONResponse):
    """Refuses bytes, so that FastAPI's encoder writes them as before (readable text stays text)."""

    def render(self, content) -> bytes:
        def refuse(item): raise TypeError(f'{type(item).__name__} needs the framework encoder')
        def dump(item): return _dumps_exact(item, default=refuse, ensure_ascii=False, allow_nan=False, indent=None, separators=(',', ':'))
        return ''.join(_json_pieces(content, dump)).encode('utf-8')


def _execution_response(payload):
    """Skip FastAPI's recursive conversion for ordinary JSON execution snapshots."""
    try:
        response = _SnapshotResponse(payload, headers={'Cache-Control': 'no-store'})
    except (TypeError, ValueError, OverflowError):
        # Keep framework conversions for bytes, datetimes, decimals and model objects.
        return payload
    # FastAPI excludes SQLAlchemy private keys. Defer to its encoder on candidates.
    return payload if b'"_sa' in response.body else response


def _execution_endpoint(register):
    """Optimize the HTTP boundary only. Batch execution calls these functions directly."""
    def decorate(handler):
        @wraps(handler)
        async def send(*args, **kwargs):
            payload = await handler(*args, **kwargs)
            if isinstance(payload, Response):
                return payload
            # Outputs can be many megabytes; listeners keep answering while they are written.
            return await asyncio.to_thread(_execution_response, payload)
        register(send)
        return handler
    return decorate


def _unchanged():
    return Response(status_code=204, headers={'Cache-Control': 'no-store'})


def _run_token(key):
    """Names the state of a Run that waits for an event or has ended; see DebugManager.state_token."""
    state = runtime_states.get(key)
    if not state or state.get('status') == 'running':
        return None
    logs, last = state.get('logs') or [], state.get('lastExecution') or {}
    newest = (logs[-1].get('time'), logs[-1].get('message')) if logs else None
    seen = (key, state.get('status'), len(logs), newest, state.get('endpoints'), last.get('correlationId'), last.get('endedAt'),
            len(state.get('executions') or ()))
    return hashlib.sha256(repr(seen).encode('utf-8', 'replace')).hexdigest()[:24]


def _execution_summary(row):
    return {key: value for key, value in row.items() if key not in ('activityOutputs', 'taskOutputs')}


@_execution_endpoint(app.get('/api/projects/{project_id}/runtime-state'))
async def runtime_state(project_id: str, detail: Literal['full', 'live', 'analytics', 'pending'] = 'full', known: str | None = None):
    # Runtime polling only needs existence. Keep deserializing installed
    # implementations on the edit and execution paths.
    exists = await asyncio.to_thread((project_dir(project_id) / 'project.json').is_file)
    if not exists and not await asyncio.to_thread(get_project, project_id):
        raise HTTPException(404, 'Project not found')
    token = _run_token(project_id) if detail == 'live' and runtime.execution_snapshot(project_id) is None else None
    if known and token == known:
        return _unchanged()
    state = runtime_states.get(project_id, {'status': 'stopped', 'logs': [], 'endpoints': [], 'activityOutputs': {}, 'taskOutputs': {}, 'lastExecution': None, 'executions': []})
    if detail == 'pending' and state['status'] not in ('running', 'listening'):
        # The launch response carries final outputs. A poll can race startup
        # or completion and must not resend a previous batch's large payloads.
        return {'status': state['status']}
    batch = execution_batches.get(project_id)
    if batch:
        executions = state.get('executions', []) + [
            execution for row in batch['tasks'].values()
            for execution in runtime_states.get(row['key'], {}).get('executions', [])
        ]
        state = {**state, 'executions': sorted(executions, key=lambda execution: execution['startedAt'] or '', reverse=True)[:100]}
    if detail != 'full':
        # Never mutate retained history. Studio only needs the current job's payloads.
        state = {**state, 'executions': [_execution_summary(row) for row in state['executions']],
                 'lastExecution': _execution_summary(state['lastExecution']) if state.get('lastExecution') else None}
        if detail == 'analytics':
            return {'executions': state['executions']}
    snapshot = runtime.execution_snapshot(project_id) if state['status'] != 'stopped' else None
    if snapshot:
        state = {**state, **snapshot}
    if detail == 'pending':
        # The Run monitor displays activity outputs. Only Debug Job Data
        # needs the second copy indexed by task and the resolved inputs.
        state = {**state, 'taskOutputs': {}, 'activityOutputs': {
            key: {field: value for field, value in record.items() if field != 'input'}
            for key, record in state.get('activityOutputs', {}).items()}}
    return {**state, 'stateToken': token} if token else state

@app.get('/api/projects/{project_id}/logs')
def project_logs(project_id: str, limit: int = 1000, environment: str = 'local'):
    item = get_project(project_id)
    if not item: raise HTTPException(404, 'Project not found')
    if environment not in item.properties: raise HTTPException(400, f'Environment {environment!r} was not found')
    directory = _project_log_directory(item, environment)
    return {**project_log_info(project_id, item.name, directory), 'environment': environment, 'propertyKey': 'runtime.logDirectory', 'configuredDirectory': directory, 'entries': read_project_logs(project_id, item.name, limit, directory)}

@app.post('/api/projects')
def create_project(item: dict, request: Request, response: Response):
    try:
        with STORE_LOCK:
            project = libraries.studio_project_input(item)
            project_locks.require_free(project.id, _studio_window(request))
            saved = save_project(project, enforce_names=True)
            _set_project_revision(response, project_revision(saved.id))
        return libraries.studio_project(saved)
    except UnicodeEncodeError: raise
    except ValueError as error: raise HTTPException(400, str(error)) from error


class ProjectCopyRequest(BaseModel):
    name: str = Field(max_length=200)


@app.post('/api/projects/{project_id}/copy')
def copy_saved_project(project_id: str, request: ProjectCopyRequest):
    try:
        saved = copy_project(project_id, request.name)
    except UnicodeEncodeError: raise
    except ValueError as error: raise HTTPException(400, str(error)) from error
    if saved is None: raise HTTPException(404, 'Project not found')
    return {'id': saved.id, 'name': saved.name}


class LibraryPublishRequest(BaseModel):
    project: dict
    id: str
    name: str
    version: str
    description: str = ''
    exports: dict[str, list[str]]
    extra_settings: list[str] = Field(default_factory=list, max_length=500)


class LibraryAttachRequest(BaseModel):
    project: dict
    library_id: str
    version: str
    alias: str
    sha256: str
    preview: bool = False
    allow_breaking: bool = False


class LibraryRemoveRequest(BaseModel):
    clear_bindings: bool = False
    project: dict
    alias: str


@app.get('/api/libraries')
def list_integration_libraries():
    return [libraries.summary(release) for release in libraries.catalog()]


@app.post('/api/libraries/publish')
def publish_integration_library(request: LibraryPublishRequest):
    try:
        release = libraries.publish(libraries.studio_project_input(request.project), request.id, request.name, request.version,
                                    request.description, request.exports, extra_settings=request.extra_settings)
        return libraries.summary(libraries.save_release(release))
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@app.post('/api/libraries/install')
async def install_integration_library(file: UploadFile = File(...)):
    try:
        data = await file.read(libraries.MAX_ARCHIVE_BYTES + 1)
        release = await asyncio.to_thread(libraries.read_archive, data)
        return libraries.summary(await asyncio.to_thread(libraries.save_release, release))
    except (EOFError, RecursionError, zlib.error) as error:
        raise HTTPException(400, 'Invalid or truncated Integration Library archive.') from error
    except (ValueError, RuntimeError, zipfile.BadZipFile) as error:
        raise HTTPException(400, str(error)) from error


@app.delete('/api/libraries/{library_id}/{version}')
def delete_integration_library(library_id: str, version: str):
    """Remove a release from this Studio's catalog. Projects carry their own copy."""
    try:
        removed = libraries.delete_release(library_id, version)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    if not removed:
        raise HTTPException(404, 'Integration Library version not found.')
    return {'deleted': True}


@app.get('/api/libraries/{library_id}/{version}/archive')
def download_integration_library(library_id: str, version: str):
    release = libraries.catalog_release(library_id, version)
    if release is None:
        raise HTTPException(404, 'Integration Library version not found.')
    return library_archive_response(release)


def library_archive_response(release: libraries.LibraryRelease):
    try:
        archive = libraries.archive_bytes(release)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    return Response(archive, media_type='application/zip',
                    headers={'Content-Disposition': f'attachment; filename="{release.id}-{release.version}.mlib"'})


@app.post('/api/libraries/pin/archive')
def download_pinned_integration_library(pin: dict):
    try:
        pin = libraries.resolve_pin(pin, pin.get('project_id', ''))
        release = libraries.LibraryRelease.model_validate(pin.library)
        if libraries.digest(release) != pin.sha256:
            raise ValueError('Integration Library does not match its pinned checksum.')
        return library_archive_response(release)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@app.post('/api/libraries/attach')
def attach_integration_library(request: LibraryAttachRequest):
    try:
        project = libraries.studio_project_input(request.project)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    pins = project.libraries
    old = next((pin for pin in pins if pin.alias == request.alias), None)
    if old and old.library['id'] != request.library_id:
        raise HTTPException(409, 'Choose a different alias for this library.')
    release = libraries.catalog_release(request.library_id, request.version)
    # Projects carry the installed release so the same pin remains portable.
    if release is None and old and old.library['version'] == request.version:
        try:
            release = libraries.saved_release(old)
            libraries.require_project_tables(release)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
    if release is None:
        raise HTTPException(404, 'Integration Library version not found.')
    if libraries.digest(release) != request.sha256:
        raise HTTPException(409, 'The library checksum differs from the selected release.')
    try:
        changes = libraries.broken_exports(libraries.saved_release(old), release) if old else []
        replacement = LibraryPin(alias=request.alias, sha256=request.sha256, library=release.model_dump(mode='json'))
        try:
            updated = libraries.pinned_project(project, [pin if pin.alias != request.alias else replacement for pin in pins]
                                               if old else [*pins, replacement])
            libraries.validate_project_references(updated, project)
        except ValueError as error:
            if request.preview:
                return {'breakingChanges': changes, 'blockedBy': str(error)}
            raise
        if request.preview:
            return {'breakingChanges': changes}
        if changes and not request.allow_breaking:
            raise HTTPException(409, 'Review breaking changes before changing the installed version.')
        return {'project': libraries.studio_project(updated), 'breakingChanges': changes}
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@app.post('/api/libraries/remove')
def remove_integration_library(request: LibraryRemoveRequest):
    try:
        project = libraries.studio_project_input(request.project)
        current = next((pin for pin in project.libraries if pin.alias == request.alias), None)
        if current is None:
            raise HTTPException(404, 'Library alias is no longer installed in this project.')
        updated = libraries.pinned_project(project, [pin for pin in project.libraries if pin.alias != request.alias])
        libraries.validate_project_references(updated, project)
        if request.clear_bindings:
            libraries.remove_bindings(updated, current)
        return libraries.studio_project(updated)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


def require_library_bindings(item: Project, environment: str, task_id: str | None = None):
    if item.libraries and (missing := libraries.unbound_settings(item, environment, task_id)):
        raise HTTPException(400, f'Configure Integration Library properties in {environment}: {", ".join(missing)}')


def require_configured_transports(item: Project, task_id: str | None = None, environment: str | None = None):
    messages = []
    for task in libraries.reachable_tasks(item, environment or item.active_environment, task_id):
        for activity in task.activities:
            if message := transport_placeholder_message(activity.config):
                messages.append(f'{task.name} / {activity.name}: {message}')
    if messages:
        raise HTTPException(400, ' '.join(messages))

class APIBlueprintRequest(BaseModel):
    document: str | dict
    operationIds: list[str] = Field(default_factory=list,max_length=512)
    connection: dict = Field(default_factory=dict)
    name: str = Field(default='',max_length=128)
    responseMode: str = 'stub'
    mockExamples: dict[str, StrictInt] = Field(default_factory=dict,max_length=512)
    packagePath: PackagePath = 'Default'
    referenceDocuments: dict[str, str | dict] = Field(default_factory=dict,max_length=15)
    documentPath: str = Field(default='',max_length=1024)

@app.post('/api/api-blueprint/validate')
def validate_api_blueprint(request: APIBlueprintRequest):
    from .api_blueprint import validate_blueprint
    try:return validate_blueprint(request.document,reference_documents=request.referenceDocuments,document_path=request.documentPath)
    except (ValueError,KeyError,TypeError,RecursionError) as error:raise HTTPException(400,str(error)) from None

@app.post('/api/api-blueprint/plan')
def plan_api_blueprint(request: APIBlueprintRequest):
    from .api_blueprint import blueprint_plan
    try:return blueprint_plan(request.document,request.operationIds,request.connection,request.name,request.responseMode,request.packagePath,reference_documents=request.referenceDocuments,document_path=request.documentPath,mock_examples=request.mockExamples)
    except (ValueError,KeyError,TypeError,RecursionError) as error:raise HTTPException(400,str(error)) from None

class APIBlueprintUpdateRequest(APIBlueprintRequest):
    resourceId: str = Field(min_length=1,max_length=256)
    expectedRevision: str = Field(default='',max_length=64)
    previewToken: str = Field(default='',max_length=64)
    reviewed: bool = False

@app.post('/api/projects/{project_id}/api-blueprint/preview')
def preview_api_blueprint_update(project_id: str, request: APIBlueprintUpdateRequest):
    from .blueprint_update import update_plan
    item=get_project(project_id)
    if not item:raise HTTPException(404,'Project not found')
    try:
        _,report=update_plan(item,request.resourceId,request.document,request.operationIds,
            reference_documents=request.referenceDocuments,document_path=request.documentPath,response_mode=request.responseMode,mock_examples=request.mockExamples)
        return report
    except (ValueError,KeyError,TypeError,RecursionError) as error:raise HTTPException(400,str(error)) from None

@app.post('/api/projects/{project_id}/api-blueprint/apply')
def apply_api_blueprint_update(project_id: str, request: APIBlueprintUpdateRequest, response: Response, http_request: Request):
    from .blueprint_update import apply_update, UpdateConflict
    project_locks.require_free(project_id, _studio_window(http_request))
    running=active_runs.get(project_id)
    if _batch_active(project_id) or (running is not None and not running.done()) or _single_debug_active(project_id):
        raise HTTPException(409,'Stop Run and Debug before updating this API contract.')
    if not get_project(project_id):raise HTTPException(404,'Project not found')
    try:
        project,report=apply_update(project_id,request.resourceId,request.document,request.operationIds,request.expectedRevision,
            request.reviewed,request.previewToken,reference_documents=request.referenceDocuments,document_path=request.documentPath,response_mode=request.responseMode,mock_examples=request.mockExamples)
        # The update saved the project; hand the new revision to the client so its
        # next If-Match save is not rejected as a conflict.
        revision=project_revision(project.id)
        _set_project_revision(response,revision)
        return {'project':libraries.studio_project(project),'changes':report,'revision':revision}
    except UpdateConflict as error:raise HTTPException(409,str(error)) from None
    except (ValueError,KeyError,TypeError,RecursionError) as error:raise HTTPException(400,str(error)) from None
    except (OSError,RuntimeError) as error:raise HTTPException(500,'API update could not be saved safely. '+str(error)) from None

@app.put('/api/projects/{project_id}')
def update_project(project_id: str, item: dict, request: Request, response: Response):
    if project_id != item.get('id'): raise HTTPException(400, 'Project id mismatch')
    expected = _expected_project_revision(request, item)
    try:
        with STORE_LOCK:
            project_locks.require_free(project_id, _studio_window(request))
            saved = save_project(libraries.studio_project_input(item), enforce_names=True, expected_revision=expected)
            _set_project_revision(response, project_revision(project_id))
        document = libraries.studio_project(saved)
        _record_project_version(project_id, document, autosave=request.headers.get('x-mina-autosave') == 'true')
        return _plain_json_response(document, response)
    except (ProjectRevisionConflict, UnicodeEncodeError):
        raise
    except ValueError as error: raise HTTPException(400, str(error)) from error


def _record_project_version(project_id: str, document: dict, **options):
    """Version history is best effort: it never fails or delays a save with an error."""
    from . import project_versions
    try:
        return project_versions.record(project_id, document, **options)
    except (OSError, sqlite3.Error, ValueError, TypeError) as error:
        if options.get('checkpoint') and isinstance(error, ValueError):
            raise
        logging.getLogger(__name__).exception('Unable to record project version')
        return None


class ProjectCheckpointRequest(BaseModel):
    label: str = Field(min_length=1, max_length=120)


@app.get('/api/projects/{project_id}/versions')
def project_version_list(project_id: str):
    from . import project_versions
    if not get_project(project_id, reveal_passwords=False): raise HTTPException(404, 'Project not found')
    return JSONResponse({'versions': project_versions.list_versions(project_id),
                         'limit': project_versions.version_limit()}, headers={'Cache-Control': 'no-store'})


@app.get('/api/projects/{project_id}/versions/{version_id}')
def project_version_detail(project_id: str, version_id: str):
    from . import project_versions
    if not get_project(project_id, reveal_passwords=False): raise HTTPException(404, 'Project not found')
    version = project_versions.get_version(project_id, version_id)
    if not version: raise HTTPException(404, 'This version is no longer in the project history')
    return JSONResponse(version, headers={'Cache-Control': 'no-store'})


@app.post('/api/projects/{project_id}/versions')
def project_version_checkpoint(project_id: str, request: ProjectCheckpointRequest, http_request: Request):
    """Name the saved project as a checkpoint that autosave never replaces."""
    project_locks.require_free(project_id, _studio_window(http_request))
    saved = get_project(project_id, reveal_passwords=False)
    if not saved: raise HTTPException(404, 'Project not found')
    try:
        version = _record_project_version(project_id, libraries.studio_project(saved), label=request.label, checkpoint=True)
    except ValueError as error: raise HTTPException(400, str(error)) from error
    if version is None: raise HTTPException(500, 'The checkpoint could not be recorded.')
    return version

@app.delete('/api/projects/{project_id}')
async def remove_project(project_id: str, request: Request):
    await asyncio.to_thread(project_locks.require_free, project_id, _studio_window(request))
    if _batch_active(project_id):
        raise HTTPException(409, 'Stop the current execution batch before deleting the project.')
    active = active_runs.get(project_id)
    if (active and not active.done()) or _single_debug_active(project_id):
        await stop_project(project_id)
        if (active and not active.done()) or _single_debug_active(project_id):
            raise HTTPException(409, 'Execution is still stopping. Retry deletion after shutdown.')
    if not await asyncio.to_thread(delete_project, project_id): raise HTTPException(404, 'Project not found')
    await asyncio.to_thread(project_locks.forget, project_id)
    runtime_states.pop(project_id, None)
    active_runs.pop(project_id, None)
    for session_id, state in tuple(debugger.sessions.items()):
        if state['project'].id == project_id and state['status'] in terminal_execution_states:
            debugger.sessions.pop(session_id, None)
    runtime.shared_variables.clear_application(project_id)
    runtime.discard_memory_broker(project_id)
    await asyncio.to_thread(close_project_log_handlers, project_id)
    _discard_batch(project_id)
    await _record_execution(execution_history.delete_project_history, project_id)
    from . import project_versions
    await _record_execution(project_versions.delete_project_versions, project_id)
    return {'deleted': True, 'projectId': project_id}

@app.get('/api/projects/{project_id}/json')
def project_json(project_id: str):
    item = get_project(project_id, reveal_passwords=False)
    if not item: raise HTTPException(404, 'Project not found')
    filename = re.sub(r'[^A-Za-z0-9_.-]+','-',item.name).strip('-') or item.id
    # HTTP header values are Latin-1. Percent-encode the folder so a Windows
    # profile such as C:\Users\李雷 does not turn the download into a 500.
    storage = quote(str(project_dir(project_id)), safe=':/\\ ._-~')
    return Response(json.dumps(libraries.studio_project(item, workspace=True), indent=2), media_type='application/json', headers={'Content-Disposition':f'attachment; filename="{filename}.json"','X-Project-Storage':storage})

@app.post('/api/projects/{project_id}/tasks/{task_id}/test-input')
def validate_subtask_test_input(project_id: str, task_id: str, request: SubtaskInputRequest):
    from .subtask_testing import subtask_input, subtask_start
    from lxml.etree import Error as XmlError
    item = get_project(project_id)
    task = next((task for task in item.tasks if task.id == task_id), None) if item else None
    if not task:
        raise HTTPException(404, 'Subtask not found')
    try:
        report = subtask_input(item, task, subtask_start(task), request.input,
                               describe='input' not in request.model_fields_set, input_format=request.input_format)
        report.pop('input', None)
        return report
    except (ValueError, XmlError, MinaFault) as error:
        raise HTTPException(422, str(error)) from None


@app.get('/api/projects/{project_id}/execution-history')
def execution_history_list(project_id: str):
    if not get_project(project_id): raise HTTPException(404, 'Project not found')
    return JSONResponse({'executions': execution_history.list_executions(project_id)}, headers={'Cache-Control': 'no-store'})


@app.get('/api/projects/{project_id}/execution-history/{execution_id}')
def execution_history_detail(project_id: str, execution_id: str):
    if not get_project(project_id): raise HTTPException(404, 'Project not found')
    entry = execution_history.get_execution(project_id, execution_id)
    if not entry: raise HTTPException(404, 'Execution is no longer in history')
    return JSONResponse(entry, headers={'Cache-Control': 'no-store'})


def _explain_mypyunit(project, case, observation, missing_mocks):
    """What the developer needs to correct a failed case: the reason, the actual output and missing mocks."""
    explain = {}
    if observation['blocked']:
        explain['missingMocks'] = missing_mocks(project, case, observation)
    elif observation['status'] == 'failed':
        entries = [str(entry.get('message') or '') for entry in observation['logs']
                   if isinstance(entry, dict) and entry.get('level') == 'ERROR']
        reason = (observation.get('failure') or {}).get('message') or next(
            (text for text in reversed(entries) if not text.startswith('Job failed')), '')
        if reason:
            explain['reason'] = reason[:2000]
    elif observation['status'] == 'completed':
        try:
            if len(json.dumps(observation['output'], allow_nan=False)) <= 64 * 1024:
                explain['actual'] = observation['output']
        except (TypeError, ValueError):
            pass
    return explain


@app.post('/api/projects/{project_id}/mypyunit')
async def run_mypyunit(project_id: str, payload: dict):
    from time import perf_counter

    from .mypyunit import activity_names, check_case, missing_mocks, run_case, validate_suite

    project = await asyncio.to_thread(get_project, project_id)
    if not project:
        raise HTTPException(404, 'Project not found')
    environment = payload.get('environment', project.active_environment)
    if isinstance(environment, str):
        require_studio_environment(environment)
    if not isinstance(environment, str) or environment not in project.properties:
        raise HTTPException(400, 'Select an environment in this project')
    validate_only = payload.get('validateOnly', False)
    if type(validate_only) is not bool:
        raise HTTPException(400, 'validateOnly must be a boolean')
    try:
        if len(json.dumps(payload, allow_nan=False).encode()) > 1024 * 1024:
            raise ValueError('MYPYUnit request exceeds 1 MiB')
        cases = await asyncio.to_thread(validate_suite, project, payload.get('suite'))
        if not validate_only:
            properties = _environment_values(project, environment)
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    results = []
    modes = payload.get('modes', ['Run', 'Debug'])
    selected = payload.get('caseNumbers', list(range(1, len(cases) + 1)))
    if (not isinstance(modes, list) or not modes or len(modes) > 2
            or any(mode not in ('Run', 'Debug') for mode in modes) or len(set(modes)) != len(modes)):
        raise HTTPException(400, 'Choose Run, Debug, or both')
    if (not isinstance(selected, list) or not selected or len(selected) > len(cases)
            or any(type(index) is not int or not 1 <= index <= len(cases) for index in selected)
            or len(set(selected)) != len(selected)):
        raise HTTPException(400, 'Choose valid, unique case numbers')
    if validate_only:
        return {'passed': True, 'complete': True, 'planned': len(selected) * len(modes),
                'validatedCases': len(cases), 'results': []}
    complete, names = True, activity_names(project)
    try:
        async with asyncio.timeout(60):
            for index in sorted(selected):
                case = cases[index - 1]
                for mode in modes:
                    started = perf_counter()
                    limit = min(case.get('timeoutSeconds', 5), 30)
                    explain = {}
                    try:
                        observation = await run_case(project, case, environment, properties, mode, limit)
                        result = check_case(case, observation, names)
                        if not result['passed']:
                            explain = _explain_mypyunit(project, case, observation, missing_mocks)
                    except TimeoutError:
                        result = {'status': 'timeout', 'passed': False, 'errors': [f'Case timed out after {limit} seconds'], 'coverage': []}
                    except Exception as exc:  # noqa: BLE001 - one broken case must not hide the results of the others
                        result = {'status': 'error', 'passed': False, 'coverage': [],
                                  'errors': [f'Case could not execute: {str(exc)[:500] or type(exc).__name__}']}
                    # A passed case reports its outcome and coverage only, without payloads or logs.
                    results.append({'case': index, 'name': case.get('name', ''), 'mode': mode,
                                    'status': result['status'], 'durationMs': round((perf_counter() - started) * 1000, 2),
                                    'passed': result['passed'],
                                    'trace': result.get('trace', []),
                                    'errors': result['errors'], 'coverage': result['coverage'], 'order': result.get('order', []),
                                    **explain})
    except TimeoutError:
        complete = False
    return {'passed': complete and all(row['passed'] for row in results),
            'complete': complete, 'planned': len(selected) * len(modes), 'results': results}


@_execution_endpoint(app.post('/api/projects/{project_id}/run'))
async def run(project_id: str, http_request: Request, request: SubtaskRunRequest | RunRequest):
    key = _execution_key(project_id)
    if key == project_id and _batch_active(project_id):
        raise HTTPException(409, 'Stop the current execution batch before starting another task.')
    item = await asyncio.to_thread(get_project, project_id)
    if not item: raise HTTPException(404, 'Project not found')
    require_studio_environment(request.environment)
    return await _run_loaded(item, http_request, request)


async def _run_loaded(item: Project, http_request: Request, request: SubtaskRunRequest | RunRequest):
    project_id = item.id
    key = _execution_key(project_id)
    if key == project_id and _batch_active(project_id):
        raise HTTPException(409, 'Stop the current execution batch before starting another task.')
    require_library_bindings(item, request.environment, request.task_id or item.active_task_id)
    require_configured_transports(item, request.task_id or item.active_task_id, request.environment)
    resources = {resource.id: resource for resource in item.resources}
    selected = item.properties.get(request.environment, [])
    properties = {prop.key: prop.value for prop in selected}
    task_id = request.task_id or item.active_task_id
    task = next((task for task in item.tasks if task.id == task_id), None)
    if not task: raise HTTPException(404, 'Task not found')
    initial_input = request.input
    if request.test_subtask:
        from .subtask_testing import subtask_input, subtask_start
        from lxml.etree import Error as XmlError
        try:
            event = subtask_start(task)
            validation = await asyncio.to_thread(subtask_input, item, task, event, request.input, input_format=request.input_format)
            if validation['errors']:
                raise ValueError('Start input validation failed: ' + ' · '.join(validation['errors']))
            initial_input = validation.get('input', request.input)
        except (ValueError, XmlError, MinaFault) as error:
            raise HTTPException(422, str(error)) from None
        running = active_runs.get(project_id)
        if key == project_id and ((running and not running.done()) or _single_debug_active(project_id)):
            raise HTTPException(409, 'Stop the current project execution before testing a Subtask.')
    else:
        if task.kind != 'starter': raise HTTPException(400, 'Sub Tasks are invoked by a Call Sub Task activity; run a Starter Task')
        running = active_runs.get(key)
        if running is not None and not running.done():
            # A second Run would replace the tracked task and orphan this one,
            # which Stop could then no longer reach.
            raise HTTPException(409, 'This project is already running. Stop it before starting another Run.')
        if key == project_id and _single_debug_active(project_id):
            # Studio shows one execution per project: a Run replaces a debug
            # session left open, as a new debug session does, so the old job
            # cannot keep its transactions and deliveries.
            for session_id, state in list(debugger.sessions.items()):
                if (state['project'].id == project_id and not state.get('_retainForBatch') and not state.get('stopRequested')
                        and state['status'] not in terminal_execution_states):
                    await _stop_debug_session(session_id, release_listener=bool(state.get('listenerMode')))
        events = effective_event_activities(task.activities, task.transitions)
        if len(events) != 1: raise HTTPException(400, f'Starter Task requires exactly one event activity; found {len(events)}')
        event = events[0]
    diagnostics = _startup_diagnostics(item, task, resources, properties, request.environment, 'SUBTASK TEST' if request.test_subtask else 'RUN')
    endpoints = [] if request.test_subtask else [endpoint for member,_ in _http_listener_members(item,task,event) for endpoint in _listener_endpoints(item, member, request.environment, str(http_request.base_url).rstrip('/'))]
    if endpoints:
        try:await _start_http_listener(item,task,event,request.environment)
        except Exception as error:raise HTTPException(400,f'HTTP listener startup failed: {error}')
        lifecycle = diagnostics + _lifecycle_logs(item, endpoints)
        _publish_runtime_state(project_id, status='listening', logs=lifecycle, endpoints=endpoints, environment=request.environment, clear_outputs=True)
        await _write_runtime_logs(item, request.environment, lifecycle)
        return {'status': 'listening', 'output': {}, 'logs': lifecycle,
                'activity_outputs': {}, 'task_outputs': {}, 'endpoints': endpoints, 'executions': []}
    if _is_continuous_event(event):
        subscriptions = [_event_subscription(item, task, event, request.environment)]
        lifecycle = diagnostics + _lifecycle_logs(item, subscriptions)
        append_project_logs(project_id, item.name, lifecycle, _project_log_directory(item, request.environment))
        _publish_runtime_state(project_id, status='listening', logs=lifecycle, endpoints=subscriptions, environment=request.environment, clear_outputs=True)
        _start_continuous_listener(item, task, event, request.environment)
        return {'status': 'listening', 'output': {}, 'logs': lifecycle,
                'activity_outputs': {}, 'task_outputs': {}, 'endpoints': subscriptions, 'executions': []}
    current_run = asyncio.current_task()
    if current_run: active_runs[key] = current_run
    _publish_runtime_state(project_id, status='running', logs=[], endpoints=[], environment=request.environment, clear_outputs=True)
    replay = execution_history.replay_input(request.input, enabled=request.retain_history_input,
                                            testSubtask=request.test_subtask, inputFormat=getattr(request, 'input_format', 'json'),
                                            taskProperties=request.task_properties)
    execution_capture = {}
    try:
        result = await runtime.run(task, initial_input, resources, properties,
                                   entry_activity_id=event.id if request.test_subtask else None,
                                   task_properties=request.task_properties,
                                   project=item, environment=request.environment, execution_capture=execution_capture)
    except asyncio.CancelledError:
        now = log_timestamp()
        logs = list(runtime_states.get(key, {}).get('logs', [])) + [{'time': now, 'level': 'INFO', 'kind': 'lifecycle', 'message': f'Application {item.name} stopped by user', 'endedAt': now}]
        state = _publish_runtime_state(project_id, status='stopped', logs=logs[-500:], endpoints=[])
        await _record_execution(execution_history.save_stopped_run, item, task, request.environment, execution_capture, replay,
                                retain_outputs=request.retain_history_input)
        return {'status': 'stopped', 'output': {}, 'logs': state['logs'], 'activity_outputs': state['activityOutputs'], 'task_outputs': state['taskOutputs'], 'endpoints': []}
    finally:
        if active_runs.get(key) is current_run: active_runs.pop(key, None)
    payload = result.model_dump()
    payload['logs'] = _lifecycle_logs(item, []) + payload.get('logs', [])
    payload['endpoints'] = []
    # Commit state before yielding to log I/O. A later Run or Stop may
    # take ownership of this key while the previous log write is pending.
    _publish_runtime_state(project_id, status=result.status, logs=payload['logs'], endpoints=[], result=result, environment=request.environment)
    await _write_runtime_logs(item, request.environment, payload['logs'])
    await _record_execution(execution_history.save_run, item, task, request.environment, result, replay,
                            retain_outputs=request.retain_history_input)
    return payload

@app.post('/api/projects/{project_id}/stop')
async def stop_project(project_id: str):
    # A damaged or disconnected workspace must not strand a running listener.
    running = project_id in active_runs or _batch_active(project_id) or _single_debug_active(project_id)
    try:
        item = get_project(project_id)
    except (WorkspaceReadError, PasswordProtectionError, OSError):
        if not running:
            raise
        item = None
    if not item and not running:
        raise HTTPException(404, 'Project not found')
    runtime.shared_variables.clear_application(project_id)
    batch = execution_batches.get(project_id)
    if batch and _batch_active(project_id):
        batch['stopping'] = True
        await asyncio.gather(*(_cancel_and_wait(row['launch']) for row in batch['tasks'].values()))
    # A project may own both a debugger driver task and a continuous listener.
    # Stop all matching sessions first; the operation is deliberately
    # idempotent because Studio also sends the project-level stop request.
    sessions = [session_id for session_id, state in debugger.sessions.items() if getattr(state.get('project'), 'id', None) == project_id and state.get('status') not in ('stopping', 'stopped', 'completed', 'failed')]
    await asyncio.gather(*(_stop_debug_session(session_id) for session_id in sessions))
    active = active_runs.pop(project_id, None)
    if active and not active.done(): active.cancel()
    if batch and batch.get('stopping'):
        listeners = [active_runs.pop(row['key'], None) for row in batch['tasks'].values()]
        await asyncio.gather(*(_cancel_and_wait(listener) for listener in listeners))
        for row in batch['tasks'].values():
            if row['status'] not in terminal_execution_states:
                row['status'] = 'stopped'
    # Release application-scoped persistent EMS/JMS senders, including a send
    # blocked in its Java worker. Debug session scopes are closed separately.
    await asyncio.to_thread(runtime.close_application_senders, project_id)
    await _cancel_and_wait(active)
    previous = runtime_states.get(project_id, {})
    environment = str(previous.get('environment') or (item and item.active_environment) or 'local')
    now = log_timestamp()
    logs = list(previous.get('logs', []))
    message = f'Application {item.name if item else project_id} stopped by user'
    if not logs or logs[-1].get('message') != message:
        stopped_entry = {'time': now, 'level': 'INFO', 'kind': 'lifecycle', 'message': message, 'endedAt': now}
        logs.append(stopped_entry)
        if item:
            append_project_logs(project_id, item.name, [stopped_entry], _project_log_directory(item, environment))
    state = _publish_runtime_state(project_id, status='stopped', logs=logs[-500:], endpoints=[], environment=environment)
    if batch:
        batch['stopping'] = False
    return state

def _schema_members(schemas):
    # Preserve existing paths for unique names. When two packages define
    # the same leaf, qualify both before writing to either ZIP or dict.
    from collections import Counter
    counts = Counter(schema.name.casefold() for schema in schemas)
    seen = set()
    for schema in schemas:
        name = schema.name
        if counts[name.casefold()] > 1:
            name = f'{schema.package_path}/{name}'
        _check_package_path(name)
        if name.casefold() in seen:
            raise HTTPException(400, f'Ambiguous schema file {name}. Use distinct names or packages.')
        seen.add(name.casefold())
        yield name, schema


@app.get('/api/projects/{project_id}/export')
def export_project(project_id: str):
    item = get_project(project_id, reveal_passwords=False)
    if not item: raise HTTPException(404, 'Project not found')
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('manifest.json', json.dumps({'format':'mina-project','version':2,'projectId':item.id,'name':item.name,'features':{'groups':'runtime-v1'}}, indent=2))
        archive.writestr('project.json', json.dumps(libraries.studio_project(item, workspace=True), indent=2))
        for task in item.tasks:
            if not task.library_origin: archive.writestr(f'tasks/{task.id}.json', task.model_dump_json(indent=2))
        for resource in item.resources:
            if not resource.library_origin: archive.writestr(f'resources/{resource.type}/{resource.id}.json', resource.model_dump_json(indent=2))
        for path, schema in _schema_members([s for s in item.schemas if not s.library_origin]):
            archive.writestr(f'schemas/{path}', schema.content)
        # Readable copies of the Tests folder; project.json has the suites that an import reads.
        for number, (name, suite) in enumerate(item.test_suites.items(), 1):
            archive.writestr(f"tests/{number:02d}-{re.sub(r'[^A-Za-z0-9_-]+', '-', name).strip('-')[:60] or 'suite'}.test.json", json.dumps({'name': name, 'suite': suite}, indent=2))
        for file in (own for own in item.files if not own.library_origin):
            archive.writestr(f'resources/{file.folder}/{file.name}', base64.b64decode(file.content))
        for environment, values in item.properties.items(): archive.writestr(f'environments/{environment}.json', json.dumps([value.model_dump() for value in values], indent=2))
        archive.writestr('packaging.json', json.dumps(item.packaging, indent=2))
        _check_archive_paths(archive.namelist())
    stream.seek(0)
    filename = re.sub(r'[^A-Za-z0-9_.-]+','-',item.name).strip('-') or item.id
    return StreamingResponse(stream, media_type='application/zip', headers={'Content-Disposition':f'attachment; filename="{filename}.mpackage"'})

DEPLOYMENT_ARTIFACTS = {
    'cloud': {'dockerfile', 'configmap', 'secret', 'deployment', 'service', 'hpa', 'package'},
    'on-prem': {'application', 'environment', 'administrator', 'systemd', 'install', 'readme'},
}

def python_source_files(project_payload: dict) -> dict[str, bytes]:
    """Generate readable workflow Python using the packaged Mina DSL.

    Keys are written exactly as saved (``resourceId`` stays ``resourceId``) so
    the generated modules rebuild the same project model. A dict whose keys are
    not all plain ASCII identifiers is written as ``options((key, value), ...)``.
    """
    import keyword
    header = '# Generated by MINA Studio. Changes are overwritten on export.\n\n'
    def plain(key: object) -> bool:
        # Non-ASCII identifiers are NFKC-normalized by Python, so they are not literal.
        return (isinstance(key, str) and key.isascii() and key.isidentifier()
                and not keyword.iskeyword(key) and key != '__debug__')
    def expression(value: object, indent: int = 0) -> str:
        if isinstance(value, str) and value.startswith('${') and value.endswith('}'):
            return f'ref({value[2:-1]!r})'
        if isinstance(value, dict):
            if not value: return 'options()'
            pad = ' ' * indent; inner = ' ' * (indent + 4)
            # Positional pairs cannot follow keywords; use pairs for every key to keep the order.
            keywords = all(plain(key) for key in value)
            parts = [f'{inner}{key}={expression(child, indent + 4)},' if keywords else f'{inner}({key!r}, {expression(child, indent + 4)}),' for key, child in value.items()]
            return 'options(\n' + '\n'.join(parts) + '\n' + pad + ')'
        if isinstance(value, list): return '[' + ', '.join(expression(item, indent) for item in value) + ']'
        return repr(value)
    def named(values: dict, indent: int = 8) -> str:
        return ''.join(f"{' ' * indent}{key}={expression(value, indent)},\n" if plain(key) else
                       f"{' ' * indent}**{{{key!r}: {expression(value, indent)}}},\n" for key, value in values.items())
    dsl = '''"""Small runtime DSL used by generated MINA Python applications."""
from app.models import Activity, CustomFunction, EnvironmentProperty, GroupDefinition, Project, SchemaAsset, SharedResource, TaskDefinition, Transition


def options(*pairs, **values):
    result = dict(pairs); result.update(values); return result

def ref(path): return '${' + str(path) + '}'
def point(x=100, y=100): return {'x': x, 'y': y}

class ActivityRef:
    def __init__(self, task, activity): self.task, self.activity = task, activity
    @property
    def id(self): return self.activity.id
    def on_success(self, target, **fields):
        self.task._transition(self, target, 'success', **fields); return target
    def when(self, condition, target, **fields):
        self.task._transition(self, target, 'success_condition', condition=condition, **fields); return target
    def otherwise(self, target, **fields):
        self.task._transition(self, target, 'success_no_match', **fields); return target
    def on_error(self, target, **fields):
        self.task._transition(self, target, 'error', **fields); return target

class ActivityFamily:
    def __init__(self, task, kind): self.task, self.kind = task, kind
    def __getattr__(self, operation):
        return lambda **values: self.task._activity(self.kind, operation, **values)

class Task:
    def __init__(self, id, name, **fields):
        self.id, self.name, self.fields = id, name, fields
        self.activities, self.transitions, self.groups = [], [], []
    def __getattr__(self, kind):
        if kind.startswith('_'): raise AttributeError(kind)
        return ActivityFamily(self, kind)
    def _activity(self, kind, operation, *, id, name, position=None, config=None):
        config = dict(config or {})
        if operation != 'default': config = {'operation': operation, **config}
        activity = Activity(id=id, type=kind, name=name, position=position or point(), config=config)
        self.activities.append(activity); return ActivityRef(self, activity)
    def _transition(self, source, target, kind, **fields):
        fields.setdefault('id', f'{source.id}-to-{target.id}-{len(self.transitions)+1}')
        self.transitions.append(Transition(source=source.id, target=target.id, type=kind, **fields))
    def group(self, **values):
        self.groups.append(GroupDefinition(**values))
    def build(self): return TaskDefinition(id=self.id, name=self.name, activities=self.activities, transitions=self.transitions, groups=self.groups, **self.fields)

def resource(kind, *, id, name, config=None, **fields): return SharedResource(id=id, type=kind, name=name, config=config or {}, **fields)
def schema(**fields): return SchemaAsset(**fields)
def function(**fields): return CustomFunction(**fields)
def profile(name, *values):
    return name, [EnvironmentProperty(**value) for value in values]
def project(*, resources, schemas, tasks, profiles, custom_functions=None, **values): return Project(resources=resources, schemas=schemas, tasks=tasks, properties=dict(profiles), custom_functions=custom_functions or [], **values)
'''
    files: dict[str, bytes] = {
        'application/python/__init__.py': b'"""Generated MINA Python application."""\n',
        'application/python/mina_dsl.py': dsl.encode('utf-8'),
        'application/python/tasks/__init__.py': b'"""Generated executable task modules."""\n',
        'application/python/README.md': b'''# MINA Python archive

This archive contains generated workflow Python. Tasks use named activity calls
such as `task.sap.idoc_listener(...)` and transitions such as
`listener.on_success(parser)`. The included `mina_dsl.py` converts this
readable source into the MINA runtime model at startup.
''',
    }
    task_imports: list[str] = []; task_builders: list[str] = []
    for index, task in enumerate(project_payload.get('tasks', [])):
        # Longer names give files that Windows and most file systems cannot unpack; the index keeps them unique.
        module_name = f'task_{index}_{re.sub(r"[^A-Za-z0-9_]+", "_", str(task.get("id") or "task")).strip("_")[:64] or "task"}'
        builder_name = f'build_task_{index}'
        task_imports.append(f'from .tasks.{module_name} import build_task as {builder_name}')
        task_builders.append(f'        {builder_name}(),')
        activity_variables: dict[str, str] = {}; used: set[str] = set(); body: list[str] = []
        for position, activity in enumerate(task.get('activities', [])):
            # ASCII "step_" names cannot be keywords, start with a digit, or shadow `task`.
            base = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', str(activity.get('name') or activity.get('id') or position)).lower()
            variable = 'step_' + (re.sub(r'[^a-z0-9_]+', '_', base).strip('_') or str(position))
            while variable in used: variable += '_next'
            used.add(variable); activity_variables[str(activity.get('id'))] = variable
            config = dict(activity.get('config') or {})
            operation = config.pop('operation') if 'operation' in config else 'default'
            if not plain(operation) or operation == 'default' or operation.startswith('_'):
                if 'operation' in (activity.get('config') or {}): config = {'operation': operation, **config}
                operation = 'default'
            values = {'id': activity.get('id'), 'name': activity.get('name'), 'position': activity.get('position', {}), 'config': config}
            body.append(f'    {variable} = task.{activity.get("type")}.{operation}(\n{named(values)}    )\n')
        for transition in task.get('transitions', []):
            source, target = activity_variables.get(str(transition.get('source'))), activity_variables.get(str(transition.get('target')))
            if not source or not target: continue
            kind = transition.get('type') or 'success'
            extra = {key: value for key, value in transition.items()
                     if key not in {'source', 'target', 'type', 'condition'} and value not in (None, '')}
            arguments = ''.join(f', {key}={expression(value, 4)}' for key, value in extra.items())
            if kind == 'success_condition': body.append(f'    {source}.when({expression(transition.get("condition") or "")}, {target}{arguments})\n')
            else:
                if transition.get('condition'): arguments += f', condition={expression(transition["condition"])}'
                method = {'success_no_match': 'otherwise', 'error': 'on_error'}.get(kind, 'on_success')
                body.append(f'    {source}.{method}({target}{arguments})\n')
        for group in task.get('groups', []): body.append(f'    task.group(\n{named(group)}    )\n')
        fields = {key: value for key, value in task.items() if key not in {'activities', 'transitions', 'groups'}}
        files[f'application/python/tasks/{module_name}.py'] = (header +
            'from ..mina_dsl import Task, options, point, ref\n\n\n'
            'def build_task():\n'
            '    task = Task(\n' + named(fields) + '    )\n' + ''.join(body) + '    return task.build()\n').encode('utf-8')
    resources = ''.join(f"        resource({resource.get('type')!r},\n{named({key: value for key, value in resource.items() if key != 'type'}, 12)}        ),\n" for resource in project_payload.get('resources', []))
    files['application/python/resources.py'] = (header + 'from .mina_dsl import options, ref, resource\n\n\ndef build_resources():\n    return [\n' + resources + '    ]\n').encode('utf-8')
    schemas = ''.join(f"        schema(\n{named(schema_value, 12)}        ),\n" for schema_value in project_payload.get('schemas', []))
    files['application/python/schemas.py'] = (header + 'from .mina_dsl import options, ref, schema\n\n\ndef build_schemas():\n    return [\n' + schemas + '    ]\n').encode('utf-8')
    project_fields = {key: value for key, value in project_payload.items() if key not in {'resources', 'schemas', 'tasks', 'custom_functions', 'properties'}}
    functions = ''.join(f"        function(\n{named(function_value, 12)}        ),\n" for function_value in project_payload.get('custom_functions', []))
    profiles = ''.join(f"        profile({environment!r},\n" + ''.join(f"            options(\n{named(value, 16)}            ),\n" for value in values) + '        ),\n' for environment, values in project_payload.get('properties', {}).items())
    files['application/python/project.py'] = (header +
        'from .mina_dsl import function, options, profile, project, ref\nfrom .resources import build_resources\nfrom .schemas import build_schemas\n' + '\n'.join(task_imports) + '\n\n\n'
        'def build_project():\n    return project(\n' + named(project_fields) +
        '        resources=build_resources(),\n        schemas=build_schemas(),\n        tasks=[\n' + '\n'.join(task_builders) + '\n        ],\n        profiles=[\n' + profiles + '        ],\n        custom_functions=[\n' + functions + '        ],\n    )\n').encode('utf-8')
    return files

def packaging_task_ids(item: Project, starter_ids: list[str] | None,
                       environments: list[str] | None) -> tuple[list[str], list[str]]:
    for label, assets in (('task', item.tasks), ('connection', item.resources), ('schema', item.schemas)):
        if len({asset.id.casefold() for asset in assets}) != len(assets):
            raise HTTPException(400, f'Duplicate {label} ID in the project. Choose unique IDs before packaging.')
    tasks = {task.id: task for task in item.tasks}
    profiles = [{entry.key: entry.value for entry in item.properties.get(name, [])}
                for name in (environments or [item.active_environment])]
    available_roots = [task.id for task in item.tasks if task.kind == 'starter']
    roots = list(dict.fromkeys(starter_ids or available_roots))
    if not roots: raise HTTPException(400, 'The project has no Starter Tasks to package')
    invalid = [task_id for task_id in roots if task_id not in tasks or tasks[task_id].kind != 'starter']
    if invalid: raise HTTPException(400, f'Packaging roots must be Starter Tasks: {", ".join(invalid)}')
    included: list[str] = []
    visiting: set[str] = set()
    # Preserve depth-first order without consuming a Python frame per call.
    pending = list(reversed(roots))
    while pending:
        task_id = pending.pop()
        if task_id in visiting:
            continue
        visiting.add(task_id)
        included.append(task_id)
        children = []
        for activity in tasks[task_id].activities:
            tools = mcp_tool_tasks(activity)
            if activity.type != 'call_task' and not tools: continue
            configured = str(activity.config.get('taskId') or '').strip()
            dynamic = str(activity.config.get('dynamicTaskId') or '').strip()
            candidates = tools or ([configured] if configured else [])
            if match := libraries.PROPERTY.fullmatch(dynamic):
                candidates.extend(str(profile[match[1]]).strip() for profile in profiles if profile.get(match[1]))
                if not configured and any(not str(profile.get(match[1]) or '').strip() for profile in profiles):
                    raise HTTPException(400, f'{tasks[task_id].name} / {activity.name} requires a value for {match[1]} in each selected environment.')
            elif dynamic and '${' not in dynamic:
                candidates.append(dynamic)
            if not candidates:
                raise HTTPException(400, f'{tasks[task_id].name} / {activity.name} needs a fixed Sub Task or a project property with a target in each selected environment.')
            for reference in dict.fromkeys(candidates):
                target = find_subtask(item.tasks, reference, caller_id=task_id, by_id=tasks)
                if not target:
                    raise HTTPException(400, f'{tasks[task_id].name} / {activity.name} references missing or private Sub Task {reference!r}.')
                children.append(target.id)
        pending.extend(reversed(children))
    return roots, included


def packaging_task_closure(item: Project, starter_ids: list[str] | None = None,
                           environments: list[str] | None = None) -> tuple[Project, list[str], list[str]]:
    """Select package roots and preserve fixed and profile-bound subtask dependencies."""
    roots, included = packaging_task_ids(item, starter_ids, environments)
    # Filter before copying. The legacy process view must describe the
    # packaged entry point, even if a different task is open in Studio.
    by_id = {task.id: task for task in item.tasks}
    selected = item.model_copy(update={
        'tasks': [by_id[key] for key in included], 'process': None, 'active_task_id': roots[0],
    }).model_copy(deep=True)
    entry = selected.tasks[0]
    selected.process = ProcessDefinition(id=entry.id, name=entry.name, activities=entry.activities,
                                         transitions=entry.transitions, groups=entry.groups)
    selected.packaging = {**selected.packaging, 'starterTaskIds': roots, 'includedTaskIds': included}
    return selected, roots, included

PACKAGE_SECRET_NAME = re.compile(r'password|passwd|secret|token|private.?key|credential|service.?account|api.?key$|access.?key$', re.I)
_AUTH_HEADER = re.compile(r'(?:proxy-)?authorization|(?:x[-_])?api[-_]?key|x-auth-token', re.I)
_PROPERTY_REFERENCE = re.compile(r'\$\{(?:properties|connections)\.[^{}]+\}')
_AUTH_SCHEME_LITERAL = re.compile(
    r'\s*(?:(?:Bearer|Basic|Digest|Token|ApiKey|Key|Negotiate|OAuth|SharedAccessSignature|SSWS)\s*)?', re.I)
_QUOTED_LITERAL = re.compile(r'"((?:[^"\\]|\\.)*)"' + r"|'((?:[^'\\]|\\.)*)'")


def _composed_credential_mapping(expression: str, runtime_reference: re.Pattern) -> bool:
    """A mapping such as ``concat("Bearer ", ${activities.Login.output.token})``
    builds a credential at run time from references. It carries no secret, so
    packaging must keep it: blanking it sent requests without credentials
    (and the Python engine export refused the project)."""
    if not (runtime_reference.search(expression) or _PROPERTY_REFERENCE.search(expression)):
        return False
    if any(not _AUTH_SCHEME_LITERAL.fullmatch(double or single)
           for double, single in _QUOTED_LITERAL.findall(expression)):
        return False
    rest = _PROPERTY_REFERENCE.sub('', runtime_reference.sub('', _QUOTED_LITERAL.sub('', expression)))
    # Only function calls, separators and whitespace may remain: no bare value.
    return re.fullmatch(r'(?:\s|[(),+]|[A-Za-z_]\w*\s*\()*', rest) is not None


def _credential_field(record, key):
    """Recognize both header dictionaries and repeated name/value header rows."""
    if _AUTH_HEADER.fullmatch(key.strip()) or key.lower() in ('accesskey', 'access_key', 'oauthcodeverifier', 'oauthauthorizationcode'):
        return True
    if key.lower() not in ('value', 'headervalue'):
        return False
    header = record.get('headerName', record.get('name'))
    return isinstance(header, str) and bool(_AUTH_HEADER.fullmatch(header.strip()))


def _check_package_path(name):
    # ZIP and TAR consumers run on both Windows and Linux.
    if any(part in ('', '.', '..') or part.endswith((' ', '.')) or
           re.search(r'[\\:\x00-\x1f]', part) for part in name.split('/')):
        raise HTTPException(400, 'Invalid deployment file path. Check schema names, IDs and environment names.')


def _check_archive_paths(names):
    try:
        validate_member_paths(names)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    for name in names:
        _check_package_path(name)


def _cloud_listener_ports(item: Project, environment: str) -> dict[int, str]:
    """Listener port to protocol of every HTTP and MLLP starter."""
    properties = _environment_values(item, environment)
    context = {'properties': properties, 'input': {}, 'last': {}, 'vars': {}, 'context': {}}
    ports = {}
    for task in item.tasks:
        if task.kind != 'starter':
            continue
        events = effective_event_activities(task.activities, task.transitions)
        mllp = bool(events) and events[0].config.get('operation') == 'mllp_receive'
        if not events or events[0].type not in ('http_listener', 'rest', 'soap') and not mllp:
            continue
        event = events[0]
        settings = {**_resolved_resource_config(item, event, properties), **runtime.resolve(event.config, context)}
        try:
            port = int(settings.get('port') or (2575 if mllp else 8080))
            if not 1 <= port <= 65535:
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, f'{task.name} / {event.name} has an invalid listener port in {environment}.') from None
        ports.setdefault(port, 'mllp' if mllp else 'http')
    return dict(sorted(ports.items(), key=lambda entry: entry[1] == 'mllp'))  # the primary port is HTTP when there is one


def deployment_property_profile(item: Project, environment: str) -> list[dict]:
    """Return only properties needed by the selected application package.

    References are discovered from the selected tasks and shared resources,
    then followed through property-to-property expressions. The runtime log
    directory is retained because the runtime consumes it outside activity
    configuration. Unreferenced connector defaults are intentionally omitted.
    """
    source = [value.model_dump() for value in item.properties[environment]]
    from .raw_python import property_keys, property_names
    by_key = {str(value.get('key')): value for value in source}
    task_models = [task.model_dump() for task in item.tasks]
    texts: set[str] = set()
    def collect_texts(value):
        if isinstance(value, dict):
            for child in value.values(): collect_texts(child)
        elif isinstance(value, list):
            for child in value: collect_texts(child)
        elif isinstance(value, str): texts.add(value.strip())
    collect_texts(task_models)
    # A connection can also be chosen by a property, per environment.
    collect_texts([value.get('value') for value in source])
    resources = [resource.model_dump() for resource in item.resources if resource.id in texts]
    referenced = property_keys(*property_names([task_models, resources, [function.model_dump() for function in item.custom_functions]]), by_key)
    if 'runtime.logDirectory' in by_key:
        referenced.add('runtime.logDirectory')
    # Follow a property whose value refers to another property.
    pending = list(referenced)
    while pending:
        for alias in property_keys(*property_names(by_key[pending.pop()].get('value')), by_key):
            if alias not in referenced:
                referenced.add(alias); pending.append(alias)
    # Keep every value the user actually configured, even when a dynamic
    # expression prevents static reference discovery. Empty connector
    # placeholders remain excluded unless they are referenced explicitly.
    return [
        value for value in source
        if value.get('key') in referenced or value.get('value') not in (None, '')
    ]

def deployment_package_files(item: Project, target: str, environment: str, artifacts: set[str] | None = None) -> dict[str, bytes]:
    if target not in {'on-prem', 'cloud'}:
        raise HTTPException(400, 'Target must be on-prem or cloud')
    if environment not in item.properties:
        raise HTTPException(400, f'Unknown environment: {environment}')
    require_library_bindings(item, environment)
    require_configured_transports(item)
    allowed_artifacts = DEPLOYMENT_ARTIFACTS[target]
    selected_artifacts = set(artifacts) if artifacts is not None else set(allowed_artifacts)
    unknown_artifacts = selected_artifacts - allowed_artifacts
    if unknown_artifacts:
        raise HTTPException(400, f'Unsupported {target} deployment artifacts: {", ".join(sorted(unknown_artifacts))}')
    listener_ports, port_kinds = [], []
    if target == 'cloud' and selected_artifacts & {'dockerfile', 'deployment', 'service'}:
        found = _cloud_listener_ports(item, environment)
        listener_ports, port_kinds = list(found), list(found.values())
    if target == 'cloud' and not listener_ports:
        selected_artifacts.discard('service')
    artifact = str(item.packaging.get('artifact_name') or item.id)
    version = str(item.packaging.get('version') or '1.0.0')
    properties = deployment_property_profile(item, environment)
    # Only configured secret values are deployment requirements. Environment
    # profiles contain many connector-specific password placeholders; marking
    # every placeholder as required makes the Control Plane reject otherwise
    # valid deployments with "required secrets are missing".
    # A secret kept in a plain-text property (crmApiToken, clientSecret …) is a
    # secret too: same rule as the AI delivery package. Its value leaves the
    # package and is supplied at deployment like a password property.
    from .ai_autonomy import _secret_setting

    def secret_property(value):
        if value.get('data_type') == 'password':
            return True
        return (value.get('data_type', 'string') == 'string' and isinstance(value.get('value'), str)
                and not _PROPERTY_REFERENCE.fullmatch(value['value'].strip())
                and _secret_setting({}, str(value.get('key', ''))))
    secret_keys = [
        value['key'] for value in properties
        if secret_property(value)
        and value.get('value') not in (None, '')
    ]
    for value in properties:
        if secret_property(value): value['value'] = ''
    sensitive = re.compile(r'(password|passwd|secret|token|private.?key|credential|service.?account)', re.I)
    runtime_reference = re.compile(r'\$\{(?:input|last|activities|vars|context|attributes)(?:[./][\w:-]+|\[(?:-?\d+|\*)\])*\}')

    def named_receipt(path, key, expression):
        """Allow an exact handle reference to an activity in the same task."""
        if key not in ('claimToken', 'leaseToken', 'settlementToken'):
            return False
        ref = re.fullmatch(r'\$\{([\w:-]+)\.' + key + r'\}', expression)
        scope = re.fullmatch(r'(?:tasks\[(\d+)\]|process)\.activities\[(\d+)\]\.config(?:\.inputMappings)?', path)
        if not ref or not scope:
            return False
        task = (sanitized_project['process'] if scope[1] is None
                else sanitized_project['tasks'][int(scope[1])])
        target = task['activities'][int(scope[2])]
        if (key, target['config'].get('operation')) not in (
            ('claimToken', 'message_receipt'), ('claimToken', 'as2_receipt'),
            ('leaseToken', 'cdc_ack'), ('settlementToken', 'dead_letter'),
        ):
            return False
        return any(a is not target and ref[1] in (a['id'], a['name']) for a in task['activities'])

    def scrub(value, path=''):
        if isinstance(value, dict):
            output = {}
            for key, child in value.items():
                child_path = f'{path}.{key}'.strip('.')
                location = str(key).lower().endswith(('url','file','path'))
                is_api_key_map = key == 'openApiApiKeySecrets' and isinstance(child, dict)
                # Receipt handles are supplied by preceding activities. Only a complete
                # runtime expression may cross this boundary, never a literal token.
                receipt_reference = (
                    (key, value.get('operation')) in (
                        ('claimToken', 'message_receipt'),
                        ('claimToken', 'as2_receipt'),
                        ('leaseToken', 'cdc_ack'),
                    )
                    and re.fullmatch(r'(?:tasks\[\d+\]|process)\.activities\[\d+\]\.config', path)
                )
                mapped_reference = (isinstance(child, str) and (key == 'settlementToken' or receipt_reference or '.inputMappings.' in child_path)
                                    and runtime_reference.fullmatch(child))
                if not mapped_reference and isinstance(child, str):
                    mapped_reference = named_receipt(path, key, child)
                # The function catalog can use its function name as an output
                # field. Only exempt reference-only calls, never inline values.
                if (path.endswith('.inputMappings') and str(key).split('.')[-1].lower() == 'tokenize'
                        and not sensitive.search(str(key).rpartition('.')[0]) and isinstance(child, str)
                        and re.fullmatch(r'tokenize\(\s*' + runtime_reference.pattern +
                                         r'\s*,\s*' + runtime_reference.pattern + r'\s*\)', child.strip(), re.I)):
                    mapped_reference = True
                if not mapped_reference and isinstance(child, str) and '.inputMappings.' in child_path:
                    mapped_reference = _composed_credential_mapping(child, runtime_reference)
                if mapped_reference:
                    output[key] = child
                    continue
                config_field = '.config.' in child_path
                credential = config_field and _credential_field(value, key)
                structured = (config_field and isinstance(child, (dict, list)) and
                              key.lower() in ('serviceaccountjson', 'serviceaccount', 'privatekeypem'))
                secret_field = (key in ('policyRedisUrl', 'redisUrl') or credential or
                                (sensitive.search(str(key)) and not location))
                if is_api_key_map or (structured and child) or (
                        secret_field and isinstance(child, (str, bytes))
                        and not _PROPERTY_REFERENCE.fullmatch(str(child))):
                    output[key] = ''
                    if child: secret_keys.append(child_path)
                else: output[key] = scrub(child, child_path)
            return output
        if isinstance(value, list): return [scrub(child, f'{path}[{index}]') for index, child in enumerate(value)]
        return value
    sanitized_project = item.model_dump(exclude={'test_suites'})
    sanitized_project.pop('libraries', None)
    packaged_files = {key: sanitized_project.pop(key) for key in ('files', 'file_folders') if key in sanitized_project}
    sanitized_project['properties'] = {environment: properties}
    sanitized_project = {**scrub(sanitized_project), **packaged_files}
    sanitized_project['properties'] = {environment: properties}
    sanitized_resources = [scrub(resource.model_dump(), f'resources.{resource.id}') for resource in item.resources]
    secret_keys = sorted(set(secret_keys))
    manifest = {
        'format': 'mina-deployment', 'formatVersion': 2,
        'applicationId': item.id, 'applicationName': item.name,
        'artifact': artifact, 'version': version, 'target': target,
        'environment': environment, 'runtime': 'mina-python',
        'secretKeys': secret_keys,
        'selectedArtifacts': sorted(selected_artifacts),
        'features': {'groups': 'runtime-v1'},
    }
    if item.libraries:
        manifest['libraries'] = [libraries.pin_info(pin) for pin in item.libraries]
    files: dict[str, bytes] = {
        'manifest.json': json.dumps(manifest, indent=2).encode(),
        'application/project.json': json.dumps(sanitized_project, indent=2).encode(),
        f'environments/{environment}.json': json.dumps(properties, indent=2).encode(),
        'deployment/secrets.required.json': json.dumps({'required': secret_keys}, indent=2).encode(),
    }
    for task, payload in zip(item.tasks, sanitized_project['tasks']):
        files[f'application/tasks/{task.id}.json'] = json.dumps(payload, indent=2).encode()
    for resource, payload in zip(item.resources, sanitized_resources): files[f'application/resources/{resource.type}/{resource.id}.json'] = json.dumps(payload, indent=2).encode()
    for path, schema in _schema_members(item.schemas):
        files[f'application/schemas/{path}'] = schema.content.encode()
    if str(item.packaging.get('sourceFormat') or '').lower() == 'python':
        manifest['runtime'] = 'mina-python-source'
        manifest['pythonSource'] = {'entrypoint': 'application/python/project.py', 'formatVersion': 1}
        files['manifest.json'] = json.dumps(manifest, indent=2).encode()
        files.update(python_source_files(sanitized_project))
    deployment_name = re.sub(r'[^a-z0-9-]+', '-', artifact.lower()).strip('-') or 'mina-app'
    if deployment_name[0].isdigit(): deployment_name = f'app-{deployment_name}'  # a Kubernetes Service name starts with a letter
    deployment_name = deployment_name[:63].strip('-')
    if target == 'cloud':
        # An image name is lower case and has no spaces; a tag has no '+'.
        image_tag = re.sub(r'[^A-Za-z0-9_.-]+', '-', version).strip('.-') or '1.0.0'
        image = str(item.packaging.get('image') or f'mina/{deployment_name}:{image_tag}')
        shutdown_seconds = max(1, int(item.packaging.get('gracefulShutdownSeconds') or 30))
        replicas = max(1, int(item.packaging.get('replicas') or 1))
        minimum_replicas = max(1, int(item.packaging.get('minimumReplicas') or replicas))
        maximum_replicas = max(minimum_replicas, int(item.packaging.get('maximumReplicas') or max(3, minimum_replicas)))
        cpu_target = min(100, max(1, int(item.packaging.get('cpuTargetPercent') or 70)))
        service_type = str(item.packaging.get('serviceType') or 'ClusterIP')
        port_names = [kind if index == port_kinds.index(kind) else f'{kind}-{index + 1}' for index, kind in enumerate(port_kinds)]
        service_ports = listener_ports.copy()
        if 'service' in selected_artifacts and item.packaging.get('containerPort'):
            try:
                primary = int(item.packaging['containerPort'])
                if not 1 <= primary <= 65535 or primary in service_ports[1:]:
                    raise ValueError
            except (TypeError, ValueError, OverflowError):
                raise HTTPException(400, 'Enter a valid primary Service port that differs from the other listener ports.') from None
            service_ports[0] = primary
        exposed = f'EXPOSE {" ".join(map(str, listener_ports))}\n' if listener_ports else ''
        pod_ports = '          ports:\n' + ''.join(
            f'            - name: {name}\n              containerPort: {port}\n'
            for name, port in zip(port_names, listener_ports)
        ) if listener_ports else ''
        public_properties = [value for value in properties if value.get('data_type') != 'password']
        config_data = '\n'.join(f'  {value["key"]}: {json.dumps(property_text(value.get("value")))}' for value in public_properties) or '  {}'
        secret_data = json.dumps(json.dumps(dict.fromkeys(secret_keys, '')))
        if 'dockerfile' in selected_artifacts:
            files['deployment/cloud/Dockerfile'] = (f'''ARG MINA_RUNTIME_IMAGE=mina-runtime:local
FROM ${{MINA_RUNTIME_IMAGE}}
LABEL org.opencontainers.image.title="{artifact}" org.opencontainers.image.version="{version}"
WORKDIR /opt/mina-app
COPY application ./application
COPY environments ./environments
COPY manifest.json ./
RUN python /opt/mina-runtime/run_container.py --check-package
{exposed}USER 10001
ENTRYPOINT ["python", "/opt/mina-runtime/run_container.py"]
''').encode()
        if 'configmap' in selected_artifacts:
            files['deployment/cloud/configmap.yaml'] = f'''apiVersion: v1
kind: ConfigMap
metadata:
  name: {deployment_name}-config
  labels:
    app.kubernetes.io/name: {deployment_name}
    app.kubernetes.io/version: {json.dumps(version)}
data:
{config_data}
'''.encode()
        if 'secret' in selected_artifacts:
            files['deployment/cloud/secret.yaml'] = f'''apiVersion: v1
kind: Secret
metadata:
  name: {deployment_name}-secrets
type: Opaque
stringData:
  secrets.json: {secret_data}
'''.encode()
        if 'deployment' in selected_artifacts:
            # Properties are injected only as MINA_PROP_<key>. The worker and the
            # Engine Python archive generated with this manifest both read that
            # prefix; an unprefixed copy would let a property named PATH,
            # PYTHONPATH or LD_PRELOAD replace the container's own variable.
            env_from = (f'          envFrom:\n            - prefix: MINA_PROP_\n              configMapRef:\n'
                        f'                name: {deployment_name}-config\n') if 'configmap' in selected_artifacts else ''
            secret_env = secret_mount = secret_volume = ''
            if 'secret' in selected_artifacts:
                secret_env = '            - name: MINA_SECRET_FILE\n              value: /run/mina/secrets.json\n'
                secret_mount = '          volumeMounts:\n            - name: mina-secrets\n              mountPath: /run/mina\n              readOnly: true\n'
                secret_volume = f'      volumes:\n        - name: mina-secrets\n          secret:\n            secretName: {deployment_name}-secrets\n'
            probes = f'''          readinessProbe:
            tcpSocket:
              port: {port_names[0]}
            initialDelaySeconds: 5
          livenessProbe:
            tcpSocket:
              port: {port_names[0]}
            initialDelaySeconds: 15
''' if listener_ports else ''
            files['deployment/cloud/deployment.yaml'] = f'''apiVersion: apps/v1
kind: Deployment
metadata:
  name: {deployment_name}
  labels:
    app.kubernetes.io/name: {deployment_name}
spec:
  replicas: {replicas}
  selector:
    matchLabels:
      app.kubernetes.io/name: {deployment_name}
  template:
    metadata:
      labels:
        app.kubernetes.io/name: {deployment_name}
    spec:
      # Longer than MINA_SHUTDOWN_GRACE_SECONDS, so the engine can finish its jobs before it is killed.
      terminationGracePeriodSeconds: {shutdown_seconds + 15}
      containers:
        - name: runtime
          image: {image}
          imagePullPolicy: IfNotPresent
{pod_ports}          env:
            - name: MINA_ENVIRONMENT
              value: {json.dumps(environment)}
            - name: MINA_APPLICATION_DIR
              value: /opt/mina-app/application
            - name: MINA_HTTP_HOST
              value: "0.0.0.0"
            - name: MINA_SHUTDOWN_GRACE_SECONDS
              value: "{shutdown_seconds}"
{secret_env}{env_from}{secret_mount}{probes}          resources:
            requests: {{cpu: 100m, memory: 256Mi}}
            limits: {{cpu: "1", memory: 1Gi}}
{secret_volume}
'''.encode()
        if 'service' in selected_artifacts:
            service_bindings = ''.join(f'    - name: {name}\n      port: {port}\n      targetPort: {name}\n'
                                       for name, port in zip(port_names, service_ports))
            files['deployment/cloud/service.yaml'] = f'''apiVersion: v1
kind: Service
metadata:
  name: {deployment_name}
spec:
  type: {service_type}
  selector:
    app.kubernetes.io/name: {deployment_name}
  ports:
{service_bindings}'''.encode()
        if 'hpa' in selected_artifacts:
            files['deployment/cloud/hpa.yaml'] = f'''apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: {deployment_name}
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: {deployment_name}
  minReplicas: {minimum_replicas}
  maxReplicas: {maximum_replicas}
  metrics:
    - type: Resource
      resource:
        name: cpu
        target:
          type: Utilization
          averageUtilization: {cpu_target}
'''.encode()
        if 'package' in selected_artifacts:
            resources = [f'{name}.yaml' for name in ('configmap', 'secret', 'deployment', 'service', 'hpa') if name in selected_artifacts]
            resource_lines = '\n'.join(f'  - {name}' for name in resources) or '  []'
            files['deployment/cloud/kustomization.yaml'] = f'''apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources:
{resource_lines}
commonLabels:
  app.kubernetes.io/managed-by: mina
'''.encode()
            files['deployment/cloud/package.json'] = json.dumps({'image': image, 'environment': environment, 'artifacts': sorted(selected_artifacts)}, indent=2).encode()
    else:
        instances = max(1, int(item.packaging.get('instances') or 1))
        start_on_boot = str(item.packaging.get('startOnBoot') or 'false').lower() in ('true', '1', 'yes', 'on')
        shutdown_seconds = max(1, int(item.packaging.get('gracefulShutdownSeconds') or 60))
        install_root = str(item.packaging.get('installRoot') or f'/opt/mina/apps/{artifact}')
        windows_install_root = str(item.packaging.get('windowsInstallRoot') or f'C:\\ProgramData\\MINA\\apps\\{artifact}')
        if 'application' in selected_artifacts:
            files['deployment/on-prem/application.json'] = json.dumps({
                'application': artifact, 'version': version, 'environment': environment,
                'engine': 'isolated', 'instances': instances, 'startOnBoot': start_on_boot,
                'gracefulShutdownSeconds': shutdown_seconds, 'secretProvider': 'administrator',
                'installRoot': install_root,
            }, indent=2).encode()
        if 'environment' in selected_artifacts:
            files['deployment/on-prem/environment.properties'] = ('\n'.join(f'{value["key"]}={property_text(value.get("value"))}' for value in properties if value.get('data_type') != 'password') + '\n').encode()
        if 'administrator' in selected_artifacts:
            files['deployment/on-prem/deploy.sh'] = f'''#!/usr/bin/env sh
set -eu
mina-admin deploy --application {artifact} --version {version} --environment {environment} --package "$1"
mina-admin scale --application {artifact} --instances {instances}
{'mina-admin start --application ' + artifact if start_on_boot else '# Start manually with: mina-admin start --application ' + artifact}
'''.encode()
            files['deployment/on-prem/deploy.ps1'] = f'''param([Parameter(Mandatory=$true)][string]$PackagePath)
$ErrorActionPreference = "Stop"
mina-admin deploy --application "{artifact}" --version "{version}" --environment "{environment}" --package $PackagePath
mina-admin scale --application "{artifact}" --instances {instances}
{'mina-admin start --application "' + artifact + '"' if start_on_boot else '# Start manually with: mina-admin start --application "' + artifact + '"'}
'''.encode()
        if 'systemd' in selected_artifacts:
            files[f'deployment/on-prem/{deployment_name}.service'] = f'''[Unit]
Description=MINA {artifact}
After=network-online.target
[Service]
Type=simple
User=mina
WorkingDirectory={install_root}
Environment=MINA_ENVIRONMENT={environment}
Environment=MINA_SHUTDOWN_GRACE_SECONDS={shutdown_seconds}
ExecStart=/usr/local/bin/mina-runtime --application {install_root}/application
TimeoutStopSec={shutdown_seconds + 15}
Restart=on-failure
[Install]
WantedBy=multi-user.target
'''.encode()
        if 'install' in selected_artifacts:
            files['deployment/on-prem/install.sh'] = f'''#!/usr/bin/env sh
set -eu
install -d -m 0750 "{install_root}"
cp -R application environments "{install_root}/"
echo "Install required secrets listed in deployment/secrets.required.json before starting."
'''.encode()
            files['deployment/on-prem/install.ps1'] = f'''param([string]$InstallRoot = "{windows_install_root.replace(chr(34), chr(34) * 2)}")
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force -Path $InstallRoot | Out-Null
Copy-Item -Recurse -Force application,environments -Destination $InstallRoot
Write-Host "Installed {artifact} {version} to $InstallRoot. Configure deployment/secrets.required.json values in Control Plane before starting."
'''.encode()
            files['deployment/on-prem/start.ps1'] = f'''param([string]$InstallRoot = "{windows_install_root.replace(chr(34), chr(34) * 2)}")
$env:MINA_ENVIRONMENT = "{environment}"
$env:MINA_SHUTDOWN_GRACE_SECONDS = "{shutdown_seconds}"
$env:MINA_APPLICATION_DIR = Join-Path $InstallRoot "application"
& mina-runtime --application $env:MINA_APPLICATION_DIR
'''.encode()
        if 'readme' in selected_artifacts:
            files['deployment/on-prem/README.txt'] = f'''MINA on-premises deployment
Application: {artifact}
Version: {version}
Environment: {environment}
Instances: {instances}
Install root: {install_root}

1. Supply values listed in deployment/secrets.required.json through Administrator.
2. Run install.sh, or import application.json through MINA Control Plane.
3. Run deploy.sh with this package path and start the application when ready.

Windows PowerShell:
1. Run: .\\install.ps1
2. Deploy through Control Plane, or run: .\\deploy.ps1 -PackagePath <archive-path>
3. For a standalone foreground runtime, run: .\\start.ps1
Windows install root: {windows_install_root}
'''.encode()
    return files

def multi_environment_package_files(item: Project, target: str, environments: list[str], artifacts: set[str] | None = None) -> dict[str, bytes]:
    """Build one immutable application with independently deployable environment profiles."""
    selected = list(dict.fromkeys(value.strip() for value in environments if value.strip()))
    if not selected: raise HTTPException(400, 'Select at least one packaging environment')
    unknown = [value for value in selected if value not in item.properties]
    if unknown: raise HTTPException(400, f'Unknown environments: {", ".join(unknown)}')
    if len(selected) == 1: return deployment_package_files(item, target, selected[0], artifacts)
    profiles = {environment: deployment_package_files(item, target, environment, artifacts) for environment in selected}
    first = profiles[selected[0]]
    files = {name: body for name, body in first.items() if not name.startswith('deployment/') and not name.startswith('environments/')}
    project_payload = json.loads(files['application/project.json'])
    project_payload['properties'] = {}
    required_by_environment: dict[str, list[str]] = {}
    docker_ports: set[int] = set()
    for environment, generated in profiles.items():
        properties = json.loads(generated[f'environments/{environment}.json'])
        project_payload['properties'][environment] = properties
        files[f'environments/{environment}.json'] = generated[f'environments/{environment}.json']
        required = json.loads(generated['deployment/secrets.required.json']).get('required', [])
        required_by_environment[environment] = required
        profile_root = f'deployment/{target}/profiles/{environment}'
        source_root = f'deployment/{target}/'
        for name, body in generated.items():
            if not name.startswith(source_root): continue
            relative = name[len(source_root):]
            if target == 'cloud' and relative == 'Dockerfile':
                files['deployment/cloud/Dockerfile'] = body
                match = re.search(rb'^EXPOSE ([0-9 ]+)\n', body, re.M)
                if match:
                    docker_ports.update(map(int, match[1].split()))
            else: files[f'{profile_root}/{relative}'] = body
        files[f'{profile_root}/secrets.required.json'] = json.dumps({'environment': environment, 'required': required}, indent=2).encode()
    if docker_ports:
        name = 'deployment/cloud/Dockerfile'
        recipe = re.sub(rb'^EXPOSE [0-9 ]+\n', b'', files[name], flags=re.M)
        exposed = ' '.join(map(str, sorted(docker_ports)))
        files[name] = recipe.replace(b'USER 10001\n', f'EXPOSE {exposed}\nUSER 10001\n'.encode(), 1)
    files['application/project.json'] = json.dumps(project_payload, indent=2).encode()
    files['deployment/secrets.required.json'] = json.dumps({'profiles': required_by_environment}, indent=2).encode()
    manifest = json.loads(files['manifest.json'])
    manifest.pop('environment', None); manifest['environments'] = selected; manifest['profileLayout'] = f'deployment/{target}/profiles/<environment>'
    manifest['secretKeysByEnvironment'] = required_by_environment
    files['manifest.json'] = json.dumps(manifest, indent=2).encode()
    return files

def build_deployment_archive(item: Project, target: str, environments: list[str], starter_ids: list[str] | None,
                             archive: str, artifacts: set[str] | None) -> tuple[bytes, str, str, dict]:
    """Build the exact archive used by both download and direct Control Plane deployment."""
    # Older bookmarks and CI clients converge before validation and packaging.
    if archive in ('python', 'python-direct'):
        archive = 'python-engine'
    if archive not in {'mpkg', 'ear', 'zip', 'tar.gz', 'python-engine'}:
        raise HTTPException(400, 'Archive must be mpkg, zip, ear, tar.gz, or python-engine')
    selected, root_tasks, included_tasks = packaging_task_closure(item, starter_ids, environments)
    selected.lookup_tables = {name: {env: rows for env, rows in layers.items()
                                     if env == '*' or env in environments}
                              for name, layers in selected.lookup_tables.items()}
    selected.packaging.pop('sourceFormat', None)
    python_export = archive == 'python-engine'
    if python_export:
        selected.packaging['format'] = archive
        for task in selected.tasks:
            jdbc_steps = {step.id for step in task.activities if step.type == 'jdbc'}
            parents = {group.id: group.parent_group_id for group in task.groups}
            jdbc_groups = set()
            for group in task.groups:
                if jdbc_steps.intersection(group.member_activity_ids):
                    current = group.id
                    while current and current not in jdbc_groups:
                        jdbc_groups.add(current)
                        current = parents.get(current)
            for group in task.groups:
                if group.type != 'transaction_jdbc' or group.config.get('resourceId'):
                    continue
                if group.id not in jdbc_groups:
                    raise HTTPException(400, f'{task.name}: JDBC transaction loop needs JDBC activities or a configured connection')
    if python_export and target in DEPLOYMENT_ARTIFACTS and artifacts:
        unknown = artifacts - DEPLOYMENT_ARTIFACTS[target]
        if unknown:
            raise HTTPException(400, f'Unsupported {target} deployment artifacts: {", ".join(sorted(unknown))}')
    files = multi_environment_package_files(selected, target, environments, set() if python_export else artifacts)
    manifest = json.loads(files['manifest.json'])
    manifest['starterTaskIds'], manifest['includedTaskIds'] = root_tasks, included_tasks
    if selected.lookup_tables:
        manifest['runtimeLookupTables'] = sorted(selected.lookup_tables)
        manifest['runtimeLookupVersion'] = 1
    if python_export:
        from .raw_python import engine_python_files, python_archive_requirements, python_archive_resource_ids, referenced_secret_keys
        # The standard package builder provides exactly the same secret
        # sanitization and selected profile closure.  Its JSON descriptors
        # are input to the compiler only; none enter the raw archive.
        project_payload = json.loads(files['application/project.json'])
        profile_values = project_payload['properties']
        manifest['runtime'] = 'python-async-standalone'
        mode = 'engine'
        dependency_checks, external_files = python_archive_requirements(project_payload, mode)
        manifest['pythonSource'] = {'entrypoint': 'application/main.py', 'formatVersion': 2, 'mode': mode,
                                    'defaultEnvironment': next(iter(profile_values)), 'dependencies': dependency_checks,
                                    'externalFiles': external_files, 'preflightCommand': 'python run.py --check',
                                    'scriptEntrypoint': 'run.py', 'zipEntrypoint': '__main__.py'}
        manifest['pythonSource']['qualificationCommand'] = 'python run.py --qualify-task <task-id> --iterations 1000 --concurrency 10'
        manifest.pop('profileLayout', None)
        manifest['selectedArtifacts'] = []
        linked_resource_ids = python_archive_resource_ids(project_payload)
        resource_prefixes = sorted(((f'resources.{resource.id}.config.', resource.id) for resource in selected.resources),
                                   key=lambda item: len(item[0]), reverse=True)
        def raw_secret_keys(keys: list[str]) -> list[str]:
            normalized = []
            for key in keys:
                match = re.fullmatch(r'resources\[(\d+)\](\..+)', key)
                if match:
                    index = int(match.group(1))
                    if index < len(selected.resources):
                        key = f'resources.{selected.resources[index].id}{match.group(2)}'
                if key.startswith('tasks['):
                    raise HTTPException(400, 'Raw Python cannot inject task-level inline secrets; map them to typed environment properties')
                resource_id = next((resource_id for prefix, resource_id in resource_prefixes if key.startswith(prefix)), None)
                if resource_id is not None and resource_id not in linked_resource_ids:
                    continue
                normalized.append(key)
            return referenced_secret_keys(project_payload, sorted(set(normalized)))
        manifest['secretKeys'] = raw_secret_keys(manifest.get('secretKeys') or [])
        if isinstance(manifest.get('secretKeysByEnvironment'), dict):
            manifest['secretKeysByEnvironment'] = {
                environment: raw_secret_keys(keys) for environment, keys in manifest['secretKeysByEnvironment'].items()
            }
        # Preflight (run.py --check) names the secrets removed above that a
        # deployment has not supplied; the archive holds names only.
        required_secrets = manifest.get('secretKeysByEnvironment')
        if not isinstance(required_secrets, dict):
            required_secrets = {environment: manifest['secretKeys'] for environment in profile_values}
        try:
            python_files = engine_python_files(project_payload, profile_values, required_secrets)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        manifest['taskInventory'] = [
            {'id': task.id, 'name': task.name, 'kind': task.kind, 'starter': task.kind == 'starter',
             'description': task.description, 'activityCount': len(task.activities),
             'activities': [{'id': activity.id, 'name': activity.name, 'type': activity.type} for activity in task.activities]}
            for task in selected.tasks
        ]
        files = python_files
        # Hand-off documents: names only, never property or secret values.
        from .engine_handoff import constraints_txt, dockerfile, readme_md, requirements_txt, service_script
        files['README.md'] = readme_md(manifest, dependency_checks, external_files, profile_values, required_secrets)
        files['requirements.txt'] = requirements_txt(dependency_checks, str(manifest.get('applicationName') or manifest.get('artifact') or 'MINA application'))
        files['constraints.txt'] = constraints_txt(dependency_checks)
        files['service.sh'] = service_script()
        files['Dockerfile'] = dockerfile(dependency_checks)
    files['manifest.json'] = json.dumps(manifest, indent=2).encode()
    artifact = re.sub(r'[^A-Za-z0-9_.-]+', '-', str(selected.packaging.get('artifact_name') or selected.id)).strip('-')
    version = re.sub(r'[^A-Za-z0-9_.-]+', '-', str(selected.packaging.get('version') or '1.0.0')).strip('-')
    stream = io.BytesIO()
    _check_archive_paths(files)
    # Reproducible archives: identical input gives identical bytes (fixed
    # entry and gzip timestamps), so a rebuilt package can be verified by hash.
    if archive == 'tar.gz':
        import gzip
        with gzip.GzipFile(fileobj=stream, mode='wb', mtime=0) as compressed, \
                tarfile.open(fileobj=compressed, mode='w') as bundle:
            for name, body in files.items():
                info = tarfile.TarInfo(name); info.size = len(body); info.mtime = 0; bundle.addfile(info, io.BytesIO(body))
        extension, media = 'tar.gz', 'application/gzip'
    else:
        with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as bundle:
            for name, body in files.items():
                entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                entry.compress_type = zipfile.ZIP_DEFLATED
                entry.external_attr = 0o600 << 16
                bundle.writestr(entry, body)
        extension = 'pympkg' if python_export else archive
        media = 'application/java-archive' if archive == 'ear' else 'application/zip'
    return stream.getvalue(), f'{artifact}-{version}-{target}.{extension}', media, manifest

def _package_failure(item: Project, environments: list[str], error: Exception) -> HTTPException:
    """Persist useful build diagnostics while keeping configured secrets out of logs/UI."""
    status = error.status_code if isinstance(error, HTTPException) else 500
    detail = str(error.detail if isinstance(error, HTTPException) else error) or type(error).__name__
    trace = ''.join(traceback.format_exception(error))
    secrets = set()
    for values in item.properties.values():
        for prop in values:
            if prop.data_type == 'password' or PACKAGE_SECRET_NAME.search(prop.key):
                secrets.add(str(prop.value or ''))

    def collect(value, sensitive=False):
        if isinstance(value, dict):
            for key, child in value.items():
                collect(child, sensitive or bool(PACKAGE_SECRET_NAME.search(str(key))) or _credential_field(value, key))
        elif isinstance(value, list):
            for child in value:
                collect(child, sensitive)
        elif sensitive and isinstance(value, str) and not _PROPERTY_REFERENCE.fullmatch(value):
            secrets.add(value)

    for resource in item.resources:
        collect(resource.config)
    for task in item.tasks:
        for activity in task.activities:
            collect(activity.config)
        for group in task.groups:
            collect(group.config)
    for secret in sorted((value for value in secrets if len(value) >= 4), key=len, reverse=True):
        detail = detail.replace(secret, '[REDACTED]')
        trace = trace.replace(secret, '[REDACTED]')
    # Studio's saved-log button reads the active environment; package-build
    # failures belong there even when the archive targets other profiles.
    environment = item.active_environment or (environments[0] if environments else 'local')
    directory = _project_log_directory(item, environment)
    try:
        append_project_logs(item.id, item.name, [{
            'time': log_timestamp(), 'level': 'ERROR', 'kind': 'packaging',
            'message': f'{type(error).__name__}: {detail}',
            'traceback': trace[-12000:], 'environments': environments,
        }], directory)
        path = project_log_info(item.id, item.name, directory)['path']
        suffix = f' See project log: {path}'
    except Exception:
        suffix = ' The diagnostic log could not be written; check log directory permissions.'
    return HTTPException(status, f'Package generation failed: {detail}.{suffix}')

class ControlPlaneConnectionRequest(BaseModel):
    controlPlaneUrl: str
    credential: str = ''
    verifyTls: bool = True
    caCertificatePath: str = ''
    teamId: str = ''

def _control_plane_client_options(payload: ControlPlaneConnectionRequest) -> tuple[str, dict, bool | str]:
    base_url = payload.controlPlaneUrl.strip().rstrip('/')
    if not re.match(r'^https?://', base_url, re.I):
        raise HTTPException(400, 'Control Plane URL must begin with http:// or https://')
    headers = {'x-control-plane-key': payload.credential.strip()} if payload.credential.strip() else {}
    if headers and payload.teamId and re.fullmatch(r'[\w.-]{1,128}', payload.teamId.strip(), re.ASCII):
        headers['x-mina-team'] = payload.teamId.strip()  # the active team of a directory user in several teams
    verify: bool | str = payload.verifyTls
    if payload.caCertificatePath.strip():
        certificate = Path(payload.caCertificatePath).expanduser()
        if not certificate.is_file(): raise HTTPException(400, 'Control Plane CA certificate file was not found')
        verify = str(certificate.resolve())
    return base_url, headers, verify

class SandboxConnection(BaseModel):
    """Studio deploys only to the Sandbox space of a Control Plane, and never signs in for it."""
    controlPlaneUrl: str
    verifyTls: bool = True
    caCertificatePath: str = ''


class SandboxDeployRequest(SandboxConnection):
    environment: str  # the project profile whose values the Sandbox uses
    starterTaskIds: list[str] = Field(default_factory=list)
    archive: str = 'mpkg'
    instances: int = Field(default=1, ge=1, le=100)
    secrets: dict[str, str] = Field(default_factory=dict)
    start: bool = True


class ControlPlaneSignInRequest(ControlPlaneConnectionRequest):
    realm: str = Field(min_length=1, max_length=80)
    username: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=1, max_length=1024, repr=False)


async def _control_plane_sign_in_call(payload: ControlPlaneConnectionRequest, method: str, path: str, body: dict | None = None):
    base_url, _, verify = _control_plane_client_options(payload)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=10.0), verify=verify, follow_redirects=False) as client:
            response = await client.request(method, f'{base_url}{path}', json=body)
        result = response.json() if response.content else None
    except (httpx.HTTPError, httpx.InvalidURL, OSError) as error:
        raise HTTPException(502, 'Unable to reach the Control Plane. Check its URL and certificate.') from error
    except ValueError as error:
        raise HTTPException(502, 'This address did not answer like a MINA Control Plane.') from error
    if response.status_code == 404:
        raise HTTPException(502, 'This Control Plane does not support directory accounts. Update it or use an access key.')
    if response.is_error:
        detail = result.get('detail') if isinstance(result, dict) else None
        raise HTTPException(response.status_code, detail if isinstance(detail, str) else f'The Control Plane returned HTTP {response.status_code}.')
    return result


@app.post('/api/control-plane/realms')
async def control_plane_realms(payload: ControlPlaneConnectionRequest):
    """The directories a Control Plane offers for sign-in."""
    found = await _control_plane_sign_in_call(payload, 'GET', '/api/auth/realms')
    if not isinstance(found, list):
        raise HTTPException(502, 'This address did not answer like a MINA Control Plane.')
    return {'realms': [{'id': str(item['id']), 'name': str(item.get('name') or item['id'])} for item in found if isinstance(item, dict) and item.get('id')]}


@app.post('/api/control-plane/sign-in')
async def control_plane_sign_in(payload: ControlPlaneSignInRequest, response: Response):
    """Exchange a directory account for a short-lived session. Nothing is stored in Studio."""
    result = await _control_plane_sign_in_call(payload, 'POST', '/api/auth/login',
                                               {'realm': payload.realm, 'username': payload.username, 'password': payload.password})
    if not isinstance(result, dict) or not isinstance(result.get('token'), str):
        raise HTTPException(502, 'This address did not answer like a MINA Control Plane.')
    identity = result.get('identity') if isinstance(result.get('identity'), dict) else {}
    response.headers['Cache-Control'] = 'no-store'
    return {'token': result['token'], 'expiresAt': result.get('expiresAt'),
            'name': str(identity.get('displayName') or identity.get('name') or payload.username)}


class LibraryCatalogConnection(ControlPlaneConnectionRequest):
    teamId: str = ''
    library_id: str = ''
    version: str = ''
    sha256: str = ''


@app.post('/api/libraries/control-plane/{action}')
async def control_plane_integration_libraries(action: str, payload: LibraryCatalogConnection):
    if action not in ('list', 'publish', 'install'):
        raise HTTPException(404, 'Unknown Integration Library catalog action.')
    base, headers, verify = _control_plane_client_options(payload)
    endpoint = f'{base}/api/integration-libraries'
    params = {'teamId': payload.teamId} if payload.teamId else None
    if action != 'list' and (not re.fullmatch(libraries.IDENTITY, payload.library_id)
                             or not re.fullmatch(libraries.VERSION, payload.version)):
        raise HTTPException(400, 'Invalid Integration Library ID or version.')
    try:
        async with httpx.AsyncClient(timeout=20, verify=verify, follow_redirects=False) as client:
            if action == 'list':
                response = await client.get(endpoint, headers=headers, params=params)
                response.raise_for_status()
                return response.json()
            if action == 'publish':
                release = libraries.catalog_release(payload.library_id, payload.version)
                if release is None or libraries.digest(release) != payload.sha256:
                    raise HTTPException(409, 'Select the exact local release before publishing.')
                archive = libraries.archive_bytes(release)
                response = await client.post(endpoint, headers=headers, params=params,
                                             files={'file': (f'{release.id}.mlib', archive, 'application/zip')})
                response.raise_for_status()
                return response.json()
            async with client.stream('GET', f'{endpoint}/{payload.library_id}/{payload.version}/archive',
                                     headers=headers, params=params) as response:
                response.raise_for_status()
                data = bytearray()
                async for part in response.aiter_bytes():
                    data.extend(part)
                    if len(data) > libraries.MAX_ARCHIVE_BYTES:
                        raise HTTPException(413, 'Integration Library exceeds the maximum size.')
        release = libraries.read_archive(bytes(data))
        if (release.id, release.version, libraries.digest(release)) != (payload.library_id, payload.version, payload.sha256):
            raise HTTPException(409, 'The downloaded library identity or checksum differs from the selected release.')
        return libraries.summary(await asyncio.to_thread(libraries.save_release, release))
    except httpx.HTTPStatusError as error:
        raise HTTPException(error.response.status_code,
                            f'Control Plane catalog returned HTTP {error.response.status_code}.') from error
    except httpx.HTTPError as error:
        raise HTTPException(502, 'Unable to reach the Control Plane library catalog.') from error
    except (ValueError, RuntimeError, zipfile.BadZipFile) as error:
        raise HTTPException(400, str(error)) from error

SANDBOX_ENVIRONMENT = 'sandbox'


async def _sandbox_call(payload: SandboxConnection, method: str, path: str, **request):
    base_url, _, verify = _control_plane_client_options(ControlPlaneConnectionRequest(
        controlPlaneUrl=payload.controlPlaneUrl, verifyTls=payload.verifyTls, caCertificatePath=payload.caCertificatePath))
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(180.0 if method == 'POST' else 20.0, connect=10.0), verify=verify,
                                     follow_redirects=False) as client:
            response = await client.request(method, f'{base_url}{path}', headers={'x-mina-sandbox': '1'}, **request)
        result = response.json() if response.content else None
    except (httpx.HTTPError, httpx.InvalidURL, OSError) as error:
        raise HTTPException(502, 'Unable to reach the Sandbox Control Plane. Check its URL and certificate.') from error
    except ValueError as error:
        raise HTTPException(502, 'This address did not answer like a MINA Control Plane.') from error
    # A Control Plane from before Sandbox deployments asks for a credential or does not know the path.
    if path == '/api/sandbox' and response.status_code in (401, 404):
        raise HTTPException(502, 'This Control Plane does not support Sandbox deployments. Update it.')
    if response.is_error:
        detail = result.get('detail') if isinstance(result, dict) else None
        raise HTTPException(502, f'The Sandbox refused the request: {detail}' if isinstance(detail, str)
                            else f'The Control Plane returned HTTP {response.status_code}.')
    return result


async def _sandbox_info(payload: SandboxConnection) -> dict:
    info = await _sandbox_call(payload, 'GET', '/api/sandbox')
    if not isinstance(info, dict) or not isinstance(info.get('enabled'), bool):
        raise HTTPException(502, 'This address did not answer like a MINA Control Plane.')
    return info


@app.post('/api/control-plane/sandbox')
async def control_plane_sandbox(payload: SandboxConnection):
    """What the Sandbox of a Control Plane offers. No credential is needed or sent."""
    info = await _sandbox_info(payload)
    fields = ('enabled', 'detail', 'name', 'environment', 'dataPlaneId', 'dataPlaneName', 'status', 'namespace', 'target',
              'maxInstances', 'problem')
    return {key: info[key] for key in fields if isinstance(info.get(key), (str, int))}


@app.post('/api/control-plane/deployment-inventory')
async def control_plane_deployment_inventory(payload: ControlPlaneConnectionRequest):
    base_url, headers, verify = _control_plane_client_options(payload)
    try:
        url = httpx.URL(base_url)
    except httpx.InvalidURL:
        raise HTTPException(400, 'Enter a valid Control Plane URL.') from None
    if not (url.host and not url.userinfo and not url.query and not url.fragment):
        raise HTTPException(400, 'Enter a Control Plane base URL without credentials, query, or fragment.')
    if verify is False:
        raise HTTPException(400, 'TLS verification is required for deployment inventory.')
    if url.scheme == 'http' and url.host not in {'localhost', '127.0.0.1', '::1'}:
        raise HTTPException(400, 'Use the Control Plane HTTPS URL for a remote connection.')
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=8.0), verify=verify, follow_redirects=False) as client:
            # Without a credential only the Sandbox is visible.
            response = await client.get(f'{base_url}/api/deployments' if headers else f'{base_url}/api/sandbox/deployments',
                                        headers=headers)
            response.raise_for_status()
            deployments = response.json()
        if not isinstance(deployments, list):
            raise ValueError('Expected a deployment list')
        fields = ('id', 'application', 'packageId', 'environment', 'state', 'namespace', 'dataPlaneId',
                  'desiredInstances', 'createdAt', 'updatedAt')
        rows = []
        for deployment in deployments:
            if not isinstance(deployment, dict) or not isinstance(deployment.get('id'), str):
                continue
            row = {field: deployment.get(field) for field in fields
                   if isinstance(deployment.get(field), (str, int))}
            health = deployment.get('health')
            if isinstance(health, dict) and isinstance(health.get('status'), str):
                row['health'] = health['status']
                if isinstance(health.get('checkedAt'), str): row['healthCheckedAt'] = health['checkedAt']
                if type(health.get('readyInstances')) is int: row['runningInstances'] = health['readyInstances']
            if 'runningInstances' not in row and isinstance(deployment.get('instances'), list):
                row['runningInstances'] = sum(isinstance(instance, dict) and instance.get('state') == 'RUNNING'
                                              for instance in deployment['instances'])
            if not row.get('dataPlaneId') and isinstance(deployment.get('machine'), str):
                row['dataPlaneId'] = deployment['machine']
            rows.append(row)
        return {'deployments': rows}
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (401, 403):
            raise HTTPException(exc.response.status_code, 'The Control Plane denied access to deployment inventory.' if headers else
                                'Sandbox deployments are turned off on this Control Plane. Sign in to see other deployments.') from None
        raise HTTPException(502, f'Control Plane inventory returned HTTP {exc.response.status_code}.') from None
    except (httpx.RequestError, ValueError):
        raise HTTPException(502, 'Unable to load the Control Plane deployment inventory.') from None

class PackageScopeRequest(BaseModel):
    project: dict
    starterTaskIds: list[str] = Field(default_factory=list)
    environments: list[str] = Field(default_factory=list)


@app.post('/api/projects/{project_id}/package/scope')
def package_scope(project_id: str, payload: PackageScopeRequest):
    if project_id != payload.project.get('id'):
        raise HTTPException(400, 'Project id mismatch')
    try:
        item = libraries.studio_project_input(payload.project)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    environments = list(dict.fromkeys(payload.environments or [item.active_environment]))
    missing = [name for name in environments if name not in item.properties]
    if missing:
        raise HTTPException(400, f'Unknown environments: {", ".join(missing)}')
    starters, tasks = packaging_task_ids(item, payload.starterTaskIds, environments)
    tasks_by_environment = {
        name: packaging_task_ids(item, starters, [name])[1] if len(environments) > 1 else tasks
        for name in environments
    }
    return {'starterTaskIds': starters, 'includedTaskIds': tasks, 'environments': environments,
            'taskIdsByEnvironment': tasks_by_environment}


@app.get('/api/projects/{project_id}/package')
def package_project(project_id: str, target: str = 'on-prem', environment: str = 'local', environments: str = '', starters: str = '', archive: str = 'mpkg', artifacts: str = ''):
    item = get_project(project_id)
    if not item: raise HTTPException(404, 'Project not found')
    if protected_library_deployment(item):
        raise HTTPException(403, 'Deploy applications with protected libraries through the managed Control Plane.')
    selected_starters = [value.strip() for value in starters.split(',') if value.strip()] if starters else None
    selected_artifacts = {value.strip() for value in artifacts.split(',') if value.strip()} if artifacts else None
    selected_environments = [value.strip() for value in environments.split(',') if value.strip()] if environments else [environment]
    # Normal packages keep their established JSON layout. The explicit raw
    # Python archive is compiled on a separate path in build_deployment_archive.
    try:
        body, filename, media, _ = build_deployment_archive(item, target, selected_environments, selected_starters, archive, selected_artifacts)
    except Exception as error:
        raise _package_failure(item, selected_environments, error) from error
    return StreamingResponse(io.BytesIO(body), media_type=media, headers={'Content-Disposition': f'attachment; filename="{filename}"'})

def protected_library_deployment(item: Project) -> bool:
    return bool(os.getenv(libraries.ARCHIVE_KEY_ENV, '').strip() and
                (item.libraries or any(task.library_origin for task in item.tasks)))


def sandbox_project(item: Project, environment: str) -> Project:
    """A copy that has only the Sandbox profile, filled from the chosen project profile.

    The version gets a time stamp: a stored package version never changes, and
    the same project version is deployed to the Sandbox many times."""
    copy_ = item.model_copy(deep=True)
    copy_.properties = {SANDBOX_ENVIRONMENT: copy_.properties[environment]}
    copy_.active_environment = SANDBOX_ENVIRONMENT
    copy_.lookup_tables = {name: {(SANDBOX_ENVIRONMENT if layer == environment else layer): rows for layer, rows in layers.items()
                                  if layer in ('*', environment)} for name, layers in copy_.lookup_tables.items()}
    version = str(copy_.packaging.get('version') or '1.0.0').split('+')[0]
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')[:17]
    copy_.packaging['version'] = f"{version}{'.' if '-' in version else '-'}sandbox.{stamp}"
    return copy_


@app.post('/api/projects/{project_id}/package/deploy')
async def package_and_deploy_project(project_id: str, payload: SandboxDeployRequest):
    """Deploy to the Sandbox. DEV, QA, PRE and PROD are deployed by the Git Actions workflows."""
    item = get_project(project_id)
    if not item: raise HTTPException(404, 'Project not found')
    if protected_library_deployment(item):
        approved = os.getenv('MINA_LIBRARY_CONTROL_PLANE_URL', '').strip().rstrip('/')
        if not approved or not approved.startswith('https://') or payload.controlPlaneUrl.strip().rstrip('/') != approved or payload.verifyTls is not True:
            raise HTTPException(403, 'Protected libraries require the operator-configured Control Plane URL with TLS verification.')
    if payload.environment not in item.properties:
        raise HTTPException(400, 'Choose one of the project\'s environment profiles for the Sandbox values.')
    if production_profile(payload.environment):
        raise HTTPException(403, 'Production values cannot be sent to the Sandbox. Choose a non-production profile.')
    info = await _sandbox_info(payload)
    if not info['enabled']:
        raise HTTPException(409, str(info.get('detail') or 'Sandbox deployments are turned off on this Control Plane.'))
    if info.get('problem'):
        raise HTTPException(409, f"The Sandbox is not ready: {info['problem']}")
    # Archive creation can include many tasks, resources and schemas. Keep
    # CPU/file work off the async API loop so the Studio remains responsive.
    try:
        sandbox = await asyncio.to_thread(sandbox_project, item, payload.environment)
        body, filename, media, manifest = await asyncio.to_thread(
            build_deployment_archive, sandbox, 'cloud' if info.get('target') == 'cloud' else 'on-prem', [SANDBOX_ENVIRONMENT],
            payload.starterTaskIds or None, payload.archive, None,
        )
    except Exception as error:
        raise _package_failure(item, [payload.environment], error) from error
    # Secret-named text properties leave the archive; send their project values
    # through the deployment's encrypted secret store instead, unless the
    # operator supplied a value. Password properties keep their explicit entry.
    required = set((manifest.get('secretKeysByEnvironment') or {}).get(SANDBOX_ENVIRONMENT) or manifest.get('secretKeys') or [])
    # Studio pre-fills values by property name, so drop properties this package does not treat as secrets.
    known = {prop.key for prop in item.properties.get(payload.environment, [])}
    secrets = {key: value for key, value in payload.secrets.items() if key in required or key not in known}
    for prop in item.properties.get(payload.environment, []):
        if (prop.key in required and prop.key not in secrets and prop.data_type == 'string'
                and isinstance(prop.value, str) and prop.value):
            secrets[prop.key] = prop.value
    options = json.dumps({'instances': payload.instances, 'secrets': secrets, 'start': payload.start})
    result = await _sandbox_call(payload, 'POST', '/api/sandbox/deployments', files={'file': (filename, body, media)}, data={'options': options})
    if not isinstance(result, dict) or not isinstance(result.get('deployment'), dict):
        raise HTTPException(502, 'This address did not answer like a MINA Control Plane.')
    return {'packageId': result.get('packageId'), 'deployment': result['deployment'], 'archiveName': filename,
            'replaced': result.get('replaced') or 0, 'sandbox': info.get('name') or 'Sandbox'}

@app.get('/api/lookups/status')
async def lookup_status():
    return {'projectTables': True}


@app.post('/api/lookups/{action}')
async def lookup_file(action: Literal['import', 'export'], file: UploadFile = File(...), fmt: str = 'json'):
    from .lookup_files import read_table, write_table
    data = await file.read(4 * 1024 * 1024 + 1)
    try:
        if action == 'import':
            return await asyncio.to_thread(read_table, file.filename or '', data)
        return Response(await asyncio.to_thread(write_table, fmt, data), media_type='application/octet-stream')
    except ValueError as exc:
        raise HTTPException(400, str(exc)[:300]) from exc
    except Exception as exc:
        raise HTTPException(400, 'Invalid lookup file. Check the format and cell values.') from exc


@app.post('/api/projects/import')
async def import_project(request: Request, response: Response, file: UploadFile = File(...), open_project_ids: list[str] = Form(default=[]),
                         overwrite: str = Form(default='false')):
    raw = await file.read(MAX_IMPORT_BYTES + 1)
    replace = overwrite.strip().casefold() in ('true', '1', 'yes', 'on')
    try:
        def import_workspace():
            document, source = read_project_document(raw, file.filename or '')
            item = libraries.studio_project_input(document)
            opened = next((project_id for project_id in open_project_ids if project_id.casefold() == item.id.casefold()), None)
            if opened is not None:
                raise HTTPException(409, {'code': 'project_open', 'projectId': opened})
            window = _studio_window(request)
            with STORE_LOCK:
                existing = project_exists(item.id)
                # Before the question whether to replace it: a project someone else has open is never replaced.
                project_locks.require_free(existing or item.id, window)
                backup = None
                if existing is not None:
                    # Check the unrecoverable case first so the user is never asked
                    # to confirm a replacement that would then be refused.
                    if existing != item.id:
                        raise HTTPException(409, {
                            'code': 'project_id_conflict', 'projectId': existing, 'importedProjectId': item.id,
                            'message': f'Project ID {item.id!r} differs only by letter case from {existing!r}. '
                                       'Rename one of the projects before importing.'})
                    if not replace:
                        raise HTTPException(409, {
                            'code': 'project_exists', 'projectId': existing, 'importedProjectId': item.id,
                            'message': f'A project with ID {existing!r} already exists. Confirm to replace it; '
                                       'the current version is backed up first.'})
                    backup = backup_project(item.id)
                saved = save_project(item)
                revision = project_revision(saved.id)
                if window is not None:
                    project_locks.acquire(saved.id, window)
            return libraries.studio_project(saved), source, backup, revision
        imported, source, backup, revision = await asyncio.to_thread(import_workspace)
        response.headers['X-MINA-Project-Source'] = source
        _set_project_revision(response, revision)
        if backup is not None:
            response.headers['X-MINA-Project-Backup'] = quote(backup.name, safe='')
        return imported
    except (HTTPException, project_locks.ProjectLocked):
        raise
    except Exception as exc: raise HTTPException(400, f'Invalid MINA project: {exc}')

@app.post('/api/projects/read-file')
async def read_project_file(file: UploadFile = File(...)):
    """The project in a file, for MINA Review. Nothing is saved or opened."""
    raw = await file.read(MAX_IMPORT_BYTES + 1)
    def read():
        document, _ = read_project_document(raw, file.filename or '')
        return libraries.studio_project(libraries.studio_project_input(document))
    try:
        return _plain_json_response(await asyncio.to_thread(read))
    except Exception as exc: raise HTTPException(400, f'Invalid MINA project: {exc}') from None

@app.post('/api/task-variables/validate')
def validate_task_variable_declarations(payload: dict):
    from types import SimpleNamespace
    from .models import SchemaAsset, TaskVariable
    from .variable_state import initial_task_variables
    try:
        variables = [TaskVariable.model_validate(item) for item in payload.get('variables', [])]
        schemas = [SchemaAsset.model_validate(item) for item in payload.get('schemas', [])]
        initial_task_variables(SimpleNamespace(task_variables=variables), schemas)
    except (ValueError, TypeError) as error:
        raise HTTPException(422, str(error)) from None
    return {'valid': True}


@app.post('/api/shared-variables/validate')
def validate_shared_variable_declarations(payload: dict):
    from .models import SchemaAsset, SharedVariable
    from .variable_state import validate_shared_variable_value
    try:
        variables = [SharedVariable.model_validate(item) for item in payload.get('variables', [])]
        schemas = [SchemaAsset.model_validate(item) for item in payload.get('schemas', [])]
        if len({(item.scope, item.name) for item in variables}) != len(variables):
            raise ValueError('Shared variable names must be unique within each scope')
        if len({item.id for item in variables}) != len(variables):
            raise ValueError('Shared variable resource IDs must be unique within a project')
        assets = {item.id: item for item in schemas}
        for variable in variables:
            validate_shared_variable_value(variable, variable.value, assets)
    except (ValueError, TypeError) as error:
        raise HTTPException(422, str(error)) from None
    return {'valid': True}


@app.post('/api/schemas/import-format-assets')
async def import_format_assets(file: UploadFile = File(...), mode: str = 'auto', retain_document: bool = False):
    from .project_import import BW_DATA_FORMAT_SUFFIXES
    from .bw_data_format import PROPERTY_PREFIX
    name = file.filename or ''
    if name.lower().endswith(('.xml', '.json', '.schema', '.avsc')):
        from .schema_import import MAX_SAMPLE_BYTES, import_schema_document
        raw = await file.read(MAX_SAMPLE_BYTES + 1)
        try:
            asset = await asyncio.to_thread(import_schema_document, raw, name, mode, retain_document=retain_document)
        except Exception as error:
            raise HTTPException(400, f'Cannot import schema: {error}') from error
        return {'schemas': [asset], 'formatCount': 0, 'properties': {}, 'description': f'Imported {asset["name"]}.'}
    if not name.lower().endswith(('.zip', '.xsd', *BW_DATA_FORMAT_SUFFIXES)):
        raise HTTPException(400, 'Choose an XSD, JSON, XML, Avro schema, Data Format, or ZIP of XSD and Data Format assets')
    raw = await file.read(MAX_IMPORT_BYTES + 1)
    try:
        converted = json.loads(await asyncio.to_thread(project_payload, raw, name))
        assets = [asset for asset in converted['schemas'] if asset['id'].startswith(('bw-xsd-', 'bw-data-format-'))]
        formats = [asset for asset in assets if asset['id'].startswith('bw-data-format-')]
        if not assets: raise ValueError('No XSD or Data Format assets were found')
        properties = {environment: [entry for entry in entries if entry['key'].startswith(PROPERTY_PREFIX)]
                      for environment, entries in converted.get('properties', {}).items()}
        return {'schemas': assets, 'formatCount': len(formats), 'properties': properties,
                'description': converted.get('description', '')}
    except (ValueError, KeyError, TypeError, SyntaxError, OSError, zipfile.BadZipFile) as error:
        raise HTTPException(400, f'Cannot import format assets: {error}') from error

class DocumentContractRequest(BaseModel):
    name: str
    content: str = Field(max_length=8 * 1024 * 1024)
    xml: bool = False
    sample: bool = False


@app.post('/api/schemas/document-contract')
async def resolve_document_contract(data: DocumentContractRequest):
    from .schema_import import activity_schema_document
    try:
        text = await asyncio.to_thread(activity_schema_document, data.content, data.name, 'xml' if data.xml else 'native', sample=data.sample)
    except Exception as error:
        raise HTTPException(400, f'Cannot use this file as a schema: {error}') from error
    return {'content': text}


class SchemaCheckRequest(BaseModel):
    content: str = Field(max_length=8 * 1024 * 1024)
    name: str = Field(default='', max_length=1000)
    documents: list[tuple[str, str]] = Field(default_factory=list, max_length=512)
    instance: str | None = Field(default=None, max_length=8 * 1024 * 1024)


@app.post('/api/schemas/check')
async def check_schema_document(data: SchemaCheckRequest):
    from .schema_studio import check_schema
    try:
        return await asyncio.to_thread(check_schema, data.content, data.name, data.documents, data.instance)
    except (ValueError, RecursionError) as error:
        raise HTTPException(400, f'Cannot check this schema: {error}') from error


class WsdlRequest(BaseModel):
    wsdlContent: str = Field(default='', max_length=16 * 1024 * 1024)
    wsdl: str = Field(default='', max_length=16 * 1024 * 1024)


@app.post('/api/wsdl/describe')
async def describe_wsdl(data: WsdlRequest):
    """Operations, endpoints and sample messages of a WSDL text or file."""
    from .soap_contract import contract
    try:
        service = await asyncio.to_thread(contract, data.model_dump())
        if service is None:
            raise ValueError('Choose a WSDL')
        return await asyncio.to_thread(service.describe)
    except (ValueError, RecursionError) as error:
        raise HTTPException(400, str(error)) from None


class ConnectionTestRequest(SharedResource):
    # The files that the settings name (project:/Files/...).
    project_files: list[ProjectFile] = Field(default_factory=list, max_length=100)


@app.post('/api/connections/test')
async def test_connection(resource: ConnectionTestRequest):
    from types import SimpleNamespace
    from .project_files import PREFIX, resolve_file
    if origin := resource.library_origin:  # Studio does not have the files of a library.
        try:
            release = libraries.catalog_release(str(origin.get('id')), str(origin.get('version')), saved_pin=True)
            resource.project_files += libraries.library_files(str(origin.get('alias')), release) if release else []
        except (ValueError, OSError):
            pass  # The missing file is reported below.
    try:
        cfg = {key: resolve_file(value, SimpleNamespace(files=resource.project_files)) if isinstance(value, str) and value.startswith(PREFIX) else value
               for key, value in resource.config.items()}
    except ValueError as error:
        return {'ok': False, 'message': str(error)}
    resource.config = cfg
    if resource.type == 'trading_partner':
        from .trading_partner import validate_profile
        try:
            await asyncio.to_thread(validate_profile, cfg)
            return {'ok': True, 'message': 'AS2 identities and certificates validated locally'}
        except Exception as error:
            return {'ok': False, 'message': str(error)}
    if resource.type in ('smtp', 'imap'):
        from .email_connectors import check_connection as check_mail
        return await asyncio.to_thread(check_mail, resource.type, cfg)
    if resource.type == 'ldap':
        from .directory_connectors import check_connection as check_directory
        return await asyncio.to_thread(check_directory, cfg)
    if cfg.get('mode') == 'memory': return {'ok': True, 'message': 'Local in-memory broker is ready'}
    if resource.type == 'jdbc':
        try: return await __import__('asyncio').to_thread(jdbc_adapter.test, cfg)
        except Exception as exc: return {'ok':False,'message':str(exc)}
    if resource.type == 'snowflake':
        try: return await __import__('asyncio').to_thread(snowflake_adapter.test, cfg)
        except Exception as exc: return {'ok':False,'message':str(exc)}
    if resource.type == 'amqp':
        try:
            timeout = min(60.0, max(3.0, float(cfg.get('connectionTimeoutMsec') or 30000) / 1000 + 1))
            return await asyncio.wait_for(asyncio.to_thread(amqp_adapter.test, cfg), timeout=timeout)
        except asyncio.TimeoutError: return {'ok':False,'message':'AMQP connection test timed out. Verify the endpoint, port, TLS, and firewall settings.'}
        except Exception as exc: return {'ok':False,'message':str(exc)}
    if resource.type == 'sap_tid' and str(cfg.get('mode') or 'none').lower() in ('none', 'disabled', 'off', 'false', '0'):
        return {'ok':True,'message':'SAP TID duplicate management is disabled'}
    if resource.type == 'sap_tid' and cfg.get('storageFile'):
        from .connection_checks import check_tid_store
        return await asyncio.to_thread(check_tid_store, str(cfg['storageFile']))
    if resource.type == 'sap_tid' and cfg.get('driver','sqlite') == 'sqlite':
        from contextlib import closing
        try:
            with closing(sqlite3.connect(str(cfg.get('url') or 'sap-tid.db'))) as conn:
                conn.execute('CREATE TABLE IF NOT EXISTS sap_tid (tid TEXT PRIMARY KEY, state TEXT, updated_at TEXT)')
        except (sqlite3.Error, OSError, ValueError) as exc:
            return {'ok':False,'message':f'SAP TID Manager database is not usable: {exc}'}
        return {'ok':True,'message':'SAP TID Manager database is ready'}
    if resource.type == 'http':
        from .http_transport import request as send_http, tls_context
        from .http_server import listener_config, server_tls
        try:
            if cfg.get('connectorMode', 'both') in ('server','both'):
                settings=listener_config(cfg,{})
                if server_tls(settings):tls_context(settings,server=True)
                return {'ok':True,'message':f'HTTP server configuration validated for {settings.get("host", "localhost")}:{settings.get("port",8080)}; authentication is enforced per request'}
            output=await asyncio.to_thread(send_http,{'method':'GET','url':cfg.get('baseUrl') or cfg.get('url') or '/','raiseForStatus':False},cfg)
            return {'ok':output['statusCode']<500,'message':f'HTTP endpoint returned {output["statusCode"]}'}
        except Exception as error:return {'ok':False,'message':str(error)}
    if resource.type == 'sap':
        try: return await __import__('asyncio').to_thread(sap_adapter.test, cfg)
        except Exception as exc: return {'ok':False,'message':str(exc)}
    if resource.type in ('ems', 'jms'):
        try:
            # Credentials are optional: the provider decides (see runtime.messaging).
            required = {'JMS connection URL':cfg.get('serverUrl')}
            is_jndi = str(cfg.get('connectionFactoryType', 'Direct')).lower() == 'jndi'
            if resource.type == 'jms' and is_jboss(cfg):
                # JBoss connects through its naming service only; credentials are the JBoss application user's.
                cfg = jboss_config(cfg)
                required = {'JNDI provider URL':cfg.get('jndiProviderUrl'), 'JNDI connection factory':cfg.get('connectionFactory')}
            elif is_jndi:
                required = {'JNDI context factory':cfg.get('jndiContextFactory'), 'JNDI provider URL':cfg.get('jndiProviderUrl'), 'JNDI connection factory':cfg.get('connectionFactory')}
            missing = [name for name, value in required.items() if not str(value or '').strip()]
            if missing: return {'ok':False,'message':f"Required connection values are missing: {', '.join(missing)}"}
            output = await asyncio.to_thread(test_jms, cfg)
            output['message'] = (f'JBoss MQ connection succeeded ({cfg.get("provider")})' if resource.type == 'jms' and is_jboss(cfg)
                                 else f'{resource.type.upper()} native JMS connection succeeded')
            return output
        except Exception as exc:
            if resource.type == 'jms' and is_jboss(cfg):
                jar = 'client/jbossall-client.jar' if str(cfg.get('provider')).startswith('JBoss AS') else 'bin/client/jboss-client.jar'
                hint = f' Copy {jar} from the JBoss server into the JMS provider JAR directory.' if 'No vendor JARs' in str(exc) else ''
                return {'ok':False,'message':f'JBoss MQ connection failed: {exc}.{hint}'}
            return {'ok':False,'message':f'{resource.type.upper()} connection failed: {exc}'}
    if resource.type == 'kafka':
        try:
            from confluent_kafka.admin import AdminClient
            if not str(cfg.get('bootstrapServers') or '').strip(): return {'ok':False,'message':'Kafka bootstrap servers are required'}
            from .connection_checks import kafka_client_settings
            settings = kafka_client_settings(cfg, f'mina-{uuid4()}')
            metadata = await __import__('asyncio').to_thread(AdminClient(settings).list_topics, None, float(cfg.get('requestTimeoutMilliseconds') or 30000)/1000)
            return {'ok':True,'message':f'Kafka connection succeeded; {len(metadata.brokers)} broker(s) and {len(metadata.topics)} topic(s) discovered'}
        except ImportError: return {'ok':False,'message':'External Kafka testing requires confluent-kafka'}
        except Exception as exc: return {'ok':False,'message':f'Kafka connection failed: {exc}'}
    if resource.type == 'pubsub':
        try:
            from google.cloud import pubsub_v1
            def test_pubsub():
                kwargs, project_id = pubsub_client_configuration(cfg)
                publisher = create_pubsub_client(pubsub_v1.PublisherClient, cfg)
                try:
                    timeout_seconds = max(1.0, float(cfg.get('connectionTimeoutSeconds') or 30))
                    # A list_topics iterator can wait for a second page or an
                    # IAM response after the underlying channel is usable. A
                    # connection test should first verify the actual gRPC
                    # channel with a hard deadline and avoid false timeouts.
                    channel = getattr(getattr(publisher, 'transport', None), '_grpc_channel', None)
                    if channel is not None:
                        try:
                            import grpc
                            ready_future = getattr(channel, 'channel_ready_future', None)
                            if callable(ready_future):
                                ready_future().result(timeout=timeout_seconds)
                            else:
                                grpc.channel_ready_future(channel).result(timeout=timeout_seconds)
                        except Exception as exc:
                            if exc.__class__.__name__ in ('FutureTimeoutError', 'TimeoutError'):
                                raise TimeoutError(f'Pub/Sub gRPC channel was not ready within {timeout_seconds:g} seconds') from exc
                            raise
                    else:
                        # Compatibility fallback for older client releases.
                        iterator = publisher.list_topics(request={'project':f"projects/{project_id}", 'page_size':1}, timeout=timeout_seconds)
                        next(iter(iterator), None)
                finally: publisher.transport.close()
                return pubsub_credential_summary(cfg)
            timeout = min(60.0, max(3.0, float(cfg.get('connectionTimeoutSeconds') or 30)))
            identity = await asyncio.wait_for(asyncio.to_thread(test_pubsub), timeout=timeout + 1)
            principal = f" as {identity['clientEmail']}" if identity.get('clientEmail') else ''
            return {'ok':True,'message':f"Google Pub/Sub connection succeeded for project {identity['projectId']}{principal}"}
        except asyncio.TimeoutError: return {'ok':False,'message':'Google Pub/Sub connection test timed out. Verify credentials, endpoint, proxy, and firewall settings.'}
        except ImportError: return {'ok':False,'message':'External Google Pub/Sub testing requires google-cloud-pubsub'}
        except Exception as exc: return {'ok':False,'message':f'Google Pub/Sub connection failed: {exc}'}
    if resource.type in ('ftp', 'sftp'):
        from .connection_checks import check_file_server
        return await asyncio.to_thread(check_file_server, resource.type, cfg)
    host = cfg.get('host') or cfg.get('bootstrapServers','').split(',')[0].split(':')[0] or cfg.get('emulatorHost','').split(':')[0]
    port = cfg.get('port') or (cfg.get('bootstrapServers','').split(',')[0].split(':')[1] if ':' in cfg.get('bootstrapServers','') else None) or (cfg.get('emulatorHost','').split(':')[1] if ':' in cfg.get('emulatorHost','') else None)
    if host and port:
        # A refused, unreachable or malformed endpoint is a failed test, not a server error.
        try:
            await asyncio.to_thread(lambda: socket.create_connection((str(host), int(port)), timeout=float(cfg.get('timeout') or 5)).close())
        except (OSError, ValueError, TypeError, OverflowError) as exc:
            return {'ok':False,'message':f'Could not connect to {host}:{port}: {exc}'}
        return {'ok':True,'message':f'Connected to {host}:{port}'}
    return {'ok':False,'message':'Save the required host/URL fields before testing'}

@app.post('/api/sap/idocs')
def sap_idocs(payload: dict):
    try:
        resource = SharedResource.model_validate(payload.get('resource') or {})
        if resource.type != 'sap': raise ValueError('An SAP ECC shared connection is required')
        idoc_type = str(payload.get('idocType') or '').strip()
        if idoc_type:
            return {'idoc': sap_adapter.idoc_metadata(resource.config, idoc_type, str(payload.get('extensionType') or ''), str(payload.get('release') or ''))}
        return {'idocs': sap_adapter.list_idocs(resource.config, str(payload.get('search') or ''), int(payload.get('limit', 250)))}
    except Exception as exc: raise HTTPException(400, f'Unable to fetch SAP IDoc metadata: {exc}')

@app.post('/api/snowflake/entities')
async def snowflake_entities(payload: dict):
    try:
        resource = SharedResource.model_validate(payload.get('resource') or {})
        if resource.type != 'snowflake': raise ValueError('A Snowflake JDBC shared connection is required')
        entity = str(payload.get('entity') or '').strip()
        if entity:
            metadata = await __import__('asyncio').to_thread(snowflake_adapter.entity_metadata, resource.config, str(payload.get('database') or resource.config.get('database') or ''), str(payload.get('schema') or resource.config.get('schema') or 'PUBLIC'), entity)
            return {'entity': metadata}
        entities = await __import__('asyncio').to_thread(snowflake_adapter.list_entities, resource.config, str(payload.get('database') or ''), str(payload.get('schema') or ''), str(payload.get('pattern') or ''))
        return {'entities': entities}
    except Exception as exc: raise HTTPException(400, f'Unable to retrieve Snowflake metadata: {exc}')

@app.post('/api/jdbc/metadata')
async def jdbc_metadata(payload: dict):
    try:
        resource = SharedResource.model_validate(payload.get('resource') or {})
        if resource.type != 'jdbc': raise ValueError('A JDBC shared connection is required')
        return await __import__('asyncio').to_thread(jdbc_adapter.metadata, resource.config)
    except Exception as exc: raise HTTPException(400, f'Unable to retrieve JDBC metadata: {exc}')

@app.post('/api/jdbc/test-query')
async def jdbc_test_query(payload: dict):
    try:
        resource = SharedResource.model_validate(payload.get('resource') or {})
        if resource.type != 'jdbc': raise ValueError('A JDBC shared connection is required')
        config = dict(payload.get('config') or {}); config['operation'] = payload.get('operation') or config.get('operation') or 'query'
        if config['operation'] in ('insert', 'update', 'delete'):
            # The designer needs only the shape of the result: undo the change.
            def attempt():
                config.pop('overrideTransactionBehavior', None)
                connection = jdbc_adapter.connect(resource.config)
                try:
                    try: return {**jdbc_adapter.execute(resource.config, config, connection, False), 'rolledBack': True}
                    finally: connection.rollback()
                finally: connection.close()
            return await asyncio.to_thread(attempt)
        return await asyncio.to_thread(jdbc_adapter.execute, resource.config, config)
    except Exception as exc: raise HTTPException(400, f'JDBC test failed: {exc}')

@app.post('/api/mapper/suggest')
def mapper_suggest(payload: dict):
    try:
        source, target = mapper_matching_schemas(payload)
        return {'recommendations': recommend(source, target, float(payload.get('threshold',70))/100,
                                             payload.get('weights'), shared_paths(source, target),
                                             source_scope=payload.get('sourceScope', ''), target_scope=payload.get('targetScope', ''),
                                             source_level=payload.get('sourceLevel', 4), target_level=payload.get('targetLevel', 4),
                                             exact_names=payload.get('exactNames') is True)}
    except (ValueError, TypeError, MinaFault) as exc:
        raise HTTPException(400, str(exc)) from exc

@app.post('/api/mapper/plan')
def mapper_plan(payload: dict):
    """Return a reviewable, non-destructive mapping plan; never execute it here."""
    from .mapper_assistant import plan
    try:
        source, target = mapper_matching_schemas(payload)
        return plan(source, target, payload.get('mappings'), threshold=payload.get('threshold',70),
                    profile=payload.get('profile','general'), aliases=payload.get('aliases'), choices=payload.get('choices'),
                    learned=shared_paths(source,target), source_scope=payload.get('sourceScope',''),
                    target_scope=payload.get('targetScope',''), source_level=payload.get('sourceLevel',4),
                    target_level=payload.get('targetLevel',4), exact_names=payload.get('exactNames') is True,
                    auto_repeating=payload.get('autoRepeating') is not False, strategy=payload.get('strategy','balanced'))
    except (ValueError, TypeError, MinaFault) as exc:
        raise HTTPException(400,str(exc)) from exc

def mapper_matching_schemas(payload):
    from .data_formats import xsd_shape
    documents = payload.get('xmlSchemaDocuments') or {}
    if not isinstance(documents, dict):
        raise ValueError('DataCompose schema documents must be keyed by project path')
    assets = None
    def matching_schema(side):
        nonlocal assets
        schema = payload.get(side + 'Schema', {})
        if isinstance(schema, str) and schema.lstrip().startswith('<') and re.search(r'<(?:[\w.-]+:)?(?:import|include)\b', schema):
            if assets is None:
                if any(not isinstance(value, str) for value in documents.values()):
                    raise ValueError('DataCompose schema documents must contain XSD text')
                assets = tuple(sorted(documents.items()))
            shape = xsd_shape(schema, bundle=(payload.get(side + 'SchemaPath') or '', assets))
            name = shape['xml']['name']
            return {'type': 'object', 'properties': {name: shape}, 'required': [name]}
        return schema
    return matching_schema('source'), matching_schema('target')

@app.post('/api/mapper/share')
def mapper_share(payload: dict):
    try:
        return {'shared': shared_paths(*mapper_matching_schemas(payload), payload.get('mappings', []))}
    except (ValueError, TypeError, MinaFault) as exc:
        raise HTTPException(400, str(exc)) from exc

@app.post('/api/mapper/binding')
def mapper_binding(payload: dict):
    from lxml.etree import XMLSyntaxError
    try:
        if 'stylesheet' in payload:
            return reopen_binding(payload['stylesheet'])
        return {'xmlStylesheet': generate_binding(payload.get('mappings'), payload.get('targetSchemaText', ''),
                                                  payload.get('sourceSchemaText', ''), preferences=payload.get('preferences'))}
    except (ValueError, XMLSyntaxError) as exc:
        raise HTTPException(400, str(exc)) from exc

@app.get('/api/mapper/xpath/functions')
def mapper_xpath_functions(version: str = '1.0'):
    from .mapper_xml import xpath_function_palette
    if version not in {'1.0', '2.0'}:
        raise HTTPException(400, 'Unsupported XPath version')
    return {'functions': xpath_function_palette(version)}

@app.post('/api/mapper/xpath/trial')
def mapper_xpath_trial(payload: dict):
    """The live box of the XPath function help. Nothing is saved or run."""
    from .function_trial import xpath_trial
    try: return xpath_trial(payload.get('version'), payload.get('expression'), payload.get('xml'), payload.get('properties'))
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc

@app.post('/api/studio/record-preview')
def record_preview(payload: dict):
    from .record_tools import preview, MinaFault
    try:
        return preview(payload)
    except MinaFault as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post('/api/mapper/test')
def mapper_test(payload: dict):
    from .mapper import MappingRuleFailures
    from .transformation import test_mapping
    try:
        mappings = payload.get('mappings', []) or []
        options = {**(payload.get('options') or {}), 'mappings': mappings}
        if payload.get('targetSchema'): options = {**options, 'targetSchema': payload.get('targetSchema')}
        if payload.get('targetSchemaText'): options = {**options, 'targetSchemaText': payload.get('targetSchemaText')}
        if 'inputJson' in payload:
            from .data_formats import DataFormats
            from .input_report import InputErrors

            sample_json = payload['inputJson']
            if not isinstance(sample_json, str):
                raise ValueError('JSON sample input must be text.')
            try:
                test_input = DataFormats().json_activity({'duplicateKeyPolicy': 'Error'}, {'last': sample_json.removeprefix('\ufeff')})
            except InputErrors as exc:
                raise ValueError(str(exc).replace('The input is', 'The sample is', 1)) from exc
        else:
            test_input = payload.get('input', {})
        properties = preview_properties(payload.get('properties'))

        def run_mapping(document, rules, settings):
            return execute_mapping({**document, 'properties': properties} if properties else document, rules, settings)

        mapped = test_mapping(options, test_input, executor=run_mapping, collect_rule_errors=True,
                              sample_format='json' if 'inputJson' in payload else None)
        from .transformation import preview_output
        output_text, output_format = preview_output(options, mapped)
        rules = [{'target': target} for target in mappings] if isinstance(mappings, dict) else mappings
        active = active_mapping_rules(rules)
        mapped_targets = sorted({str(rule.get('target')) for rule in active if rule.get('target')})
        return {**mapped, 'outputText': output_text, 'outputFormat': output_format, 'mappingCount': len(active), 'mappedTargets': mapped_targets, 'diagnostics': {'mappedTargetCount': len(mapped_targets), 'loopCount': len([rule for rule in active if rule.get('operator') in ('for-each', 'for-each-group')]), 'conditionalCount': len([rule for rule in active if rule.get('operator') in ('if', 'when-otherwise', 'choose')])}}
    except MappingRuleFailures as exc:
        return JSONResponse({'detail': f'Mapping failed: {exc}', 'mappingErrors': exc.errors,
                             'mappingErrorsTruncated': exc.truncated}, status_code=400)
    except Exception as exc: raise HTTPException(400, f'Mapping failed: {exc}')

def preview_properties(items):
    """Property values as a run has them: typed by their data type."""
    from .models import EnvironmentProperty

    if not items: return {}
    if not isinstance(items, list) or len(items) > 5000: raise ValueError('Properties must be a list')
    return {item.key: item.value for item in (EnvironmentProperty.model_validate(entry) for entry in items)}


@app.post('/api/mapper/evaluate')
def mapper_evaluate(payload: dict):
    """The value one mapping gives for the source values typed next to it. Nothing is saved or run."""
    rule, document = payload.get('rule'), payload.get('document') or {}
    if not isinstance(rule, dict) or not isinstance(document, dict):
        raise HTTPException(400, 'Send the mapping rule and its source values as objects')
    functions = payload.get('customFunctions') or []
    if not isinstance(functions, list) or any(not isinstance(item, dict) for item in functions):
        raise HTTPException(400, 'Project functions must be a list')
    try:
        document = {**document, 'properties': preview_properties(payload.get('properties'))}
        for name in ('activities', 'vars'):
            if not isinstance(document.setdefault(name, {}), dict): raise ValueError(f'{name} must be an object')
        output = execute_mapping(document, [{**rule, 'target': 'value'}], {
            'inputMappingSemantics': True, 'validateOutput': False, 'onMappingError': 'fail', 'nullPolicy': 'keep', 'customFunctions': functions})
    except Exception as exc:
        raise HTTPException(400, str(exc).removeprefix('value: ') or 'The value could not be calculated') from exc
    present = isinstance(output, dict) and 'value' in output
    return {'present': present, 'value': output['value'] if present else None}


@app.post('/api/mapper/suite')
def mapper_suite(payload: dict):
    from .transformation import run_cases
    config = payload.get('config') or {}
    if not isinstance(config, dict): raise HTTPException(400, 'config must be an object')
    try: return run_cases(config, payload.get('cases'))
    except (ValueError, TypeError, KeyError) as error: raise HTTPException(400, str(error))


@app.post('/api/mapper/schema-impact')
def mapper_schema_impact(payload: dict):
    from .transformation import schema_impact
    try: return schema_impact(payload.get('previous'), payload.get('current'), payload.get('mappings'))
    except AttributeError as error: raise HTTPException(400, 'Previous and current must be schemas, and mappings a list of rules') from error
    except (ValueError, TypeError, KeyError) as error: raise HTTPException(400, str(error))


@app.post('/api/mapper/template')
def mapper_template(payload: dict):
    from .transformation import absent_settings, template, read_template
    try:
        if payload.get('asset'):
            config = read_template(payload['asset'])
            return {'config': config, 'absent': absent_settings(config), 'name': payload['asset']['name'], 'version': payload['asset']['version']}
        return template(payload.get('config') or {}, payload.get('name'), payload.get('version'))
    except (ValueError, TypeError, KeyError) as error: raise HTTPException(400, str(error))


@app.post('/api/' + LEGACY_SCRIPT_KIND + '/test', include_in_schema=False)
@app.post('/api/transform-script/test')
def script_transform_test(payload: dict):
    for name, kind in (('config', dict), ('attributes', dict), ('variables', dict), ('libraries', dict), ('schemas', list)):
        if payload.get(name) and not isinstance(payload[name], kind):
            raise HTTPException(400, f"{name} must be {'an object' if kind is dict else 'a list'}")
    try:
        if payload.get('config'):
            from .transform_engine import execute_plan
            config = {**payload['config'], 'script': payload.get('script') or payload['config'].get('script') or ''}
            if config.get('streamEnabled'): raise ScriptTransformError('Use a sample record in Map & Test; streaming files run through Run or Debug')
            plan = execute_plan(config, payload.get('input'), payload.get('attributes'), payload.get('variables'), payload.get('schemas') or [])
            return {'output': plan['output'], 'outputs': plan['outputs'], 'mimeType': plan['outputs'][0]['mimeType'] if plan['outputs'] else 'application/json', 'version': '2.0'}
        return execute_script_transform(
            str(payload.get('script') or ''), payload=payload.get('input'),
            attributes=payload.get('attributes') or {}, variables=payload.get('variables') or {},
            input_mime_type=str(payload.get('inputMimeType') or ''),
            libraries=payload.get('libraries') or {},
        )
    except ScriptTransformError as exc:
        raise HTTPException(400, f'Transform script validation failed: {exc}')

@app.post('/api/' + LEGACY_SCRIPT_KIND + '/visual', include_in_schema=False)
@app.post('/api/transform-script/visual')
def script_transform_visual(payload: dict):
    from .transform_visual import script_to_visual, visual_to_script
    try:
        if 'mappings' in payload:
            return {'script': visual_to_script(payload.get('header'), payload['mappings'])}
        return script_to_visual(str(payload.get('script') or ''))
    except (ScriptTransformError, ValueError, SyntaxError, IndexError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post('/api/' + LEGACY_SCRIPT_KIND + '/generate', include_in_schema=False)
@app.post('/api/transform-script/generate')
def script_transform_generate(payload: dict):
    """Generate a reviewable starter script from mapper recommendations."""
    source, target = payload.get('sourceSchema') or {}, payload.get('targetSchema') or {}
    try: threshold = float(70 if payload.get('threshold') in (None, '') else payload['threshold']) / 100
    except (TypeError, ValueError): raise HTTPException(400, 'Threshold must be a number from 0 to 100') from None
    try: recommendations = recommend(source, target, threshold, payload.get('weights'))
    except (AttributeError, TypeError, ValueError) as error:
        raise HTTPException(400, 'Select a source and a target schema before generating the script') from error
    tree: dict = {}
    for item in recommendations:
        target_path, source_path = str(item.get('target') or ''), str(item.get('selected') or '')
        if not target_path or not source_path: continue
        current = tree
        for part in target_path.split('.'): current = current.setdefault(part, {})
        current['__mapping__'] = item
    def key(value: str): return value if re.fullmatch(r'[A-Za-z_$][\w$-]*', value) else json.dumps(value)
    def selector(base: str, path: str):
        value = base
        for part in path.split('.') if path else []:
            value += f'.{part}' if re.fullmatch(r'[A-Za-z_$][\w$-]*', part) else f'[{json.dumps(part)}]'
        return value
    def render(nodes: dict, indent=0, source_repeat='', target_prefix=''):
        lines = []
        for name, child in nodes.items():
            if name == '__mapping__': continue
            target_path = f'{target_prefix}.{name}'.strip('.')
            mapping = child.get('__mapping__')
            children = {item_name:item for item_name,item in child.items() if item_name != '__mapping__'}
            if children:
                repeated = next((item for item in recommendations if item.get('targetRepeatPath') == target_path and item.get('selected')), None)
                if repeated and repeated.get('sourceRepeatPath'):
                    nested = render(children, indent + 2, str(repeated['sourceRepeatPath']), target_path)
                    value = f"{selector('payload', str(repeated['sourceRepeatPath']))} map (item) -> {{\n{nested}\n{' ' * (indent + 2)}}}"
                else: value = "{\n" + render(children, indent + 2, source_repeat, target_path) + "\n" + ' ' * (indent + 2) + "}"
            elif mapping:
                selected = str(mapping.get('selected') or '')
                relative = selected[len(source_repeat):].lstrip('.') if source_repeat and selected.startswith(source_repeat) else ''
                value = selector('item', relative) if relative else selector('payload', selected)
            else: value = 'null'
            lines.append(' ' * (indent + 2) + f'{key(name)}: {value}')
        return ',\n'.join(lines)
    body = '{\n' + (render(tree) if tree else '  result: payload') + '\n}'
    return {
        'script': '%mina 2.0\noutput application/json\n---\n' + body,
        'recommendations': recommendations,
        'reviewRequired': True,
    }

class SchedulePreviewRequest(BaseModel):
    expression: str = Field(min_length=1, max_length=256)
    after: datetime | None = None
    count: StrictInt = Field(default=10, ge=1, le=25)
    timezone: str = Field(default='UTC', max_length=64)


@app.post('/api/schedule-preview')
async def schedule_preview(payload: SchedulePreviewRequest):
    start = payload.after if payload.after is not None else datetime.now(timezone.utc)
    try:
        result = preview_cron(payload.expression, start, payload.count, payload.timezone)
    except (ValueError, OverflowError) as error:
        raise HTTPException(400, str(error)) from error
    return {**result, 'after': start.isoformat()}


@app.post('/api/conditions/evaluate')
def evaluate_condition(payload: dict):
    expression, supplied = str(payload.get('expression','')), payload.get('context') or {}
    try:
        from types import SimpleNamespace
        from .models import CustomFunction

        if not isinstance(supplied, dict):
            raise ValueError('Sample context must be a JSON object')
        functions = payload.get('custom_functions') or []
        if not isinstance(functions, list):
            raise ValueError('Project functions must be a list')
        context = {key: supplied.get(key, {}) for key in
                   ('last', 'input', 'properties', 'vars', 'activities', 'tasks', 'context', 'attributes')}
        context['project'] = SimpleNamespace(custom_functions=[CustomFunction.model_validate(item) for item in functions])
        if payload.get('bw_xpath'):
            from .models import Transition
            edge = Transition(id='preview', source='preview', target='output', type='success_condition',
                              condition=expression, bw_xpath=payload['bw_xpath'])
            result = bool(runtime.eligible_success_transitions([edge], context))
        else:
            result = bool(runtime.condition(expression, context))
        return {'result': result, 'expression': expression}
    except Exception as exc: raise HTTPException(400, f'Condition evaluation failed: {exc}')

@app.get('/api/projects/{project_id}/http-docs/postman')
def download_http_collection(project_id: str, environment: str='local', task_id: str | None=None):
    require_studio_environment(environment)
    """Studio download uses project access; saved API credentials are never exported."""
    from .http_server import listener_config
    from .api_docs import generate_openapi,postman_collection,public_base
    item=get_project(project_id)
    if not item:raise HTTPException(404,'Project not found')
    selected=next((task for task in item.tasks if task.id==(task_id or item.active_task_id)),None)
    if not selected:raise HTTPException(404,'Process not found')
    events=effective_event_activities(selected.activities,selected.transitions)
    event=next((value for value in events if value.type in ('rest','http_listener') and value.config.get('operation') in INBOUND_OPERATIONS),None)
    if not event:raise HTTPException(400,'Select a hosted HTTP or REST process')
    properties=_environment_values(item,environment);context={'properties':properties,'input':{},'last':{},'vars':{},'context':{},'project':item}
    routes=[((task.id,starter.id),listener_config(_resolved_resource_config(item,starter,properties),runtime.resolve(starter.config,context))) for task,starter in _http_listener_members(item,selected,event)]
    base=public_base(routes[0][1]);spec=generate_openapi(routes,base,item.name)
    return JSONResponse(postman_collection(spec,base),headers={'Content-Disposition':'attachment; filename="MINA-API.postman_collection.json"','Cache-Control':'no-store'})

@_execution_endpoint(app.post('/api/projects/{project_id}/debug'))
async def start_debug(project_id: str, http_request: Request, request: DebugRequest):
    require_studio_environment(request.environment)
    key = _execution_key(project_id)
    if key == project_id and _batch_active(project_id):
        raise HTTPException(409, 'Stop the current execution batch before starting another task.')
    item = await asyncio.to_thread(get_project, project_id)
    if not item: raise HTTPException(404, 'Project not found')
    return await _debug_loaded(item, http_request, request)


async def _debug_loaded(item: Project, http_request: Request, request: DebugRequest):
    project_id = item.id
    key = _execution_key(project_id)
    if key == project_id and _batch_active(project_id):
        raise HTTPException(409, 'Stop the current execution batch before starting another task.')
    require_library_bindings(item, request.environment, request.task_id or item.active_task_id)
    require_configured_transports(item, request.task_id or item.active_task_id, request.environment)
    for session_id,state in list(debugger.sessions.items()):
        if state['project'].id != project_id or state.get('_executionKey', project_id) != key or state.get('stopRequested'):
            continue
        # Studio shows one debug session per project and replaces it on a new start. An
        # earlier session left paused would otherwise keep its job context, open JDBC
        # transactions and unacknowledged deliveries until the runtime restarts.
        abandoned = key == project_id and state.get('status') not in ('completed', 'failed', 'stopped', 'stopping')
        if state.get('httpHandler'):
            await _stop_debug_session(session_id)
        elif abandoned:
            await _stop_debug_session(session_id, release_listener=bool(state.get('listenerMode')))
    running = active_runs.get(key)
    if running is not None and not running.done() and not any(
            state['project'].id == project_id and state.get('_executionKey', project_id) == key
            and state.get('status') not in ('completed', 'failed', 'stopped') for state in debugger.sessions.values()):
        # A Run (or its listener) still owns this project; Debug would orphan it.
        raise HTTPException(409, 'Stop the current Run before starting the debugger.')
    task_id = request.task_id or item.active_task_id
    properties = {prop.key: prop.value for prop in item.properties.get(request.environment, [])}
    try:
        mocks = None
        if request.mock_suite:
            from .mypyunit import debug_mock_table
            mocks = debug_mock_table(item, request.mock_suite, request.mock_case)
        mock_label = (f'{request.mock_suite} case {request.mock_case}' if request.mock_case else request.mock_suite) if mocks else ''
        view = debugger.start(item, task_id, request.input, {resource.id:resource for resource in item.resources}, properties, request.breakpoints, request.environment, request.breakpoint_conditions, request.watches, request.pause_on_error, request.capture_trace,
                              breakpoint_rules=[rule.model_dump() for rule in request.breakpoint_rules], test_mode=request.test_mode,
                              mocks=mocks, mock_only=request.mock_only, mock_label=mock_label, pause_error_types=request.pause_error_types,
                              task_properties=request.task_properties)
        debugger.sessions[view['sessionId']].update(_executionKey=key, _retainForBatch=key != project_id,
                                                    pauseOnUnhandled=bool(request.pause_on_unhandled))
        if request.test_mode:
            test_state = debugger.sessions[view['sessionId']]
            test_state.update(listenerMode=False, status='paused', pauseReason='activity-testing')
            test_state['logs'][:] = [entry for entry in test_state['logs'] if entry.get('kind') != 'listener']
        task = next(value for value in item.tasks if value.id == task_id)
        diagnostics = _startup_diagnostics(item, task, {resource.id: resource for resource in item.resources}, properties, request.environment, 'DEBUG')
        endpoints = [] if request.test_mode else _listener_endpoints(item, task, request.environment, str(http_request.base_url).rstrip('/'))
        events = effective_event_activities(task.activities, task.transitions)
        event = events[0] if len(events) == 1 else None
        http_debug=bool(event and event.type in ('http_listener','rest','soap') and not request.test_mode and event.config.get('operation') in INBOUND_OPERATIONS)
        if http_debug:
            endpoints=[endpoint for selected,_ in _http_listener_members(item,task,event) for endpoint in _listener_endpoints(item,selected,request.environment,str(http_request.base_url).rstrip('/'))]
        if event and _is_continuous_event(event) and not request.test_mode:
            endpoints = [_event_subscription(item, task, event, request.environment)]
        state = debugger.sessions[view['sessionId']]
        state['historyOutputs'] = request.retain_history_input
        state['historyReplay'] = execution_history.replay_input(request.input, enabled=request.retain_history_input,
                                                               capture=request.capture_trace, debugTestMode=request.test_mode,
                                                               taskProperties=request.task_properties)
        state['endpoints'] = endpoints
        state['logs'][:] = diagnostics + _lifecycle_logs(item, endpoints) + state['logs']
        _publish_runtime_state(project_id, status=state['status'], logs=state['logs'], endpoints=endpoints,
                               environment=request.environment, clear_outputs=True)
        await _persist_debug_logs(state)
        if http_debug:
            from .debug_http import HTTPDebugBridge
            state.update(listenerMode=True,status='listening',pauseReason='event-listener')
            bridge=HTTPDebugBridge(debugger,state)
            state['httpHandler']=bridge
            try:await _start_http_listener(item,task,event,request.environment,bridge)
            except BaseException:
                await debugger.stop(state['id'])
                raise
        elif event and _is_continuous_event(event) and not request.test_mode:
            _start_continuous_listener(item, task, event, request.environment, view['sessionId'])
        elif not request.test_mode and not request.pause_at_entry and not (
                request.breakpoints or request.breakpoint_conditions or request.breakpoint_rules):
            # Without breakpoints, run to the end in the background. This lets
            # the Studio poll the debug session and paint each activity or
            # parallel branch while it executes instead of receiving only the
            # final snapshot. With breakpoints the session waits at entry for
            # Continue or Step, which API clients rely on.
            session_id = view['sessionId']
            state['status'] = 'running'

            async def finish_debug_session():
                try:
                    await debugger.action(session_id, 'continue')
                finally:
                    current = debugger.sessions.get(session_id)
                    if current:
                        await _persist_debug_logs(current)
                    debug_runs.pop(session_id, None)

            debug_runs[session_id] = asyncio.create_task(finish_debug_session())
        return debugger.view(state)
    except (ValueError,RuntimeError,OSError) as exc: raise HTTPException(400, str(exc))

class RunBatchRequest(BaseModel):
    mode: Literal['run']
    tasks: list[SubtaskRunRequest | RunRequest] = Field(min_length=2, max_length=50)


class DebugBatchRequest(BaseModel):
    mode: Literal['debug']
    tasks: list[DebugRequest] = Field(min_length=2, max_length=50)


def _batch_task_status(row: dict) -> str:
    if row['status'] in terminal_execution_states:
        return row['status']
    session = debugger.sessions.get(row.get('sessionId'))
    status = session['status'] if session else row['status']
    if status == 'listening':
        listener = active_runs.get(row['key'])
        if not listener:
            return 'completed'
        if listener.done():
            return 'stopped' if listener.cancelled() else 'failed' if listener.exception() else 'completed'
    return status


def _discard_batch(project_id: str) -> None:
    batch = execution_batches.pop(project_id, None)
    if not batch:
        return
    for row in batch['tasks'].values():
        runtime_states.pop(row['key'], None)
        active_runs.pop(row['key'], None)
        session_id = row.get('sessionId')
        if session_id:
            debugger.sessions.pop(session_id, None)


async def _execute_batch_task(snapshot: Project, http_request: Request, request, row: dict, mode: str):
    project_id = snapshot.id
    token = execution_owner.set((project_id, row['key']))
    row['status'] = 'starting' if mode == 'debug' else 'running'
    try:
        # Use the revision that passed batch preflight. Each launch owns its
        # mutable activity configs even if Studio saves a new revision meanwhile.
        item = await asyncio.to_thread(snapshot.model_copy, deep=True)
        if mode == 'debug':
            view = await _debug_loaded(item, http_request, request)
            row['sessionId'] = view['sessionId']
        else:
            view = await _run_loaded(item, http_request, request)
            if request.test_subtask:
                row['output'] = view.get('output')
        row['status'] = view['status']
    except asyncio.CancelledError:
        row['status'] = 'stopped'
        raise
    except Exception as error:
        row['error'] = str(error.detail if isinstance(error, HTTPException) else error)
        try:
            for session_id, state in list(debugger.sessions.items()):
                if state.get('_executionKey') == row['key']:
                    await _stop_debug_session(session_id)
                    row['sessionId'] = session_id
        finally:
            row['status'] = 'failed'
    finally:
        shared = execution_batches.get(project_id, {}).get('listeners', {}).get(row['key'])
        if shared:
            shared.leave(request.task_id)
        execution_owner.reset(token)


def _batch_token(project_id: str, batch: dict, selected: str | None):
    row = batch['tasks'].get(selected)
    if not row:
        return None
    session = debugger.sessions.get(row.get('sessionId'))
    shown = debugger.state_token(session) if session else None if runtime.execution_snapshot(project_id, selected) else _run_token(row['key'])
    if not shown:
        return None
    hosted = [(debugger.sessions.get(item.get('sessionId')) or runtime_states.get(item['key'], {})).get('endpoints') for item in batch['tasks'].values()]
    seen = (batch['id'], selected, shown, _batch_active(project_id), hosted,
            [(_batch_task_status(item), item.get('error')) for item in batch['tasks'].values()])
    return hashlib.sha256(repr(seen).encode('utf-8', 'replace')).hexdigest()[:24]


def _batch_view(project_id: str, batch: dict, selected: str | None = None) -> dict:
    rows = []
    hosted = {}
    view = None
    for task_id, row in batch['tasks'].items():
        status = _batch_task_status(row)
        if status not in terminal_execution_states:
            # Each task hosts its own endpoints; Studio lists them all, whichever task is selected.
            source = debugger.sessions.get(row.get('sessionId')) or runtime_states.get(row['key'], {})
            for endpoint in source.get('endpoints') or ():
                hosted.setdefault((endpoint.get('taskId'), endpoint.get('activityId')), {**endpoint, 'taskName': row['name'], 'taskStatus': status})
        rows.append({'taskId': task_id, 'name': row['name'], 'packagePath': row['packagePath'],
                     'status': status, 'error': row.get('error')})
        if task_id == selected:
            session = debugger.sessions.get(row.get('sessionId'))
            state = runtime_states.get(row['key'], {})
            view = debugger.view(session) if session else {
                field: state[field] for field in ('logs', 'endpoints', 'activityOutputs', 'taskOutputs') if field in state
            }
            if state.get('lastExecution') and not session:
                latest = state['lastExecution']
                view['lastExecution'] = {field: latest[field] for field in ('correlationId', 'startedAt', 'endedAt', 'durationMs')}
            if batch['mode'] == 'run' and status not in terminal_execution_states:
                snapshot = runtime.execution_snapshot(project_id, task_id)
                if snapshot:
                    view.update(snapshot)
            view['status'] = status
            if row.get('error'):
                view['logs'] = [*view.get('logs', []), {'level': 'ERROR', 'kind': 'runtime', 'message': row['error']}]
            if row['subtask']:
                view.update(subtaskTest=True, output=row.get('output'))
    return {'id': batch['id'], 'mode': batch['mode'], 'active': _batch_active(project_id), 'tasks': rows, 'view': view,
            'endpoints': list(hosted.values()), 'stateToken': _batch_token(project_id, batch, selected)}


@_execution_endpoint(app.get('/api/projects/{project_id}/active-execution'))
async def active_execution(project_id: str):
    """What is still running for a project, so that a refreshed browser can show it and stop it."""
    batch = execution_batches.get(project_id)
    if batch and _batch_active(project_id):
        return {'batch': _batch_view(project_id, batch)}
    session = next((state for state in reversed(list(debugger.sessions.values()))
                    if state['project'].id == project_id and not state.get('_retainForBatch')
                    and state['status'] in ('paused', 'running', 'listening')), None)
    if session:
        return {'debug': debugger.view(session), 'environment': session.get('environment')}
    if runtime_states.get(project_id, {}).get('status') == 'listening':
        return {'run': await runtime_state(project_id, 'live')}
    return {}


@app.post('/api/projects/{project_id}/execution-batch', status_code=202)
async def launch_execution_batch(project_id: str, http_request: Request,
                                 request: Annotated[RunBatchRequest | DebugBatchRequest, Field(discriminator='mode')]):
    item = await asyncio.to_thread(get_project, project_id)
    if not item:
        raise HTTPException(404, 'Project not found')
    tasks = {task.id: task for task in item.tasks if not task.library_origin}
    task_ids = [launch.task_id for launch in request.tasks]
    if len(set(task_ids)) != len(task_ids) or any(task_id not in tasks for task_id in task_ids):
        raise HTTPException(400, 'Select different runnable tasks from this project.')
    environment = request.tasks[0].environment
    require_studio_environment(environment)
    if any(launch.environment != environment for launch in request.tasks) or environment not in item.properties:
        raise HTTPException(400, 'Select one available environment for the execution batch.')
    properties = _environment_values(item, environment)
    context = {'properties': properties, 'input': {}, 'last': {}, 'vars': {}, 'context': {}}
    # Starters on the same host and port share one server, which routes by path and method.
    http_ports = {}
    mllp_ports = {}
    sap_binds = {}
    for launch in request.tasks:
        task = tasks[launch.task_id]
        require_library_bindings(item, environment, task.id)
        require_configured_transports(item, task.id, environment)
        if request.mode == 'run' and launch.test_subtask != (task.kind == 'subtask'):
            raise HTTPException(400, f'{task.name}: launch mode does not match the task type.')
        if launch.test_subtask or isinstance(launch, DebugRequest) and launch.test_mode:
            continue
        for event in effective_event_activities(task.activities, task.transitions):
            if event.type in ('http_listener', 'rest', 'soap') and event.config.get('operation') in INBOUND_OPERATIONS:
                from .api_docs import methods_for
                from .http_server import default_listener_host, listener_config, route_shape
                config = listener_config(_resolved_resource_config(item, event, properties), runtime.resolve(event.config, context))
                bind = int(config.get('port') or 8080)
                host = str(config.get('host') or default_listener_host())
                if bind in mllp_ports:
                    raise HTTPException(409, f'{task.name} and {mllp_ports[bind]} use port {bind}. Select separate ports.')
                group = http_ports.setdefault(bind, {'host': host, 'names': {}, 'routes': {}})
                if group['host'] != host:
                    raise HTTPException(409, f'{task.name} and {next(iter(group["names"].values()))} use HTTP port {bind} with different host names. Use one connection for both, or separate ports.')
                for method in methods_for(config):
                    route = route_shape(config['path']), method
                    other = group['routes'].setdefault(route, task.name)
                    if other != task.name:
                        raise HTTPException(409, f'{task.name} and {other} both answer {method} {config["path"]} on port {bind}. Change the path or the method of one of them.')
                group['names'][task.id] = task.name
            elif event.type == 'basic' and event.config.get('operation') == 'mllp_receive':
                bind = str(runtime.resolve(event.config, context).get('port') or '')
                if bind.isdigit():
                    bind = int(bind)
                    other = mllp_ports.get(bind) or next(iter(http_ports.get(bind, {}).get('names', {}).values()), None)
                    if other:
                        raise HTTPException(409, f'{task.name} and {other} use port {bind}. Select separate ports.')
                    mllp_ports[bind] = task.name
            elif event.type == 'sap' and _is_continuous_event(event):
                config = {**_resolved_resource_config(item, event, properties), **runtime.resolve(event.config, context)}
                bind = tuple(str(config.get(field) or '').strip().lower() for field in ('gatewayHost', 'gatewayService', 'programId'))
                if bind in sap_binds:
                    raise HTTPException(409, f'{task.name} and {sap_binds[bind]} use the same SAP listener registration.')
                sap_binds[bind] = task.name
    active = active_runs.get(project_id)
    if _batch_active(project_id) or (active and not active.done()) or _single_debug_active(project_id):
        raise HTTPException(409, 'Stop the current project execution before launching another batch.')
    _discard_batch(project_id)
    batch = {'id': str(uuid4()), 'mode': request.mode, 'tasks': {}, 'listeners': {}}
    execution_batches[project_id] = batch
    shared = {task_id: listener for group in http_ports.values() if len(group['names']) > 1
              for listener in [SharedListener(group['names'])] for task_id in group['names']}
    for index, launch in enumerate(request.tasks):
        task = tasks[launch.task_id]
        row = {'key': f"batch:{batch['id']}:{index}", 'name': task.name, 'packagePath': task.package_path,
               'status': 'starting', 'subtask': launch.test_subtask}
        batch['tasks'][launch.task_id] = row
        if task.id in shared:
            batch['listeners'][row['key']] = shared[task.id]
        row['launch'] = asyncio.create_task(_execute_batch_task(item, http_request, launch, row, request.mode))
    return _batch_view(project_id, batch)


@_execution_endpoint(app.get('/api/projects/{project_id}/execution-batch/{batch_id}'))
async def execution_batch_state(project_id: str, batch_id: str, task_id: str | None = None, known: str | None = None):
    batch = execution_batches.get(project_id)
    if not batch or batch['id'] != batch_id:
        raise HTTPException(404, 'Execution batch is no longer available.')
    if known and _batch_token(project_id, batch, task_id) == known:
        _touch_debug_session(debugger.sessions.get(batch['tasks'][task_id].get('sessionId')))
        return _unchanged()
    return _batch_view(project_id, batch, task_id)


@app.post('/api/debug/{session_id}/input-cases')
async def debug_input_cases(session_id: str, request: DebugInputCasesRequest):
    from lxml.etree import Error as XmlError
    from .debug_fixtures import task_input_suite
    state = debugger.sessions.get(session_id)
    if not state:
        raise HTTPException(404, 'Debug session not found')
    project = state['project']
    task = next((item for item in project.tasks if item.id == request.task_id), None)
    if not task:
        raise HTTPException(404, 'Task not found')
    try:
        saved = [case.model_dump() for case in request.cases] if request.cases is not None else None
        return await asyncio.to_thread(task_input_suite, project, task, saved)
    except (ValueError, TypeError, XmlError, MinaFault) as error:
        raise HTTPException(422, str(error)) from None


@_execution_endpoint(app.post('/api/debug/{session_id}/action'))
async def debug_action(session_id: str, request: DebugAction):
    _touch_debug_session(debugger.sessions.get(session_id))
    try:
        if request.action == 'stop':
            return await _stop_debug_session(session_id)
        try:
            view = await debugger.action(session_id, request.action, request.model_dump(exclude={'action'}, exclude_unset=True))
        except asyncio.CancelledError:
            # Stop cancels the driver, which for a held Continue is this request.
            # Answer with the stopped session instead of aborting the response.
            stopped = debugger.sessions.get(session_id)
            current = asyncio.current_task()
            if not stopped or not stopped.get('stopRequested') or current is None or not hasattr(current, 'uncancel'):
                raise
            current.uncancel()
            # Stop is still waiting for this driver to finish, so do not wait for it here.
            return debugger.view(stopped)
        state = debugger.sessions[session_id]
        pending = state.get('pendingSapDelivery')
        if pending and state.get('status') in ('listening', 'failed', 'stopped'):
            if not pending.get('transport', {}).get('completed'):
                success = state.get('status') == 'listening' and not pending.get('transport', {}).get('eventFailed')
                sap_adapter.acknowledge_idoc(pending['listenerKey'], pending['deliveryId'], success)
            state.pop('pendingSapDelivery', None)
        await _persist_debug_logs(state)
        return view
    except ValueError as exc: raise HTTPException(404 if str(exc) == 'Debug session not found' else 400, str(exc))

@app.get('/api/debug/{session_id}/trace')
async def debug_trace(session_id: str, before: int | None = Query(None, gt=0),
                      thread: int | None = Query(None, gt=0), limit: int = Query(150, ge=1, le=500),
                      download: bool = False, job: int | None = Query(None, gt=0), faults_only: bool = False):
    state = debugger.sessions.get(session_id)
    if not state: raise HTTPException(404, 'Debug session not found')
    report = state['trace'].report(before, thread, limit, export=download, job=job, faults_only=faults_only)
    headers = {'Cache-Control': 'no-store'}
    if download:
        headers['Content-Disposition'] = 'attachment; filename="MINA-debug-trace.json"'
    return JSONResponse({'sessionId': session_id, 'status': state['status'], **report}, headers=headers)

@app.get('/api/debug/{session_id}')
def debug_state(session_id: str, known_pause: str | None = None, known: str | None = None):
    state = debugger.sessions.get(session_id)
    if not state: raise HTTPException(404, 'Debug session not found')
    _touch_debug_session(state)
    if known_pause and debugger.pause_token(state) == known_pause or known and debugger.state_token(state) == known:
        return _unchanged()
    return _execution_response(debugger.view(state))

HTTP_LISTENER_METHODS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS', 'TRACE', 'CONNECT']

def _configured_http_methods(activity) -> set[str]:
    configured = activity.config.get('methods', activity.config.get('method', ''))
    if isinstance(configured, list):
        values = configured
    else:
        values = str(configured).split(',')
    return {str(value).strip().upper() for value in values if str(value).strip()}

async def invoke_listener(project_id: str, listener_path: str, request: Request, environment: str = 'local'):
    if _batch_active(project_id):
        raise HTTPException(409, "Open the active task's preview URL from Execution task.")
    return await _invoke_listener(project_id, listener_path, request, environment)


async def invoke_batch_listener(project_id: str, task_id: str, listener_path: str, request: Request):
    batch = execution_batches.get(project_id)
    row = batch['tasks'].get(task_id) if batch else None
    if not row or batch.get('stopping') or _batch_task_status(row) not in ('listening', 'paused', 'running'):
        raise HTTPException(404, 'The selected task has no active batch listener.')
    session = debugger.sessions.get(row.get('sessionId'))
    state = session or runtime_states.get(row['key'], {})
    if not any(endpoint.get('type') in ('http_listener', 'rest', 'soap') for endpoint in state.get('endpoints', [])):
        raise HTTPException(404, 'The selected task has no active batch listener.')
    token = execution_owner.set((project_id, row['key']))
    try:
        return await _invoke_listener(project_id, listener_path, request, state.get('environment', 'local'),
                                      task_id=task_id)
    finally:
        execution_owner.reset(token)


for method in HTTP_LISTENER_METHODS:
    app.add_api_route('/api/listeners/{project_id}/{listener_path:path}', invoke_listener,
                      methods=[method], operation_id=f'preview_listener_{method.lower()}')
    app.add_api_route('/api/listener-tasks/{project_id}/{task_id}/{listener_path:path}', invoke_batch_listener,
                      methods=[method], operation_id=f'preview_batch_listener_{method.lower()}')


def _soap_text(request: Request, raw: bytes) -> str:
    from email.message import Message
    from .http_messages import xml_encoding
    media = Message(); media['content-type'] = request.headers.get('content-type', '')
    from .text_safety import decode_received
    return decode_received(raw, media.get_content_charset() or xml_encoding(raw, media.get_content_type()))


def _soap_preview_fault(request: Request, result) -> Response:
    """Return a generic SOAP fault. Execution logs stay in Studio and the project log."""
    run_id = str(getattr(result, 'run_id', '') or '')
    message = f'Integration execution failed. Run ID: {run_id}' if run_id else 'Integration execution failed.'
    headers = {'Cache-Control': 'no-store', 'X-MINA-Run-Id': run_id} if run_id else {'Cache-Control': 'no-store'}
    return _soap_preview_error(request, 500, message, headers)


def _soap_preview_error(request: Request, status: int, message: str, headers: dict | None = None) -> Response:
    from .http_listener import error_response
    body, media = error_response({'operation': 'service'}, status, message, request.headers.get('content-type', ''))
    return Response(body, status_code=status, media_type=media, headers=headers)


async def _invoke_listener(project_id: str, listener_path: str, request: Request, environment: str, *,
                           task_id: str | None = None):
    key = _execution_key(project_id)
    debug_state = next((state for state in debugger.sessions.values()
                        if state['project'].id == project_id and state.get('_executionKey', project_id) == key
                        and state.get('httpHandler') and not state.get('stopRequested')), None)
    live_routes = None
    snapshot = _http_snapshots.get(key)
    if debug_state:
        item = debug_state['project']
        environment = debug_state.get('environment', environment)
        live_routes = {(endpoint['taskId'], endpoint['activityId']) for endpoint in debug_state.get('endpoints', [])}
    elif snapshot and active_runs.get(key) is snapshot[0] and not snapshot[0].done():
        _, item, environment, live_routes = snapshot
    else:
        # Nothing is running, so this would execute the saved flow on demand.
        # Offer that only to Studio's own host names or an IP literal: a
        # DNS-rebinding page (Host: attacker.example) must not run any saved
        # project's flow and read its answer. Live listeners stay open to all.
        host = request.headers.get('host', '')
        if not (_trusted_studio_host(host, request.client.host if request.client else None) or _ip_literal_host(host)):
            raise HTTPException(404, 'No active listener for this project. Start the task in Studio first.')
        item = await asyncio.to_thread(get_project, project_id)
        if not item: raise HTTPException(404, 'Project not found')
    require_studio_environment(environment)
    request_path = '/' + listener_path
    starter_tasks = [task for task in item.tasks if task.kind == 'starter' and (task_id is None or task.id == task_id)]
    candidates = [(task, activity) for task in starter_tasks
                  for activity in effective_event_activities(task.activities, task.transitions)
                  if activity.type in ('http_listener', 'rest', 'soap')
                  and activity.config.get('operation') in (None, 'listen', 'receiver', 'service')
                  and (live_routes is None or (task.id, activity.id) in live_routes)]
    properties=_environment_values(item,environment)
    def configured_listener(activity):
        from .http_server import listener_config
        connection={**_resolved_resource_config(item,activity,properties),'_httpScope':item.id}
        configured=runtime.resolve(activity.config,{'properties':properties,'input':{},'last':{},'vars':{},'context':{},'project':item})
        return listener_config(connection,configured)
    from .api_docs import methods_for
    from .http_listener import decompressed, soap_input, wsdl_document, wsdl_requested
    from .http_security import api_key
    from .http_server import route_pattern, route_priority, route_shape
    resolved=[(task,activity,configured_listener(activity)) for task,activity in candidates]
    matching=[]
    for task,activity,cfg in resolved:
        pattern,names=route_pattern(cfg['path'])
        match=pattern.fullmatch(request_path)
        if match:
            matching.append((task,activity,cfg,dict(zip(names,match.groups()))))
    if matching:
        best_shape=min((route_shape(entry[2]['path']) for entry in matching),key=route_priority)
        matching=[entry for entry in matching if route_shape(entry[2]['path'])==best_shape]
    matched=next((entry for entry in matching if request.method in methods_for(entry[2]) or entry[1].type=='soap' and wsdl_requested(request.method,request.url.query)),None)
    if matched is None and request.method=='HEAD':
        matched=next((entry for entry in matching if 'GET' in methods_for(entry[2])),None)
    if matched is None:
        matched=next((entry for entry in matching if entry[1].type!='soap'),None)
    task, listener, effective, path_parameters = matched if matched else (None, None, {}, {})
    if not listener: raise HTTPException(404, f'No listener configured for {request.method} {request_path}')
    properties = {prop.key: prop.value for prop in item.properties.get(environment, [])}
    listener_cfg = _resolved_resource_config(item, listener, properties)
    from .http_transport import HTTPFault, authorize, boolean, number
    listener_cfg = {**listener_cfg, '_httpScope':item.id, **runtime.resolve(listener.config, {'properties': properties, 'input': {}, 'last': {}, 'vars': {}, 'context': {}, 'project': item})}
    if listener.type != 'soap':
        from .http_server import ListenerApp, listener_config,server_tls
        if server_tls(effective) and request.url.scheme!='https':return JSONResponse({'detail':'This connection requires HTTPS. Use the configured HTTPS endpoint.'},status_code=400)
        try:cfg=listener_config(listener_cfg,runtime.resolve(listener.config,{'properties':properties,'input':{},'last':{},'vars':{},'context':{},'project':item}))
        except HTTPFault as error:return JSONResponse({'detail':str(error)},status_code=error.status)
        async def handle_preview(metadata,payload):
            task_id,listener_id=metadata
            selected_task=next(value for value in item.tasks if value.id==task_id)
            if debug_state:return await debug_state['httpHandler'](metadata,payload)
            token = execution_owner.set((project_id, key)) if key != project_id else None
            try:
                resources={resource.id:resource for resource in item.resources}
                result=await runtime.run(selected_task,payload,resources,properties,listener_id,item,environment=environment)
                await _write_runtime_logs(item, environment, result.logs)
                combined_logs=list(runtime_states.get(key,{}).get('logs',[]))+result.logs
                _publish_runtime_state(project_id,status='listening' if result.status=='completed' else 'failed',logs=combined_logs[-500:],result=result,environment=environment)
                await _record_execution(execution_history.save_run, item, selected_task, environment, result)
                if result.status!='completed':raise RuntimeError('Integration execution failed')
                return result.output
            finally:
                if token is not None:
                    execution_owner.reset(token)
        preview_routes=[((selected.id,activity.id),resolved_cfg) for selected,activity,resolved_cfg in resolved if activity.type!='soap' and (resolved_cfg.get('host'),resolved_cfg.get('port'))==(effective.get('host'),effective.get('port'))]
        preview=ListenerApp(preview_routes,handle_preview,cfg,warm_workers=False)
        class ListenerResponse(Response):
            async def __call__(self,scope,receive,send):
                try:await preview({**scope,'path':request_path},receive,send)
                finally:preview.executor.shutdown(wait=False,cancel_futures=True)
        return ListenerResponse()
    raw_chunks=[];raw_size=0
    async for chunk in request.stream():
        raw_size+=len(chunk)
        if raw_size>number(listener_cfg,'maxRequestBodyBytes',64*1024**2,1):return _soap_preview_error(request,413,'HTTP request body limit exceeded')
        raw_chunks.append(chunk)
    raw=b''.join(raw_chunks)
    try:
        claims=await asyncio.to_thread(authorize,listener_cfg,request.method,request_path+('?' + request.url.query if request.url.query else ''),dict(request.headers),raw,False)
    except HTTPFault as error:
        return _soap_preview_error(request,error.status,str(error),{'WWW-Authenticate':'Basic realm="MINA"' if str(listener_cfg.get('authentication')).lower() in ('basic','ldap') else 'ApiKey' if str(listener_cfg.get('authentication')).lower()=='api key' else 'Bearer'})
    if wsdl_requested(request.method, request.url.query):
        try: document, media = await asyncio.to_thread(wsdl_document, effective)
        except HTTPFault as error: raise HTTPException(error.status, str(error)) from None
        return Response(document, headers={'content-type': media})
    try:
        raw = await asyncio.to_thread(decompressed, effective, request.headers, raw)
        soap = await asyncio.to_thread(soap_input, effective, {key.lower(): value for key, value in request.headers.items()}, raw, _soap_text(request, raw))
    except HTTPFault as error: return _soap_preview_error(request, error.status, str(error))
    try: body = json.loads(raw) if raw else None
    except (ValueError, UnicodeDecodeError): body = _soap_text(request, raw)
    payload = {'body': body, 'method': request.method, 'path': request_path, 'query': dict(request.query_params), 'headers': dict(request.headers), 'pathParameters': path_parameters, 'auth': claims, **soap}
    if str(listener_cfg.get('authentication') or '').lower() == 'api key':
        location, name, _ = api_key(listener_cfg)
        payload['query' if location == 'query' else 'headers'].pop(name if location == 'query' else name.lower() if location == 'header' else 'cookie', None)
    resources = {resource.id: resource for resource in item.resources}
    if debug_state:
        try: output = await debug_state['httpHandler']((task.id, listener.id), payload)
        except HTTPFault as error: return _soap_preview_error(request, error.status, str(error))
        except Exception: return _soap_preview_fault(request, None)
    else:
        result = await runtime.run(task, payload, resources, properties, listener.id, item, environment=environment)
        deployment = runtime_states.get(key, {})
        combined_logs = list(deployment.get('logs', [])) + result.logs
        append_project_logs(project_id, item.name, result.logs, _project_log_directory(item, environment))
        _publish_runtime_state(project_id, status='listening' if result.status == 'completed' else 'failed', logs=combined_logs[-500:], result=result, environment=environment)
        await _record_execution(execution_history.save_run, item, task, environment, result)
        if result.status == 'failed': return _soap_preview_fault(request, result)
        output = result.output
    response = _soap_preview_response(request, output)
    if boolean(effective.get('validateSoap')):
        from .soap_contract import check_reply
        problems = await asyncio.to_thread(check_reply, effective, bytes(response.body))
        if problems: return _soap_preview_error(request, 500, 'The service reply does not conform to its WSDL: ' + '; '.join(problems[:5]))
    return response


def _soap_preview_response(request: Request, output) -> Response:
    """Send a SOAP preview reply like the hosted listener: XML envelopes keep an XML media type."""
    from .json_exact import dumps_exact
    media = ('application/soap+xml; charset=utf-8'
             if request.headers.get('content-type', '').split(';', 1)[0].strip().lower() == 'application/soap+xml'
             else 'text/xml; charset=utf-8')
    if isinstance(output, dict) and output.get('__httpResponse'):
        body = output.get('body'); headers = output.get('headers') or {}; status = output.get('statusCode', 200)
    else:
        body, headers, status = output, {}, 200
    if isinstance(body, (dict, list)):
        content, media = dumps_exact(body, ensure_ascii=False, allow_nan=False).encode(), 'application/json'
    else:
        content = bytes(body) if isinstance(body, (bytes, bytearray)) else '' if body is None else str(body)
    response = Response(content, status_code=status,
                        media_type=None if any(str(key).lower() == 'content-type' for key in headers) else media)
    # Repeated values (for example Set-Cookie) are separate header lines.
    for key, value in headers.items():
        for item in value if isinstance(value, list) else [value]:
            response.headers.append(str(key), str(item))
    return response

STUDIO_MEDIA_TYPES = {
    '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css', '.json': 'application/json',
    '.map': 'application/json', '.svg': 'image/svg+xml', '.webp': 'image/webp', '.png': 'image/png',
    '.wasm': 'application/wasm', '.woff': 'font/woff', '.woff2': 'font/woff2', '.ico': 'image/x-icon',
    '.html': 'text/html', '.txt': 'text/plain', '.webmanifest': 'application/manifest+json',
}


def register_studio_media_types() -> None:
    """Serve Studio assets with fixed media types.

    On Windows, Python's ``mimetypes`` reads HKEY_CLASSES_ROOT and lets it
    override the built-in table. Editors and older tools often register
    ``.js`` as ``text/plain``; Chromium then refuses the Studio's module
    scripts and the packaged app opens on a blank page.
    """
    import mimetypes
    for extension, media_type in STUDIO_MEDIA_TYPES.items():
        mimetypes.add_type(media_type, extension)


register_studio_media_types()

static_candidates = [
    Path(os.environ['MINA_STATIC_DIR']).expanduser() if os.environ.get('MINA_STATIC_DIR') else None,
    Path(getattr(sys, '_MEIPASS', '')) / 'frontend' / 'dist' if getattr(sys, '_MEIPASS', None) else None,
    Path(__file__).parents[2] / 'frontend' / 'dist',
]
static_dir = next((candidate for candidate in static_candidates if candidate and candidate.exists()), Path('__missing_frontend_dist__'))
class StudioFiles(StaticFiles):
    """Windows refuses to look up names such as ``a:b`` or ``x|y``; they are missing files, not server errors."""

    def lookup_path(self, path: str):
        try:
            return super().lookup_path(path)
        except (OSError, ValueError):
            return '', None


if static_dir.exists(): app.mount('/', StudioFiles(directory=static_dir, html=True), name='studio')
