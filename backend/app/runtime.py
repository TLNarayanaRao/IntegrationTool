from __future__ import annotations
import asyncio, base64, copy, hashlib, importlib.util, json, logging, math, os, re, shlex, socket, sqlite3, sys, threading, traceback, uuid
from datetime import datetime, timezone
from collections import deque
from itertools import count
from contextlib import nullcontext
from contextvars import ContextVar
from pathlib import Path
from typing import Any
from weakref import WeakValueDictionary
from time import perf_counter, monotonic
from concurrent.futures import ThreadPoolExecutor, Future as ConcurrentFuture, wait as wait_futures
from .models import Activity, GroupDefinition, ProcessDefinition, Project, RunResult, Transition, effective_event_activities, find_schema, find_subtask, transport_placeholder_message
from .group_execution import MULTI_ROUTE_GROUPS, ROUTED_GROUPS, iteration_items, partition_routes, scope_fault_action, scope_variables
from .flow_intake import CronScheduleError, next_cron_time, schedule_zone
from .mapper import INPUT_OCCURRENCES, activity_group_focus, activity_occurrence_rules, _function_arguments, _relative_path, apply_function, evaluate_condition, fill_properties, get_path, has_linked_xsd, mapping_collection_path, mapping_group_identity, mapping_group_source, mapping_loop_bindings, mapping_source_parent, order_mapping_iterations, property_value, resolve_loop_focus, execute_async as execute_mapping_async
from .script_transform import ScriptTransformError
from .transform_engine import execute_activity_async as execute_transform_activity
from .sap import idoc_parser_config, idoc_parser_input, sap_adapter, sap_listener_owner, sap_settings, SapConfigurationError, uses_jidoc_library
from .snowflake import snowflake_adapter
from .jdbc import jdbc_adapter
from .amqp import amqp_adapter, receive_message as receive_amqp_message
from .java_bridge import JavaBridgeError, execute_jms, close_jms_senders, start_jms_listener, settle_jms_delivery, jms_message_body
from .mapping_literals import call_properties, mapped_boundary, merge_mapped_input, parse_literal, quoted_literal
from .runtime_lookups import snapshot as lookup_snapshot
from .mapper import LookupIndex, active_mapping_rules, input_mapping_fault
from .xml_names import translate_xml_order
from .retry_policy import ActivityCircuits, CircuitPlan, RetryPlan, outbound_activity, payload_text, resolve_advanced_settings
from .http_transport import request as http_request, merged as merge_http_config
from .message_state import operate as mediation_operation
from .observability import inject_messaging, instrument, messaging_carrier, trace_fields
from .google_pubsub import create_client as create_pubsub_client, project_id as pubsub_project_id, publisher_batch_delay
from .time_utils import log_timestamp
from .project_files import PREFIX as PROJECT_FILE, refuse_changes, resolve_file
from .data_formats import DataFormats
from .json_exact import dumps_exact, loads_exact
from .text_safety import plain_message
from .faults import MinaFault, RuntimeFault, configured_fault
from .flow_graph import parallel_plan, execute_parallel, snapshot_value
from .variable_state import SharedVariables, access_task_variable, declared_task_variables, initial_task_variables, shadowed_task_variables
from .tracked_fields import evaluate as evaluate_tracked_fields

class RuntimeErrorWithLogs(Exception): pass

# Sub Tasks waiting for one another. A task that calls itself without an end used
# to run until Python's own stack was exhausted, or for ever in Debug.
MAX_NESTED_CALLS = 100
_nested_calls = ContextVar('mina_nested_calls', default=0)


def check_nested_calls(depth, task):
    if depth > MAX_NESTED_CALLS:
        raise MinaFault(f'Sub Task {task.name} was not called: {MAX_NESTED_CALLS} Sub Tasks are already waiting for each other. '
                        'Check for a task that calls itself, directly or through another task, without a condition that ends it.',
                        fault_type='TASK_RECURSION')


def missing_subtask(tasks, reference):
    """Why a Call Sub Task found nothing to call."""
    message = f'Sub Task {reference!r} was not found'
    if not reference:
        return 'No Sub Task is selected'
    key = lambda value: '-'.join(str(value).split()).casefold()
    named = [task for task in tasks if not task.library_origin and reference in (task.id, task.name) or
             not task.library_origin and key(reference) in (key(task.name), key(f'{task.package_path}/{task.name}'))]
    if any(task.kind == 'starter' for task in named) and not any(task.kind == 'subtask' for task in named):
        return f'{message}: {named[0].name} is a Starter Task, which cannot be called'
    if len(named) > 1:
        places = ', '.join(sorted(f'{task.package_path}/{task.name}' for task in named))
        return f'{message}: {len(named)} tasks have this name. Use the package too: {places}'
    return message


class ParallelBranchFault(RuntimeErrorWithLogs):
    """A parallel branch failed; carries the branch fault so the parent job
    can route it (error group recovery / process Catch) once, at the fork."""

    def __init__(self, message: str, fault: dict | None = None, cause: BaseException | None = None):
        super().__init__(message)
        self.fault = fault
        self.fault_type = (fault or {}).get('type') or getattr(cause, 'fault_type', 'ParallelBranchFault')
        self.code = (fault or {}).get('code', '')
_NO_EVENT_OUTPUT = object()
# Resource/activity settings whose quoted values must never be unquoted.
_SECRET_CONFIG_KEY = re.compile(r'(?i)(password|passwd|passphrase|secret|private[-_]?key|credentials?|api[-_]?key|access[-_]?key|client[-_]?secret|token|sas[-_]?key)$')
# Containers whose keys are header/parameter/property names chosen by the user,
# not setting names: their values are ordinary expressions and keep the usual
# literal handling even when the header is called e.g. "X-Api-Key" or "Token".
_EXPRESSION_CONTAINERS = re.compile(r'(?i)(headers?|httpHeaders|requestHeaders|responseHeaders|query(params|parameters)?|'
                                    r'parameters|params|properties|dynamicProperties|attributes|inputMappings|mappings|'
                                    r'outputMappings|variables|body|data|message|payload)$')

def interpolation_text(value) -> str:
    """Render a value inside an interpolated string the way JSON spells it:
    true/false/null and compact JSON for objects and arrays, not Python repr."""
    if isinstance(value, str):
        return value
    if value is None or isinstance(value, (bool, dict, list, tuple)):
        try:
            return dumps_exact(value, ensure_ascii=False, separators=(',', ':'), default=str)
        except (TypeError, ValueError):
            return str(value)
    return str(value)


_HOST_NAME = socket.gethostname()


def correlation_for(payload, fallback):
    if isinstance(payload, dict):
        for key in ('correlationId', 'correlation_id'):
            value = payload.get(key)
            if value not in (None, ''):
                return str(value)
    return str(fallback)


def application_identity(project) -> dict[str, str]:
    """Which application a job belongs to, for logs shared by many applications."""
    packaging = getattr(project, 'packaging', None) or {}
    return {'applicationName': str(getattr(project, 'name', '') or ''),
            'applicationVersion': str(packaging.get('version') or ''),
            'hostName': _HOST_NAME}


_LOOP_TURN_SECONDS = 0.001  # how long a loop of quick activities may run before other work gets a turn
# Helper threads (files, logs, databases) need the interpreter for a moment many times per call. While a loop
# computes, each of those moments waits for this interval; Python's default of 5 ms adds up to seconds.
sys.setswitchinterval(min(sys.getswitchinterval(), 0.0005))


def passes_payload(activity) -> bool:
    """Steps that hand their input on unchanged and touch nothing else."""
    return activity.type == 'log' or activity.type == 'basic' and activity.config.get('operation') == 'empty'


def _property_path(path, ctx):
    """``connections.db.host`` is the short form of the property with that name."""
    return 'properties.' + path if path.startswith('connections.') and path in (ctx.get('properties') or {}) else path


class WorkflowRuntime(DataFormats):
    # Broker-rejected buffered Kafka publishes (reported after the activity returned).
    kafka_delivery_failures = 0
    STEP_LIMIT = 100000
    pubsub_delivery_failures = 0
    PUBLISH_FLUSH_SECONDS = 10.0  # how long a stop waits for queued Kafka and Pub/Sub sends

    def __init__(self):
        self.activity_circuits = ActivityCircuits()
        self.messages: dict[str, deque[dict]] = {}
        self._memory_delivery_order = count()
        self._kafka_offsets = {}
        self._pending_receives = set()
        self._pubsub_pending: set[ConcurrentFuture] = set()  # queued publishes without a result yet
        self.acknowledgements: dict[str, dict] = {}
        self.shared_variables = SharedVariables()
        self.group_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self.background_groups: WeakValueDictionary[tuple, asyncio.Semaphore] = WeakValueDictionary()
        self._publisher_lock = threading.Lock()
        self._publishers: dict[str, object] = {}
        self._publisher_operation_locks: dict[str, threading.Lock] = {}
        self._initialized_transactional_publishers: set[str] = set()
        self._kafka_executor = None
        self._kafka_transaction_executor = None
        self._kafka_pollers: dict = {}
        self._pubsub_executor = None
        self._jms_executor = None
        self._jms_receivers_used = False
        self._listener_clients: dict[tuple, Any] = {}
        self._listener_client_lock = threading.Lock()
        self._jms_delivery_listeners = {}
        self._jms_receive_locks = WeakValueDictionary()
        self._jms_requests = {}
        self._jms_waiters = {}
        self._jms_scope_id = uuid.uuid4().hex
        self._active_activity: dict[str, dict] = {}
        self._active_execution: dict[str, dict] = {}
        self.on_detached_result = None
        self._detached_runs: set[asyncio.Task] = set()
        # id(open transaction connection) -> its single dedicated worker thread.
        self._jdbc_transaction_workers: dict[int, ThreadPoolExecutor] = {}

    @classmethod
    def step_limit(cls, process):
        """Steps a job, a branch or a called Sub Task may take without completing a loop pass."""
        return max(cls.STEP_LIMIT, len(process.activities) * cls.STEP_LIMIT // 10)

    @staticmethod
    def _transaction_call(worker, function, *args):
        """Run blocking JDBC work on a transaction's own worker (keeps context variables)."""
        import contextvars
        from functools import partial
        context = contextvars.copy_context()
        return asyncio.get_running_loop().run_in_executor(worker, partial(context.run, function, *args))

    @staticmethod
    async def _run_to_end(work, limit: float = 30.0):
        """Await cleanup that a cancellation must not cut short, then report that cancellation.

        A job can be cancelled twice: a route timeout and Stop, or a second stop
        signal. The second one used to end the cleanup of the first, so a lock,
        a database session or a delivery stayed open. After ``limit`` seconds the
        cleanup goes on without its caller.
        """
        task = asyncio.ensure_future(work)
        cancelled, loop, deadline = None, asyncio.get_running_loop(), None
        while not task.done():
            try:
                await asyncio.wait((task,), timeout=None if deadline is None else max(0.0, deadline - loop.time()))
            except asyncio.CancelledError as error:
                cancelled = cancelled or error
            if cancelled is not None:
                deadline = deadline or loop.time() + limit
                if loop.time() >= deadline:
                    break
        if cancelled is None:
            return task.result()
        def report(done):
            if not done.cancelled() and done.exception() is not None:
                logging.getLogger(__name__).error('The cleanup of a cancelled job failed', exc_info=done.exception())
        task.add_done_callback(report)
        raise cancelled

    def active_activities(self, project_id: str) -> list[dict]:
        return [{key: value for key, value in activity.items() if key != 'since'} for activity in self._active_activity.values() if activity['projectId'] == project_id]

    def jobs_in_work(self, limit=200) -> list[dict]:
        """Every Task run in progress, the oldest first: names, ages and the current step, no business data."""
        now, rows = monotonic(), []
        for run_id, job in sorted(tuple(self._active_execution.items()), key=lambda item: item[1]['since'])[:limit]:
            step = self._active_activity.get(run_id)
            rows.append({'taskId': job['taskId'], 'task': job['taskName'], 'runId': run_id,
                         'runningSeconds': round(now - job['since'], 1),
                         **({'step': step['activityName'], 'stepSeconds': round(now - step['since'], 1)} if step else {})})
        return rows

    @staticmethod
    def slow_step_seconds() -> float:
        """MINA_SLOW_STEP_SECONDS: warn while a step is still running after this time; 0 or unset means never."""
        text = (os.environ.get('MINA_SLOW_STEP_SECONDS') or '').strip()
        try:
            value = float(text or 0)
            if math.isfinite(value) and value >= 0:
                return value
        except ValueError:
            pass
        raise ValueError(f'MINA_SLOW_STEP_SECONDS must be a number of seconds, 0 or more, not {text!r}')

    def _watch_step(self, limit, logs, process, activity, **details):
        """Warn while the step runs: after the limit, then each time the elapsed time has doubled."""
        loop, state = asyncio.get_running_loop(), {}

        def warn(elapsed):
            self.log(logs, 'WARN', f'{process.name} / {activity.name} is still running after {elapsed:g} seconds', activity.id,
                     kind='slowStep', taskId=process.id, activityName=activity.name, activityType=activity.type,
                     elapsedSeconds=elapsed, **details)
            state['timer'] = loop.call_later(elapsed, warn, elapsed * 2)
        state['timer'] = loop.call_later(limit, warn, limit)
        return lambda: state['timer'].cancel()

    def execution_snapshot(self, project_id: str, task_id: str | None = None) -> dict | None:
        # The response has one output tree. Its logs must belong to the same job.
        for run_id, job in self._active_execution.items():
            if job['projectId'] != project_id or (task_id is not None and job['taskId'] != task_id):
                continue
            tasks = {key: {**state, 'activities': dict(state.get('activities', {}))}
                     for key, state in job['tasks'].items()}
            return {'status': 'running', 'runId': run_id, 'correlationId': job.get('correlationId'),
                    'logs': [dict(entry) for entry in job['logs'][-1000:]],
                    'activityOutputs': dict(job['activities']), 'taskOutputs': tasks}
        return None

    async def drain_background(self, *, cancel=False):
        # A cancelled worker may itself schedule release of a late SDK delivery.
        loop = asyncio.get_running_loop()
        while True:
            pending = [job for job in self._detached_runs | self._pending_receives
                       if job.get_loop() is loop and job is not asyncio.current_task() and not job.done()]
            if not pending:
                return
            if cancel:
                for job in pending:
                    if job in self._detached_runs and not job.cancelling():
                        job.cancel()
            await asyncio.gather(*(asyncio.shield(job) for job in pending), return_exceptions=True)

    def jms_application_scope(self, project_id: str) -> str:
        """Stable across jobs, isolated across applications and runtime instances."""
        return f'mina-run:{self._jms_scope_id}:{project_id}'

    def close_application_senders(self, project_id: str):
        # A trimmed Python export can omit HTTP entirely. Only a loaded
        # transport can own clients that need closing.
        import sys
        transport = sys.modules.get(f'{__package__}.http_transport')
        if transport is not None:
            transport.close_clients(project_id)
        if self._jms_executor is not None or self._jms_receivers_used:
            # Persistent senders and the one-shot bridge JVMs of a blocking
            # receive or send: jobs use the application JMS scope, the listener
            # loop uses the project ID. A cancelled receive left its JVM running
            # until the receive timeout, still able to consume a message.
            from .java_bridge import terminate_execution_processes
            for scope in (self.jms_application_scope(project_id), project_id):
                terminate_execution_processes(scope)
        self.close_jms_delivery_listeners(project_id)

    def close_jms_delivery_listeners(self, project_id, debug_session_id=None):
        self.close_listener_clients(project_id, debug_session_id)
        for key in [key for key in tuple(self._jms_delivery_listeners) if (project_id is None or key[0] == project_id) and
                    (debug_session_id is None or key[1] == debug_session_id)]:
            if listener := self._jms_delivery_listeners.pop(key, None):
                try:
                    listener.close()
                except Exception:
                    logging.getLogger(__name__).exception('JMS listener shutdown failed')

    @staticmethod
    def _publisher_key(kind: str, config: dict) -> str:
        stamps = []
        if isinstance(config, dict):  # a publisher; a listener reads its files again when it reconnects
            for name, value in config.items():
                if isinstance(value, str) and value and str(name).lower().endswith(('location', 'file', 'path', 'keytab')):
                    try: stamps.append((str(name), os.stat(value).st_mtime_ns))  # a renewed certificate needs a new client
                    except (OSError, ValueError): pass
        text = json.dumps(config, sort_keys=True, default=str) + (repr(sorted(stamps)) if stamps else '')
        return f'{kind}:{hashlib.sha256(text.encode()).hexdigest()}'

    def _publisher(self, kind: str, config: dict, factory):
        """Reuse broker connections; never retain plaintext credentials in cache keys."""
        key = self._publisher_key(kind, config)
        with self._publisher_lock:
            client = self._publishers.get(key)
            if client is not None: return client, False
            # Unusual high-cardinality dynamic configurations do not grow the
            # process indefinitely; those extra clients remain one-shot.
            if len(self._publishers) >= 32: return factory(), True
            client = factory()
            self._publishers[key] = client
            return client, False

    def _discard_publisher(self, key: str, client):
        with self._publisher_lock:
            if self._publishers.get(key) is client:
                self._publishers.pop(key)
            self._initialized_transactional_publishers.discard(key)
            poller = self._kafka_pollers.pop(client, None)
        if poller is not None: poller.close()

    def _listener_client(self, ctx, kind: str, config, factory):
        """The broker client of one starter; it stays open until the starter stops."""
        metadata = ctx.get('context') or {}
        key = (getattr(ctx.get('project'), 'id', '') or 'standalone', metadata.get('debugSessionId'), str(ctx['_listenerLoop']),
               self._publisher_key(kind, config))
        with self._listener_client_lock:
            client = self._listener_clients.get(key)
            if client is None or client.closed:
                client = self._listener_clients[key] = factory()
            return client

    def close_listener_clients(self, project_id=None, debug_session_id=None, owner=None):
        """Close starter connections: of one starter loop (`owner`), one application, or all."""
        with self._listener_client_lock:
            keys = [key for key in self._listener_clients if (project_id is None or key[0] == project_id)
                    and (debug_session_id is None or key[1] == debug_session_id) and (owner is None or key[2] == owner)]
            clients = [self._listener_clients.pop(key) for key in keys]
        if owner is not None:
            clients += [self._jms_delivery_listeners.pop(key) for key in tuple(self._jms_delivery_listeners) if owner in key[2:]]
        for client in clients:
            try:
                client.close()
            except Exception:
                logging.getLogger(__name__).exception('A starter connection did not close cleanly')

    @staticmethod
    def listener_worker_count(kind: str, config: dict) -> int:
        """How many jobs a message starter runs at the same time (1 keeps the messages in order)."""
        field = {'kafka': 'consumerCount', 'ems': 'maxSessions', 'jms': 'maxSessions', 'pubsub': 'maxConcurrentMessages',
                 'basic': 'maxConcurrentMessages' if config.get('operation') == 'mllp_receive' else None}.get(kind)
        try:
            count = max(1, min(32, int(float(config.get(field) or 1)))) if field else 1
        except (TypeError, ValueError):
            return 1
        enabled = WorkflowRuntime.as_bool
        if kind == 'kafka' and (enabled(config.get('assignCustomPartition')) or config.get('partition') not in (None, '')):
            return 1  # every consumer would read the same partitions
        if kind in ('ems', 'jms') and not enabled(config.get('sharedSubscription')) and (
                'topic' in str(config.get('operation') or '') or str(config.get('messagingStyle') or '').lower() == 'topic'):
            return 1  # each subscriber would receive its own copy of every message
        return count

    def _publisher_operation_lock(self, kind: str, config: dict) -> tuple[str, threading.Lock]:
        key = self._publisher_key(kind, config)
        with self._publisher_lock:
            # Fixed stripes also serialize one-shot dynamic producers without
            # retaining every configuration fingerprint for the runtime lifetime.
            stripe = str(int(key.rsplit(':', 1)[1], 16) % 64)
            return key, self._publisher_operation_locks.setdefault(stripe, threading.Lock())

    def close_publishers(self):
        self.close_jms_delivery_listeners(None)
        # Capability-pruned exports without JMS must not import its native bridge.
        if self._jms_executor is not None or self._jms_receivers_used:
            try: close_jms_senders(force=True)
            except Exception: pass  # Still release the independently owned clients.
        with self._publisher_lock:
            executor, self._kafka_executor = self._kafka_executor, None
            transaction_executor, self._kafka_transaction_executor = self._kafka_transaction_executor, None
            pubsub_executor, self._pubsub_executor = self._pubsub_executor, None
            jms_executor, self._jms_executor = self._jms_executor, None
        if executor is not None:
            executor.shutdown(wait=True, cancel_futures=True)
        if transaction_executor is not None:
            transaction_executor.shutdown(wait=True, cancel_futures=True)
        if pubsub_executor is not None:
            pubsub_executor.shutdown(wait=True, cancel_futures=True)
        if jms_executor is not None:
            jms_executor.shutdown(wait=True, cancel_futures=True)
        with self._publisher_lock:
            clients = list(self._publishers.items())
            self._publishers.clear()
            pollers, self._kafka_pollers = list(self._kafka_pollers.values()), {}
            self._publisher_operation_locks.clear()
            self._initialized_transactional_publishers.clear()
        for poller in pollers: poller.close()
        # Queued sends were already reported as published. Give all clients together
        # some time to deliver them, and name what could not be delivered.
        log = logging.getLogger(__name__)
        publishers = [client for key, client in clients if not key.startswith(('kafka:', 'pubsub-receive:'))]
        for client in publishers:
            try: client.stop()  # sends the open batches, but does not wait for them
            except Exception: pass
        deadline = monotonic() + self.PUBLISH_FLUSH_SECONDS
        if publishers and (pending := list(self._pubsub_pending)):
            undelivered = len(wait_futures(pending, timeout=self.PUBLISH_FLUSH_SECONDS).not_done)
            if undelivered: log.error('%d queued Pub/Sub message(s) were not delivered before the connection closed', undelivered)
        for client in publishers:
            try: client.transport.close()
            except Exception: pass
        for key, client in clients:
            try:
                if key.startswith('kafka:'):
                    if undelivered := client.flush(max(1.0, deadline - monotonic())):
                        log.error('%d queued Kafka record(s) were not delivered before the connection closed', undelivered)
                elif key.startswith('pubsub-receive:'): client.close()
            except Exception: pass

    async def _publish_kafka_isolated(self, publish, transactional=False):
        # Receivers/JCo/JDBC may occupy the default asyncio executor for seconds.
        # Keep short Kafka enqueue operations off that shared blocking-I/O queue.
        # Transactions wait for the broker several times, so they have threads of their own.
        with self._publisher_lock:
            if transactional:
                if self._kafka_transaction_executor is None:
                    self._kafka_transaction_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix='mina-kafka-transaction')
                future = self._kafka_transaction_executor.submit(publish)
            elif self._kafka_executor is None:
                self._kafka_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix='mina-kafka')
            if not transactional:
                future = self._kafka_executor.submit(publish)
        return await asyncio.wrap_future(future)

    async def _publish_pubsub_isolated(self, publish):
        with self._publisher_lock:
            if self._pubsub_executor is None:
                self._pubsub_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix='mina-pubsub-send')
            future = self._pubsub_executor.submit(publish)
        return await asyncio.wrap_future(future)

    async def _publish_jms_isolated(self, config, destination, payload, options):
        """Keep sends off the shared executor occupied by blocking receivers.

        Bound concurrent JVM launches; preserve synchronous delivery confirmation
        and do not retry potentially delivered messages automatically.
        """
        queued = perf_counter()
        def publish():
            started = perf_counter()
            output = execute_jms(config, 'send', destination, payload, options)
            completed = perf_counter()
            return {**output, 'publishTiming': {
                'queueMs': round((started - queued) * 1000, 3),
                'bridgeMs': round((completed - started) * 1000, 3),
                'totalMs': round((completed - queued) * 1000, 3),
                **{key: output[key] for key in ('sessionWaitMs', 'providerSendMs') if key in output},
            }}
        with self._publisher_lock:
            if self._jms_executor is None:
                self._jms_executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix='mina-jms-send')  # one per bridge session
            future = self._jms_executor.submit(publish)
        return await asyncio.wrap_future(future)

    def register_acknowledgement(self, technology: str, message_id: str, callback=None, release=None) -> str:
        ack_id = f'{technology}:{message_id}:{uuid.uuid4()}'
        # A delivery is settled exactly once: whichever of confirm/release runs
        # first wins and the other becomes a no-op (no double nack/ack/count).
        settled = []

        def once(action):
            if action is None:
                return None
            def run():
                if settled:
                    return None
                settled.append(True)
                return action()
            return run

        self.acknowledgements[ack_id] = {'technology': technology, 'messageId': message_id, 'callback': once(callback),
                                        'release': once(release), 'created': log_timestamp(),
                                        'workflowManaged': technology in ('kafka', 'pubsub')}
        return ack_id

    @staticmethod
    def acknowledgement_handles(delivery):
        if not isinstance(delivery, dict):
            return ()
        return delivery.get('ackIds') or ([delivery['ackId']] if delivery.get('ackId') else [])

    def track_delivery(self, scope, delivery, *, managed=False):
        for handle in self.acknowledgement_handles(delivery):
            token = str(handle)
            pending = self.acknowledgements.get(token)
            if pending and (managed or pending.get('workflowManaged')) and 'deliveryScope' not in pending:
                pending['deliveryScope'] = scope
                scope.add(token)

    def take_acknowledgement(self, handle):
        token = str(handle)
        pending = self.acknowledgements.pop(token, None)
        if pending and (scope := pending.get('deliveryScope')) is not None:
            scope.discard(token)
        return pending

    @staticmethod
    def _settles_after_job(ctx) -> bool:
        """True when an "Auto" receipt should wait for the job outcome.

        Only the receipt that triggers the job (a listener/event activity, or
        the job's starter activity) is held until the job ends. Receives inside
        the job body (e.g. in a loop) commit/ack on receive as before, so a loop
        never re-reads its own uncommitted batch or stalls a group rebalance.
        Debug sessions keep acknowledge-on-receive.
        """
        return (ctx.get('_deliveryScope') is not None and bool(ctx.get('_eventReceive'))
                and not (ctx.get('context') or {}).get('debugSessionId'))

    def mark_deliveries_ended(self, scope):
        """The job is over. A receiver that answers its sender can now tell a failed job from an interrupted one."""
        for token in tuple(scope or ()):
            if pending := self.acknowledgements.get(token):
                pending['jobEnded'] = True

    async def confirm_auto_deliveries(self, scope):
        """Confirm the "Auto" acknowledgement deliveries a successful job received."""
        tokens = [token for token in tuple(scope) if (self.acknowledgements.get(token) or {}).get('autoConfirm')]
        errors = []
        for token in tokens:  # one failed confirm must not block the others
            try:
                await self.confirm_messages(token)
            except Exception as exc:
                errors.append(str(exc))
        if errors:
            raise RuntimeError('; '.join(errors))

    async def release_delivery_scope(self, scope):
        if tokens := tuple(token for token in tuple(scope or ()) if token in self.acknowledgements):
            await self._run_to_end(self.release_unconfirmed({'ackIds': tokens}))

    async def release_unconfirmed(self, delivery):
        handles = self.acknowledgement_handles(delivery)
        if len(handles) > 1:
            # A scope is an unordered set. In-memory redelivery prepends, so
            # requeue the newest first. Keep native callbacks in their input order.
            handles = sorted(handles, key=lambda token: self.acknowledgements.get(
                str(token), {}).get('memoryOrder', -1), reverse=True)
        for handle in handles:
            pending = self.take_acknowledgement(handle)
            if pending and pending.get('release'):
                try:
                    result = pending['release']()
                    if asyncio.iscoroutine(result):
                        await result
                except Exception:
                    logging.getLogger(__name__).exception('Could not release an unconfirmed delivery')

    async def confirm_messages(self, handles, *, owner=None) -> dict:
        handles = handles if isinstance(handles, list) else [handles]
        # Validate the complete list before committing the first delivery.
        tokens = [str(item) for item in handles if item]
        missing = 'ACKNOWLEDGEMENT_NOT_FOUND'
        if not tokens or len(tokens) != len(handles):
            raise RuntimeFault('Confirm Message requires nonempty acknowledgement handles', fault_type=missing)
        if len(set(tokens)) != len(tokens):
            raise RuntimeFault('Confirm Message received duplicate acknowledgement handles', fault_type=missing)
        if any(token not in self.acknowledgements for token in tokens):
            raise RuntimeFault('Acknowledgement handle was not found or was already confirmed', fault_type=missing)
        if owner is not None and any(self.acknowledgements[token].get('memoryOwner', owner) != owner
                                     for token in tokens):
            raise RuntimeFault('Acknowledgement belongs to a different project or environment', fault_type=missing)
        confirmed, technologies = [], []
        for handle in tokens:
            pending = self.take_acknowledgement(handle)
            if not pending: raise RuntimeFault(f'Acknowledgement handle {handle!r} was not found or was already confirmed', fault_type=missing)
            callback = pending.get('callback')
            if callback:
                # A delivery settles exactly once (see register_acknowledgement).
                # Every broker settle closes its own consumer/session in a finally
                # block, and an unconfirmed Kafka offset / Pub/Sub ack / JMS
                # session is redelivered by the broker, so a failed confirm is
                # not orphaned and must not be released a second time.
                result = callback()
                if asyncio.iscoroutine(result): await result
            confirmed.append(str(handle)); technologies.append(pending['technology'])
        return {'confirmed': True, 'count': len(confirmed), 'ackIds': confirmed, 'technologies': sorted(set(technologies))}

    def compile_groups(self, process: ProcessDefinition) -> dict[str, dict]:
        """Compile persisted group containers into executable graph boundaries."""
        if not process.groups:
            return {}
        outgoing = {}
        for edge in process.transitions:
            outgoing.setdefault(edge.source, []).append(edge)
        groups = {group.id: group for group in process.groups}
        children = {group_id: [] for group_id in groups}
        for group in process.groups:
            if group.parent_group_id: children[group.parent_group_id].append(group.id)

        def descendants(group_id: str) -> set[str]:
            result = set(groups[group_id].member_activity_ids)
            for child_id in children[group_id]: result.update(descendants(child_id))
            return result

        plans: dict[str, dict] = {}
        for group in process.groups:
            config = group.config or {}
            if group.type in ('if', 'while') and not str(config.get('condition') or '').strip():
                raise MinaFault(f'Loop {group.name} requires a boolean condition', fault_type='GROUP_VALIDATION')
            if group.type in ('iterate', 'for_each', 'parallel_for_each') and config.get('source') in (None, '') and config.get('collection') in (None, '') and not (group.type == 'for_each' and config.get('start') is not None and config.get('end') is not None):
                raise MinaFault(f'Loop {group.name} requires a collection expression', fault_type='GROUP_VALIDATION')
            if group.type == 'repeat' and not str(config.get('condition') or '').strip() and config.get('count') is None and config.get('iterations') is None:
                raise MinaFault(f'Loop {group.name} requires a Repeat Until True condition', fault_type='GROUP_VALIDATION')
            if group.type == 'repeat_on_error' and not (str(config.get('stopCondition') or '').strip() or config.get('resetOnRetry') is True):
                raise MinaFault(f'Loop {group.name} requires a Repeat-on-Error stop condition', fault_type='GROUP_VALIDATION')
            if group.type in ('scope', 'none', 'transaction_jdbc'):
                try: scope_variables(config)
                except ValueError as exc: raise MinaFault(f'{group.name}: {exc}', fault_type='GROUP_VALIDATION') from exc
                handlers = config.get('faultHandlers', [])
                if not isinstance(handlers, list) or any(not isinstance(handler, dict) or handler.get('action') not in ('continue', 'propagate')
                    or not isinstance(handler.get('types', []), list) or any(not isinstance(value, str) for value in handler.get('types', []))
                    for handler in handlers):
                    raise MinaFault(f'{group.name} has invalid scope fault handlers', fault_type='GROUP_VALIDATION')
            members = descendants(group.id)
            if not members: raise MinaFault(f'Loop {group.name} is empty', fault_type='GROUP_VALIDATION')
            internal_incoming = {edge.target for edge in process.transitions if edge.source in members and edge.target in members}
            entry_edges = [edge for edge in process.transitions if edge.source not in members and edge.target in members]
            external_entries = {edge.target for edge in entry_edges}
            entries = external_entries or (members - internal_incoming)
            exit_edges = [edge for edge in process.transitions if edge.source in members and edge.target not in members]
            for source_id in members:
                fanout = [edge for edge in outgoing.get(source_id, ()) if edge.target in members and edge.type == 'success']
                if len(fanout) > 1 and group.type not in ROUTED_GROUPS | {'pick_first'}:
                    targets = {edge.target for edge in fanout}
                    if not any(candidate.type in MULTI_ROUTE_GROUPS | {'pick_first'} and candidate.id != group.id
                               and targets <= descendants(candidate.id) <= members for candidate in process.groups):
                        raise MinaFault(f'Loop {group.name} contains an unscoped parallel fan-out; use a routing loop', fault_type='GROUP_UNSUPPORTED')
            # The group's exit is where its unconditional success path leaves.
            # A member's error transition out of the group is an exception exit
            # and a conditional transition out is a break: neither is a second exit.
            branching = {edge.source for edge in process.transitions
                         if edge.source in members and edge.target in members and edge.type != 'error'}
            exit_sources = {edge.source for edge in exit_edges if edge.type != 'error'
                            and not (edge.type in ('success_condition', 'success_no_match') and edge.source in branching)}
            terminal = {activity.id for activity in process.activities if activity.id in members and not any(edge.target in members for edge in outgoing.get(activity.id, ()))}
            if group.type not in MULTI_ROUTE_GROUPS | {'pick_first'} and not exit_sources and len(terminal) > 1:
                # Only breaks and error exits leave: the exit is the terminal member
                # with a success path out, if exactly one has one.
                leaving = {edge.source for edge in exit_edges if edge.type != 'error'}
                if len(terminal & leaving) == 1:
                    terminal = terminal & leaving
            exits = exit_sources or terminal
            if group.type in ('scope', 'none', 'transaction_jdbc') and any(handler['action'] == 'continue' for handler in config.get('faultHandlers', [])):
                if len(exit_edges) != 1 or exit_edges[0].type != 'success':
                    raise MinaFault(f'{group.name}: a continuing fault handler needs one unconditional exit transition', fault_type='GROUP_VALIDATION')
            if len(entries) != 1 and group.type not in MULTI_ROUTE_GROUPS | {'pick_first'}:
                raise MinaFault(f'Loop {group.name} must have exactly one entry activity; found {len(entries)}', fault_type='GROUP_VALIDATION')
            if len(exits) != 1 and group.type not in MULTI_ROUTE_GROUPS | {'pick_first'}:
                raise MinaFault(f'Loop {group.name} must have exactly one exit activity; found {len(exits)}', fault_type='GROUP_VALIDATION')
            plans[group.id] = {'group': group, 'members': members, 'entries': entries, 'entry': next(iter(entries)) if entries else None, 'exits': exits, 'exit': next(iter(exits)) if exits else None, 'exitEdges': exit_edges}
            if group.type in ROUTED_GROUPS:
                if any(activity.type == 'http_response' and activity.id in members for activity in process.activities):
                    raise MinaFault(f'{group.name}: send the HTTP response after the routes join', fault_type='GROUP_VALIDATION')
                if group.type == 'async' and group.parent_group_id:
                    raise MinaFault(f'{group.name}: a background loop must be top-level', fault_type='GROUP_VALIDATION')
                parent_id = group.parent_group_id
                while parent_id:
                    parent = groups[parent_id]
                    if parent.type in ('transaction_jdbc', 'critical_section'):
                        raise MinaFault(f'{group.name}: routed loops cannot run inside a transaction or critical section', fault_type='GROUP_VALIDATION')
                    parent_id = parent.parent_group_id
                destinations = {edge.target for edge in exit_edges}
                if len(destinations) != 1 or any(edge.type != 'success' for edge in exit_edges):
                    raise MinaFault(f'{group.name}: routes need one common unconditional continuation outside the loop', fault_type='GROUP_VALIDATION')
                route_entries = list(dict.fromkeys(edge.target for edge in entry_edges))
                if group.type in MULTI_ROUTE_GROUPS and (len(route_entries) < 2 or len({edge.source for edge in entry_edges}) != 1 or any(edge.type != 'success' for edge in entry_edges)):
                    raise MinaFault(f'{group.name}: connect at least two routes from one preceding activity using unconditional transitions', fault_type='GROUP_VALIDATION')
                try:
                    routes = partition_routes(route_entries or list(entries), members, process.transitions)
                    for _, route in routes:
                        if any((nested := descendants(child)) & route and not nested <= route for child in children[group.id]):
                            raise ValueError('Nested loops must stay within a single route')
                except ValueError as exc:
                    raise MinaFault(f'{group.name}: {exc}', fault_type='GROUP_VALIDATION') from exc
                if any(exit_sources.isdisjoint(route) for _, route in routes):
                    raise MinaFault(f'{group.name}: every route must connect to the continuation', fault_type='GROUP_VALIDATION')
                plans[group.id].update(routes=routes, continuation=destinations.pop())
        return plans

    @staticmethod
    def _property_default(ctx: dict, key: str, fallback):
        """An environment property used as a group default, or ``fallback`` when it is unset."""
        value = (ctx.get('properties') or {}).get(key)
        return fallback if value in (None, '') else value

    def _group_limit(self, group: GroupDefinition, cfg: dict, ctx: dict) -> int:
        """maxIterations; blank or 0 means the environment's advanced.groupMaxIterations (10000)."""
        default = self._property_default(ctx, 'advanced.groupMaxIterations', 10000)
        limit = self._group_number(group, 'maximum iterations', cfg.get('maxIterations'), ctx, default)
        if limit == 0:
            limit = self._group_number(group, 'maximum iterations', default, ctx, 10000)
        if limit < 1:
            raise MinaFault(f'{group.name}: maximum iterations must be at least 1', fault_type='GROUP_VALIDATION')
        return limit

    def _group_number(self, group: GroupDefinition, label: str, raw, ctx: dict, default, *, integer: bool = True):
        """A numeric group setting, or GROUP_VALIDATION naming the setting.

        Blank values use the default. Text such as "3" is accepted; text that is
        not a finite number fails as a typed group fault instead of ValueError."""
        value = self._named_setting(f'{group.name} {label}', lambda: self.resolve(raw, ctx)) if raw not in (None, '') else default
        if value in (None, ''):
            value = default
        try:
            if isinstance(value, bool):
                raise ValueError(value)
            if integer:
                try:
                    return int(value)
                except (TypeError, ValueError):
                    number = float(str(value).strip())
                    if not math.isfinite(number) or number != int(number):
                        raise ValueError(value) from None
                    return int(number)
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(value)
            return number
        except (TypeError, ValueError, OverflowError) as exc:
            kind = 'a whole number' if integer else 'a finite number'
            raise MinaFault(f'{group.name}: {label} must be {kind}; got {value!r}', fault_type='GROUP_VALIDATION') from exc

    @staticmethod
    def _group_ancestors(group: GroupDefinition, plans: dict[str, dict]) -> list[str]:
        result, current = [], group
        while current:
            result.append(current.id)
            current = plans.get(current.parent_group_id, {}).get('group') if current.parent_group_id else None
        return list(reversed(result))

    @staticmethod
    def _set_group_variable(state: dict, ctx: dict, name: str, value) -> None:
        if not name: return
        previous = state.setdefault('previousVariables', {})
        if name not in previous: previous[name] = (name in ctx['vars'], ctx['vars'].get(name))
        ctx['vars'][name] = value

    @staticmethod
    def _restore_group_variables(state: dict, ctx: dict) -> None:
        for name, (existed, value) in state.get('previousVariables', {}).items():
            if existed: ctx['vars'][name] = value
            else: ctx['vars'].pop(name, None)

    @staticmethod
    def _publish_group_context(state: dict, group: GroupDefinition, ctx: dict, current_element=None) -> None:
        details = {'id': group.id, 'name': group.name, 'type': group.type, 'iteration': state.get('iteration', 0) + 1}
        if current_element is not None: details['currentElement'] = current_element
        if group.type in ('while', 'repeat', 'for_each', 'iterate', 'repeat_on_error'):
            item = current_element if group.type in ('for_each', 'iterate') else ctx['vars'].get('currentElement')
            ctx.setdefault('_iterationFocus', {})[group.id] = (item, None, None, details['iteration'], None)
        ctx['context']['group'] = details

    @staticmethod
    def _named_setting(label: str, action):
        """Run one loop or transition expression; its failure names the setting, not only the value."""
        try:
            return action()
        except Exception as error:
            fault = input_mapping_fault(error, [(label, error)])
            if fault is None: raise
            raise fault from error

    async def _begin_group(self, plan: dict, ctx: dict) -> tuple[dict, bool]:
        # Keep condition expressions intact for the condition evaluator. Exact
        # value fields are resolved individually below.
        group, cfg = plan['group'], dict(plan['group'].config)
        state = {'id': group.id, 'iteration': 0, 'config': cfg, 'previousGroup': ctx['context'].get('group')}
        kind = group.type
        local_values = [(variable['name'], self._named_setting(f'{group.name} variable {variable["name"]}', lambda value=variable.get('value'): self.resolve(value, ctx)))
                        for variable in scope_variables(cfg)] if kind in ('scope', 'none', 'transaction_jdbc') else []
        should_run = True
        if kind in ('if', 'while'):
            expression = str(cfg.get('condition') or '')
            if not expression: raise MinaFault(f'{group.name} requires a condition', fault_type='GROUP_VALIDATION')
            if kind == 'while':
                self._set_group_variable(state, ctx, str(cfg.get('indexVariable') or 'index'), 1)
                self._set_group_variable(state, ctx, 'currentIndex', 1)
                self._publish_group_context(state, group, ctx)
            try:
                should_run = self._named_setting(f'{group.name} condition', lambda: self.condition(expression, ctx))
            except Exception:
                if kind == 'while':
                    await self._finish_group(state, plan, ctx, False)
                raise
        elif kind in ('for_each', 'iterate'):
            source_value = cfg.get('collection', cfg.get('source'))
            if kind == 'for_each' and source_value in (None, ''):
                start, end, increment = (self._group_number(group, key, cfg.get(key), ctx, 1) for key in ('start', 'end', 'increment'))
                if increment == 0: raise MinaFault(f'{group.name} increment cannot be zero', fault_type='GROUP_VALIDATION')
                source = range(start, end + (1 if increment > 0 else -1), increment)
            else:
                source = self._named_setting(f'{group.name} collection', lambda: self.resolve(source_value if source_value is not None else [], ctx))
            try: items = iteration_items(source, self._group_number(group, 'batch size', cfg.get('batchSize', 1), ctx, 1),
                                         require_array=cfg.get('requireArray') is True)
            except (TypeError, ValueError, OverflowError) as exc: raise MinaFault(f'{group.name}: {exc}', fault_type='GROUP_VALIDATION') from exc
            limit = self._group_limit(group, cfg, ctx)
            if len(items) > limit:
                # Reject before the first pass instead of after running `limit` bodies.
                raise MinaFault(f'{group.name} exceeded maxIterations={limit} ({len(items)} items)',
                                fault_type='GROUP_ITERATION_LIMIT')
            if self.as_bool(cfg.get('preservePayload', False)): state['entryPayload'] = snapshot_value(ctx['last'])
            state['items'] = items; should_run = bool(items)
            if should_run:
                current_name = str(cfg.get('currentElementName') or cfg.get('itemVariable') or 'currentElement')
                self._set_group_variable(state, ctx, current_name, items[0])
                self._set_group_variable(state, ctx, 'currentElement', items[0])
                self._set_group_variable(state, ctx, str(cfg.get('indexVariable') or 'index'), 1)
                self._set_group_variable(state, ctx, 'currentIndex', 1)
                state['currentElementName'] = current_name
            if self.as_bool(cfg.get('accumulateOutput', False)):
                state['accumulatedOutput'] = []
                accumulator = str(cfg.get('accumulatorVariable') or f'{group.id}Results')
                state['accumulatorVariable'] = accumulator
                # A declared Task Variable with the same name gets its value back
                # when the group ends; otherwise the collected list stays in vars.
                declared = {item.name for item in getattr(ctx.get('_process'), 'task_variables', ())}
                if accumulator in declared:
                    self._set_group_variable(state, ctx, accumulator, state['accumulatedOutput'])
                else:
                    ctx['vars'][accumulator] = state['accumulatedOutput']
        elif kind == 'repeat':
            state['count'] = max(0, self._group_number(group, 'count', cfg.get('count', cfg.get('iterations', 1)), ctx, 0)); should_run = True if cfg.get('condition') else state['count'] > 0
            self._set_group_variable(state, ctx, str(cfg.get('indexVariable') or 'index'), 1)
            self._set_group_variable(state, ctx, 'currentIndex', 1)
        elif kind == 'repeat_on_error':
            # Every attempt starts from the group's input, not the previous
            # attempt's fault document. resetOnRetry also restores variables.
            passed = ctx.get('_passedPayload')  # an activity record already holds a copy that never changes
            state['retryInput'] = passed[1] if passed is not None and passed[0] is ctx['last'] else snapshot_value(ctx['last'])
            if cfg.get('resetOnRetry') is True:
                state['retryVars'] = copy.deepcopy(ctx['vars'])
            raw_retries = cfg.get('retryCount', cfg.get('retries'))
            state['retriesRemaining'] = max(0, self._group_number(
                group, 'retry count', raw_retries, ctx, self._property_default(ctx, 'advanced.retryCount', 3)))
            self._set_group_variable(state, ctx, str(cfg.get('indexVariable') or 'index'), 1)
            self._set_group_variable(state, ctx, 'currentIndex', 1)
        elif kind == 'critical_section':
            lock_name = str(self.resolve(cfg.get('lockName'), ctx) or f'{ctx.get("_process").id}:{group.id}')
            # Lock name -> the lock for sections inside the one this job already is in.
            held = ctx.get('_heldLocks') or {}
            state['previousHeldLocks'] = held
            if lock_name in held:
                # This job already holds the lock (an enclosing section or the
                # calling task): re-enter instead of waiting on itself forever.
                # Parallel branches of the job still enter one after the other.
                self.log(ctx['logs'], 'DEBUG', f'{group.name}: re-entered critical-section lock {lock_name!r}',
                         kind='group', groupId=group.id)
            lock = held[lock_name] if lock_name in held else self.group_locks.setdefault(lock_name, asyncio.Lock())
            # Bound the wait so a leaked or long-held lock surfaces as a fault instead
            # of hanging every later run. 0 (or a negative value) waits indefinitely.
            raw_timeout = cfg.get('lockTimeoutSeconds', cfg.get('timeoutSeconds'))
            try:
                lock_timeout = float(self.resolve(raw_timeout, ctx)) if raw_timeout not in (None, '') else 600.0
            except (TypeError, ValueError):
                raise MinaFault(f'{group.name}: lock timeout must be a number of seconds', fault_type='GROUP_VALIDATION')
            if lock_timeout > 0:
                try:
                    await asyncio.wait_for(lock.acquire(), timeout=lock_timeout)
                except asyncio.TimeoutError:
                    raise MinaFault(f'{group.name}: timed out after {lock_timeout:g}s waiting for critical-section lock {lock_name!r}',
                                    fault_type='CriticalSectionTimeout') from None
            else:
                await lock.acquire()
            state['lock'] = lock; state['lockName'] = lock_name
            ctx['_heldLocks'] = {**held, lock_name: asyncio.Lock()}
        elif kind == 'transaction_jdbc':
            resource_id = str(self.resolve(cfg.get('resourceId'), ctx) or '')
            jdbc_members = [item for item in ctx.get('_process').activities if item.id in plan['members'] and item.type == 'jdbc']
            inferred = {str(self.resolve(item.config.get('resourceId'), ctx) or '') for item in jdbc_members} - {''}
            if not resource_id and len(inferred) == 1: resource_id = next(iter(inferred))
            if not resource_id or len(inferred - {resource_id}) > 0:
                raise MinaFault(f'{group.name} must use one JDBC shared connection', fault_type='JDBCTransactionException')
            resource = ctx['resources'].get(resource_id)
            if not resource or resource.type != 'jdbc': raise MinaFault(f'{group.name} requires a valid JDBC connection', fault_type='JDBCTransactionException')
            if resource_id in ctx.get('jdbcTransactions', {}):
                raise MinaFault(f'{group.name}: a JDBC connection cannot start a second local transaction inside itself', fault_type='JDBCTransactionException')
            connection_config = self.resolve(resource.config, ctx)
            state['resourceId'] = resource_id
            # Every statement, the commit and the close of one transaction run on
            # its own worker thread. On the shared executor, jobs blocked on the
            # transaction's locks could occupy every thread so the lock holder
            # could never run its next statement or commit (a deadlock until
            # the driver's lock timeout).
            worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='mina-jdbc-tx')
            # Cancelling a coroutine cannot stop a driver already opening a session.
            opening = asyncio.ensure_future(self._transaction_call(worker, jdbc_adapter.connect, connection_config))
            try:
                state['connection'] = await asyncio.shield(opening)
            except asyncio.CancelledError:
                async def close_late():
                    try:
                        late_connection = await opening
                        await self._transaction_call(worker, late_connection.close)
                    except Exception:
                        logging.getLogger(__name__).exception('Cancelled JDBC session failed to open or close')
                    finally:
                        worker.shutdown(wait=False)
                await self._run_to_end(close_late())
                raise
            except BaseException:
                worker.shutdown(wait=False)
                raise
            state['worker'] = worker
            self._jdbc_transaction_workers[id(state['connection'])] = worker
            ctx.setdefault('jdbcTransactions', {})[resource_id] = state['connection']
        for name, value in local_values:
            self._set_group_variable(state, ctx, name, value)
        self._publish_group_context(state, group, ctx, state.get('items', [None])[0] if state.get('items') else None)
        self.log(ctx['logs'], 'DEBUG', f'Loop entered: {group.name}', kind='group', groupId=group.id, groupType=group.type, iteration=0)
        return state, should_run

    async def _finish_group(self, state: dict, plan: dict, ctx: dict, success: bool) -> None:
        if state.get('_finished'):
            return
        state['_finished'] = True
        try:
            if plan['group'].type == 'transaction_jdbc':
                connection = state.pop('connection', None)
                worker = state.pop('worker', None)
                ctx.setdefault('jdbcTransactions', {}).pop(state.get('resourceId'), None)
                if connection is not None:
                    self._jdbc_transaction_workers.pop(id(connection), None)
                    def settle():
                        try:
                            if success:
                                try:
                                    connection.commit()
                                except Exception:
                                    try:
                                        connection.rollback()
                                    except Exception:
                                        logging.getLogger(__name__).exception('Rollback after JDBC commit error failed')
                                    raise
                            else:
                                connection.rollback()
                        finally:
                            connection.close()
                    # Keep commit/rollback and close on the same worker, even on Stop.
                    # The transaction worker runs them after any statement still in flight.
                    settling = asyncio.ensure_future(self._transaction_call(worker, settle) if worker is not None
                                                     else asyncio.to_thread(settle))
                    if worker is not None:
                        settling.add_done_callback(lambda _done, worker=worker: worker.shutdown(wait=False))
                    try:
                        await self._run_to_end(settling)
                    except asyncio.CancelledError:
                        raise
                    except MinaFault:
                        raise
                    except Exception as exc:
                        # A driver error class name (IntegrityError, OperationalError)
                        # is not a JDBC fault a Catch or group handler is offered.
                        if getattr(exc, 'fault_type', None):
                            raise
                        step = 'commit' if success else 'rollback'
                        raise MinaFault(f'{plan["group"].name}: JDBC transaction {step} failed: {self.error_text(exc)}',
                                        fault_type='JDBCTransactionException', details={'phase': step}) from exc
                elif worker is not None:
                    worker.shutdown(wait=False)
        finally:
            lock = state.pop('lock', None)
            if lock is not None and lock.locked():
                lock.release()
            if 'previousHeldLocks' in state:
                ctx['_heldLocks'] = state['previousHeldLocks']
            retried = state.get('retriedFault')
            if success and retried is not None:
                # A retry succeeded: the earlier attempt's fault is no longer the current error.
                if ctx['vars'].get('error') is retried and 'error' not in declared_task_variables(ctx.get('_process')):
                    ctx['vars'].pop('error', None)
                if ctx['context'].get('error') is retried:
                    ctx['context'].pop('error', None)
            self._restore_group_variables(state, ctx)
            ctx.get('_iterationFocus', {}).pop(plan['group'].id, None)
            if state.get('previousGroup') is None:
                ctx['context'].pop('group', None)
            else:
                ctx['context']['group'] = state['previousGroup']
        self.log(ctx['logs'], 'DEBUG', f'Loop {"completed" if success else "failed"}: {plan["group"].name}', kind='group', groupId=plan['group'].id, groupType=plan['group'].type, iteration=state.get('iteration', 0))

    async def _unwind_groups(self, ctx: dict, plans: dict[str, dict]) -> None:
        """Roll back and release every open group of a failed or cancelled job, innermost first."""
        if not ctx.get('groupStack'):
            return
        async def unwind():
            while ctx.get('groupStack'):
                state = ctx['groupStack'].pop()
                try: await self._finish_group(state, plans[state['id']], ctx, False)
                except Exception: pass
        await self._run_to_end(unwind())

    async def enter_group_boundaries(self, activity_id: str, ctx: dict, plans: dict[str, dict]) -> str | list[Transition] | None:
        """The activity to run next: ``activity_id`` itself once all its groups are open, or where execution moved to."""
        while True:
            entered, passed = await self._enter_groups(activity_id, ctx, plans)
            if not passed or entered != activity_id:
                return entered
            # The inner group was skipped or has finished, and that began the next pass of an
            # outer group at the same activity: its groups must be entered again.
            await asyncio.sleep(0)

    async def _enter_groups(self, activity_id, ctx, plans):
        """(where execution is, whether a group was passed over instead of opened)."""
        active = {state['id'] for state in ctx.setdefault('groupStack', [])}
        candidates = [plan for plan in plans.values() if activity_id in plan.get('entries', {plan.get('entry')}) and plan['group'].id not in active]
        candidates.sort(key=lambda plan: len(self._group_ancestors(plan['group'], plans)))
        for plan in candidates:
            if plan['group'].parent_group_id and plan['group'].parent_group_id not in {state['id'] for state in ctx['groupStack']}: continue
            if plan['group'].type in ROUTED_GROUPS:
                await self._execute_group_routes(plan, ctx, plans)
                source = next((plans[state['id']]['exit'] for state in reversed(ctx['groupStack'])
                    if plans[state['id']]['exit'] in plan['exits']), plan['exit'])
                return await self.leave_group_boundaries(source, plan['continuation'], ctx, plans), True
            state, should_run = await self._begin_group(plan, ctx)
            ctx['groupStack'].append(state)
            if plan['group'].type in ('while', 'repeat', 'for_each', 'iterate', 'repeat_on_error'):
                for activity in plan['members']:
                    self.forget_activity_output(activity, ctx)
            if not should_run:
                await self._finish_group(state, plan, ctx, True); ctx['groupStack'].pop()
                edges = plan['exitEdges']
                eligible = self.select_group_transitions(self.eligible_success_transitions(edges, ctx), ctx, plans)
                target = await self.leave_group_for_transitions(plan['exit'], eligible, ctx, plans)
                if len(eligible) > 1 and target == eligible[0].target:
                    return eligible, True
                return target, True
        return activity_id, False

    async def _execute_group_routes(self, plan: dict, ctx: dict, plans: dict[str, dict]):
        group = plan['group']
        cfg, kind = group.config, group.type
        process = ctx['_process']
        route_processes = []
        for entry, members in plan['routes']:
            nested = [candidate['group'].model_copy(update={
                'parent_group_id': None if candidate['group'].parent_group_id == group.id else candidate['group'].parent_group_id,
            }) for candidate in plans.values() if candidate['group'].id != group.id and candidate['members'] <= members
                and group.id in self._group_ancestors(candidate['group'], plans)]
            # A nested parallel loop, or a scope that continues after a fault, needs the arrow it
            # leaves by even when it is the last step of the route: keep it, and stop there.
            leaves = {edge.source for edge in process.transitions if edge.source in members and edge.target not in members}
            kept = members
            if any(candidate.type in ROUTED_GROUPS or any(handler.get('action') == 'continue' for handler in candidate.config.get('faultHandlers') or [])
                   for candidate in nested if leaves & plans[candidate.id]['members']):
                kept = members | {plan['continuation']}
            route_processes.append((entry, process.model_copy(update={
                'activities': [activity for activity in process.activities if activity.id in kept],
                'transitions': [edge for edge in process.transitions if edge.source in members and edge.target in kept],
                'groups': nested,
            })))
        snapshot = snapshot_value({key: ctx[key] for key in ('input', 'last', 'vars', 'context')})
        snapshot.update(self.fork_activity_records(ctx))
        # Activities never change the job input in place, so the routes share this
        # copy. One copy per item made a large collection quadratically slow.
        snapshot['_sharedInput'] = True
        # The same holds for variables: a step replaces a value and never changes it in place.
        snapshot['_sharedVariables'] = True
        snapshot['_shadowedTaskVariables'] = shadowed_task_variables(ctx)
        resources, properties, project = ctx['resources'], ctx['properties'], ctx.get('project')
        logs = None if kind == 'async' else ctx['logs']
        timeout = self._group_number(group, 'route timeout', cfg.get('routeTimeoutSeconds', 0), ctx, 0, integer=False)
        if timeout < 0:
            raise MinaFault(f'{group.name}: route timeout must be finite and nonnegative', fault_type='GROUP_VALIDATION')

        async def run_route(entry, body, payload, index, item=False):
            branch = {**snapshot, '_lookupOverrides': ctx.get('_lookupOverrides'), 'vars': {**snapshot['vars']}, '_jobVariables': ctx.get('_jobVariables'),
                      '_applicationVariables': ctx.get('_applicationVariables'), '_variableEnvironment': ctx.get('_variableEnvironment')}
            branch['_iterationFocus'] = dict(ctx.get('_iterationFocus', {}))
            if kind != 'async':  # a background route outlives the transaction and the critical section
                branch.update(jdbcTransactions=ctx.get('jdbcTransactions'), _heldLocks=ctx.get('_heldLocks'))
            if item:
                elements = {'currentElement': payload, 'currentIndex': index + 1,
                            str(cfg.get('currentElementName') or 'currentElement'): payload,
                            str(cfg.get('indexVariable') or 'index'): index + 1}
                branch['vars'].update(elements)
                branch['_shadowedTaskVariables'] = snapshot['_shadowedTaskVariables'].union(elements)
                branch['_iterationFocus'][group.id] = (payload, None, None, index + 1, None)
            branch['context'] = {**snapshot['context'], 'group': {'id': group.id, 'name': group.name, 'type': kind, 'iteration': index + 1}}
            output = {}
            execution = self.run(body, snapshot_value(payload), resources=resources, properties=properties,
                entry_activity_id=entry, project=project, branch_context=branch, stop_activity_id=plan['continuation'],
                execution_state=self.fork_activity_records(snapshot), branch_output=output,
                capture_branch_variables=kind in MULTI_ROUTE_GROUPS,
                delivery_scope=None if kind == 'async' else ctx.get('_deliveryScope'))
            try:
                result = await asyncio.wait_for(execution, timeout=timeout) if timeout else await execution
            except TimeoutError:
                return {'route': index + 1, 'error': 'Route timed out'}, None
            if logs is not None:
                self.add_logs(logs, result.logs)
            if result.status == 'completed':
                route = {'route': index + 1, 'output': output['last']}
                if 'vars' in output:
                    route['variables'] = output['vars']
                return route, result
            fault = result.task_outputs.get(process.id, {}).get('error') or {'message': 'Route failed'}
            return {'route': index + 1, 'error': fault}, result

        concurrency = self._group_number(group, 'maximum concurrency', cfg.get('maxConcurrency', 4), ctx, 4)
        if not 1 <= concurrency <= 64:
            raise MinaFault(f'{group.name}: maximum concurrency must be between 1 and 64', fault_type='GROUP_VALIDATION')
        if kind == 'async':
            entry, body = route_processes[0]
            key = (getattr(project, 'id', None), process.id, group.id)
            limiter = self.background_groups.setdefault(key, asyncio.Semaphore(concurrency))
            await limiter.acquire()

            async def background():
                try:
                    route, result = await run_route(entry, body, snapshot['last'], 0)
                    if result and project and self.on_detached_result and not getattr(process, 'library_origin', None):
                        await self.on_detached_result(project, process, snapshot['context'].get('environment'), result)
                    elif 'error' in route:
                        logging.getLogger(__name__).warning('Background loop %s failed: %s', group.id, route['error'])
                except Exception:
                    logging.getLogger(__name__).exception('Background loop %s failed', group.id)
            detached = asyncio.create_task(background())
            self._detached_runs.add(detached)
            def finished(task):
                limiter.release()
                self._detached_runs.discard(task)
            detached.add_done_callback(finished)
            self.log(ctx['logs'], 'INFO', f'Background loop scheduled: {group.name}', kind='group', groupId=group.id)
            return

        if kind == 'parallel_for_each':
            source = self._named_setting(f'{group.name} collection', lambda: self.resolve(cfg.get('collection', cfg.get('source')), ctx))
            try: items = iteration_items(source, self._group_number(group, 'batch size', cfg.get('batchSize', 1), ctx, 1))
            except (TypeError, ValueError, OverflowError) as exc: raise MinaFault(f'{group.name}: {exc}', fault_type='GROUP_VALIDATION') from exc
            limit = self._group_limit(group, cfg, ctx)
            if len(items) > limit:
                raise MinaFault(f'{group.name} exceeded its iteration limit', fault_type='GROUP_ITERATION_LIMIT')
            entry, body = route_processes[0]
            work = [(entry, body, payload) for payload in items]
        else:
            work = [(entry, body, snapshot['last']) for entry, body in route_processes]

        if kind == 'first_successful':
            declared = declared_task_variables(process)
            results = []
            for index, (entry, body, payload) in enumerate(work):
                route, _ = await run_route(entry, body, payload, index)
                if 'error' not in route:
                    ctx['last'] = route['output']
                    retained = {name: ctx['vars'][name] for name in declared if name in ctx['vars']}
                    ctx['vars'].clear()
                    ctx['vars'].update({name: value for name, value in route['variables'].items() if name not in declared})
                    ctx['vars'].update(retained)
                    return
                results.append(route)
        else:
            results = [None] * len(work)
            remaining = iter(enumerate(work))
            workers = min(concurrency, len(work))

            async def worker():
                turn = perf_counter()
                for index, (entry, body, payload) in remaining:
                    results[index], _ = await run_route(entry, body, payload, index, item=kind == 'parallel_for_each')
                    if perf_counter() - turn > _LOOP_TURN_SECONDS / workers:  # they take their turns one after the other
                        await asyncio.sleep(0)
                        turn = perf_counter()
            async with asyncio.TaskGroup() as tasks:
                for _ in range(workers):
                    tasks.create_task(worker())
            if not any('error' in route for route in results):
                ctx['last'] = [route['output'] for route in results]
                if kind == 'scatter_gather':
                    changes = {}
                    declared = declared_task_variables(process)
                    for route in results:
                        for name, value in route['variables'].items():
                            if name not in declared and (name not in snapshot['vars'] or snapshot['vars'][name] != value):
                                changes.setdefault(name, []).append(value)
                    ctx['vars'].update({name: values[0] if len(values) == 1 else values for name, values in changes.items()})
                return
        raise MinaFault(f'{group.name} could not complete its routes', fault_type='GROUP_ROUTES_FAILED',
                        details={'routes': [{key: value for key, value in route.items() if key != 'variables'} for route in results]})

    @staticmethod
    def leads_out_of_failed_group(edge, ctx, plans) -> bool:
        """Whether an error transition can handle the fault of a loop that could not run.

        Such a fault is reported at the loop's first activity. Its error transition to a step inside
        the same loop handles that activity only: the loop is not open, so its steps must not run.
        """
        active = {state['id'] for state in ctx.get('groupStack', ())}
        return not any(edge.source in plan['members'] and edge.target in plan['members']
                       for group_id, plan in plans.items() if group_id not in active)

    async def leave_group_for_transitions(self, source_id, edges, ctx, plans, success=True):
        if len(edges) > 1:
            for state in ctx.get('groupStack', ()):
                members = plans[state['id']]['members']
                if len({edge.target in members for edge in edges}) > 1:
                    group = plans[state['id']]['group']
                    raise MinaFault(f'{group.name}: parallel transitions cannot both stay inside and exit the loop',
                                    fault_type='GROUP_UNSUPPORTED')
        return await self.leave_group_boundaries(source_id, edges[0].target if edges else None, ctx, plans, success)

    async def leave_group_boundaries(self, source_id: str, target_id: str | None, ctx: dict, plans: dict[str, dict], success: bool = True) -> str | None:
        while ctx.get('groupStack'):
            state = ctx['groupStack'][-1]; plan = plans[state['id']]; group = plan['group']
            if target_id in plan['members']: break
            if success and (source_id == plan['exit'] or source_id in plan.get('exits', {plan.get('exit')})):
                cfg = state['config']; repeat = False
                if group.type in ('for_each', 'iterate') and 'accumulatedOutput' in state:
                    state['accumulatedOutput'].append(ctx.get('last'))
                    ctx['vars'][state['accumulatorVariable']] = list(state['accumulatedOutput'])
                if group.type == 'while':
                    next_state = {**state, 'iteration': state['iteration'] + 1}
                    self._set_group_variable(state, ctx, str(cfg.get('indexVariable') or 'index'), next_state['iteration'] + 1)
                    self._set_group_variable(state, ctx, 'currentIndex', next_state['iteration'] + 1)
                    self._publish_group_context(next_state, group, ctx)
                    repeat = self._named_setting(f'{group.name} condition', lambda: self.condition(str(cfg.get('condition') or ''), ctx))
                elif group.type == 'repeat': repeat = (not self._named_setting(f'{group.name} condition', lambda: self.condition(str(cfg.get('condition')), ctx))) if cfg.get('condition') else state['iteration'] + 1 < state['count']
                elif group.type in ('for_each', 'iterate'):
                    repeat = state['iteration'] + 1 < len(state['items'])
                if repeat:
                    state['iteration'] += 1
                    ctx['_loopIterations'] = ctx.get('_loopIterations', 0) + 1
                    if group.type in ('for_each', 'iterate'):
                        current_element = state['items'][state['iteration']]
                        self._set_group_variable(state, ctx, state.get('currentElementName') or str(cfg.get('itemVariable') or 'currentElement'), current_element)
                        self._set_group_variable(state, ctx, 'currentElement', current_element)
                    if group.type in ('for_each', 'iterate', 'repeat'):
                        self._set_group_variable(state, ctx, str(cfg.get('indexVariable') or 'index'), state['iteration'] + 1)
                        self._set_group_variable(state, ctx, 'currentIndex', state['iteration'] + 1)
                    maximum = self._group_limit(group, cfg, ctx)
                    if state['iteration'] >= maximum: raise MinaFault(f'{group.name} exceeded maxIterations={maximum}', fault_type='GROUP_ITERATION_LIMIT')
                    for activity in plan['members']:
                        self.forget_activity_output(activity, ctx)
                    self._publish_group_context(state, group, ctx, state['items'][state['iteration']] if group.type in ('for_each', 'iterate') else None)
                    self.log(ctx['logs'], 'DEBUG', f'Loop iteration: {group.name} #{state["iteration"] + 1}', kind='group', groupId=group.id, groupType=group.type, iteration=state['iteration'])
                    return plan['entry']
            if success and 'entryPayload' in state: ctx['last'] = state['entryPayload']
            await self._finish_group(state, plan, ctx, success); ctx['groupStack'].pop()
        return target_id

    async def recover_group_fault(self, ctx: dict, plans: dict[str, dict], fault: dict) -> str | None:
        """Try the nearest active handler first and unwind unhandled scopes."""
        stack = ctx.get('groupStack', [])
        while stack:
            state = stack[-1]
            plan = plans[state['id']]
            kind, cfg = plan['group'].type, state['config']
            if kind == 'repeat_on_error' and state.get('retriesRemaining', 0) > 0:
                condition = cfg.get('stopCondition')
                try:
                    stop = bool(condition) and self.condition(str(condition), ctx)
                except Exception as exc:
                    # A broken stop condition must not replace the fault being handled.
                    self.log(ctx['logs'], 'WARN', f'{plan["group"].name}: stop condition failed ({self.error_text(exc)}); '
                             'not retrying', kind='group', groupId=state['id'])
                    stop = True
                if not stop:
                    return await self._retry_group(state, plan, ctx, fault)
            handler = scope_fault_action(cfg, fault) if kind in ('scope', 'none', 'transaction_jdbc') else None
            if handler and handler['action'] == 'continue':
                ctx['last'] = self.resolve(handler['value'], ctx) if handler.get('value') not in (None, '') else fault
                await self._finish_group(state, plan, ctx, True); stack.pop()
                self.log(ctx['logs'], 'WARN', f'Loop handled {fault["type"]}: {plan["group"].name}', kind='group', groupId=state['id'])
                return await self.leave_group_boundaries(plan['exit'], plan['exitEdges'][0].target, ctx, plans)
            stack.pop()
            await self._finish_group(state, plan, ctx, False)
        return None

    async def _retry_group(self, state: dict, plan: dict, ctx: dict, fault: dict) -> str:
        state['retriesRemaining'] -= 1
        state['iteration'] += 1
        state['retriedFault'] = fault
        ctx['last'] = snapshot_value(state['retryInput'])
        if 'retryVars' in state:
            values = copy.deepcopy(state['retryVars'])
            ctx['vars'].clear()
            ctx['vars'].update(values)
            if 'error' not in declared_task_variables(ctx.get('_process')):
                ctx['vars']['error'] = fault
        self._set_group_variable(state, ctx, str(state['config'].get('indexVariable') or 'index'), state['iteration'] + 1)
        self._set_group_variable(state, ctx, 'currentIndex', state['iteration'] + 1)
        group = plan['group']
        self._publish_group_context(state, group, ctx)
        for activity_id in plan['members']:
            self.forget_activity_output(activity_id, ctx)
        delay = self._group_number(plan['group'], 'retry interval', state['config'].get('retryIntervalSeconds', state['config'].get('retryDelaySeconds', 0)),
                                   ctx, 0, integer=False)
        if delay < 0:
            raise MinaFault(f'{plan["group"].name}: retry interval cannot be negative', fault_type='GROUP_VALIDATION')
        self.log(ctx['logs'], 'WARN', f'Loop retry: {group.name}; {state["retriesRemaining"]} retries remain', kind='group', groupId=state['id'], iteration=state['iteration'])
        if delay: await asyncio.sleep(delay)
        return plan['entry']

    @instrument('mina.task', lambda self, process, *_args, **_kwargs: None if process.library_origin else {'mina.task.id': process.id},
                lambda self, process, initial, *_args, **kwargs: messaging_carrier(kwargs.get('event_output')))
    async def run(self, process: ProcessDefinition, initial: dict, resources=None, properties=None, entry_activity_id=None, project: Project | None=None, execution_state: dict | None=None, event_output: Any = _NO_EVENT_OUTPUT, transport: dict | None = None, jms_sender_scope: str | None = None, stop_activity_id=None, branch_context=None, branch_output=None, *, task_properties: dict | None = None, environment=None, debug_session_id=None, capture_branch_variables=False, execution_capture=None, delivery_scope=None, job_variables=None, application_variables=None, variable_environment=None, lookup_overrides=None, parent_correlation_id=None, defer_process_catch=False, jdbc_transactions=None, held_locks=None) -> RunResult:
        run_id, logs = str(uuid.uuid4()), []
        protected = bool(getattr(process, 'library_origin', None))
        started = datetime.now(timezone.utc)
        if execution_capture is not None:
            execution_capture.pop('httpStatus', None)
            execution_capture.update(run_id=run_id, started_at=log_timestamp(started), logs=logs)
        correlation_id = correlation_for(initial, parent_correlation_id or run_id)
        if branch_context is not None:
            meta = branch_context['context']
            correlation_id = meta.get('correlationId') or meta.get('debugSessionId') or correlation_id
            if delivery_scope is None:
                delivery_scope = branch_context.get('_deliveryScope')
            if job_variables is None:
                job_variables = branch_context.get('_jobVariables')
            if application_variables is None:
                application_variables = branch_context.get('_applicationVariables')
        if application_variables is None:
            application_variables = self.shared_variables.bind_application(
                getattr(project, 'id', None), getattr(project, 'shared_variables', ()))
        variable_environment = variable_environment or (branch_context or {}).get('_variableEnvironment') or environment or getattr(project, 'active_environment', '') or 'local'
        owns_deliveries = delivery_scope is None
        if owns_deliveries:
            delivery_scope = set()
        if execution_state is None:
            execution_state = {}
        elif owns_deliveries and branch_context is None:
            # Reusing a root execution container must not share dictionaries
            # with the prior result. Branches and synchronous calls share this job.
            execution_state.update(activities={}, tasks={})
            execution_state = dict(execution_state)  # keep branches bound to this root even on concurrent reuse
        activity_outputs = execution_state.setdefault('activities', {})
        task_outputs = execution_state.setdefault('tasks', {})
        task_state = (self.begin_task_outputs(process, initial, activity_outputs, task_outputs)
                      if branch_context is None else task_outputs.setdefault(process.id, {'name': process.name, 'activities': {}}))
        context = {
            'input': initial, 'vars': {}, 'last': initial, 'resources': resources or {},
            'properties': properties or {}, 'project': project, 'runtime': self, 'logs': logs,
            'activities': activity_outputs, 'tasks': task_outputs,
            'context': {'taskId': process.id, 'activityId': '', 'environment': environment or getattr(project, 'active_environment', ''), 'correlationId': correlation_id, 'runId': run_id, 'executionId': run_id,
                        **application_identity(project),
                        'jmsSenderScope': jms_sender_scope or self.jms_application_scope(project.id if project else process.id)},
            'transport': transport or {},
            '_process': process, 'groupStack': [],
            # A synchronous Sub Task called inside a JDBC transaction group joins
            # that transaction instead of opening a competing connection.
            'jdbcTransactions': {} if jdbc_transactions is None else jdbc_transactions, '_deliveryScope': delivery_scope,
            '_heldLocks': dict(held_locks or {}),
            '_jobVariables': {} if job_variables is None else job_variables,
            '_applicationVariables': application_variables, '_variableEnvironment': variable_environment,
        }
        if getattr(process, 'kind', None) == 'subtask':
            context['context']['properties'] = dict(task_properties or {})  # sent by the caller: ${context.properties.<name>}
        if debug_session_id:
            context['context']['debugSessionId'] = debug_session_id
        if branch_context is not None:
            context['input'] = branch_context['input'] if branch_context.get('_sharedInput') else snapshot_value(branch_context['input'])
            context['_sharedInput'] = bool(branch_context.get('_sharedInput'))
            context['vars'] = dict(branch_context['vars']) if branch_context.get('_sharedVariables') else snapshot_value(branch_context['vars'])
            context['context'].update(branch_context['context'])
            # Each branch tracks its own handled catches; sharing the parent's
            # list would let one branch's catch suppress another branch's.
            if 'handledCatchIds' in context['context']:
                context['context']['handledCatchIds'] = list(context['context']['handledCatchIds'] or [])
            context['_shadowedTaskVariables'] = shadowed_task_variables(branch_context)
            context['_iterationFocus'] = dict(branch_context.get('_iterationFocus', {}))
            # A branch belongs to the transaction and the critical sections its task was called in.
            # Its own entries stay in the branch: a sibling must not join them.
            context['jdbcTransactions'] = dict(branch_context.get('jdbcTransactions') or {})
            context['_heldLocks'] = branch_context.get('_heldLocks') or {}
        if project and not protected:
            self._active_execution[run_id] = {'projectId':project.id,'taskId':process.id,'taskName':process.name,'since':monotonic(),'correlationId':correlation_id,'logs':logs,'activities':activity_outputs,'tasks':task_outputs}
        self.log(logs, 'INFO', f'Job started: {process.name}', kind='lifecycle', correlationId=correlation_id, runId=run_id, startedAt=log_timestamp(started))
        def finish(status: str, output: dict) -> RunResult:
            self._active_execution.pop(run_id, None)
            if branch_context is None and (owns_deliveries or event_output is not _NO_EVENT_OUTPUT):
                self.mark_deliveries_ended(delivery_scope)
            if branch_output is not None:
                branch_output['last'] = context['last']
                if capture_branch_variables:
                    branch_output['vars'] = context['vars']
            tracked = {}
            if branch_context is None and getattr(process, 'tracked_fields', None):
                # Business keys never fail a job: problems become warnings.
                fields, problems = evaluate_tracked_fields(process.tracked_fields, context)
                for problem in problems:
                    self.log(logs, 'WARN', problem, kind='tracking', taskId=process.id)
                tracked = {'taskId': process.id, 'trackedFields': fields} if fields else {}
            ended = datetime.now(timezone.utc); duration = round((ended - started).total_seconds() * 1000, 3)
            self.log(logs, 'INFO' if status == 'completed' else 'ERROR', f'Job {status}: {process.name} in {duration:.3f} ms', kind='lifecycle', correlationId=correlation_id, runId=run_id, endedAt=log_timestamp(ended), durationMs=duration, **tracked)
            for entry in logs:
                entry.setdefault('correlationId', correlation_id); entry.setdefault('runId', run_id)
            return RunResult(run_id=run_id, correlation_id=correlation_id, started_at=log_timestamp(started), ended_at=log_timestamp(ended), duration_ms=duration, status=status, output=output, logs=logs, activity_outputs=activity_outputs, task_outputs=task_outputs, tracked_fields=tracked.get('trackedFields', []))
        try: slow_step = self.slow_step_seconds() if project and not protected else 0
        except ValueError: slow_step = 0  # the exported engine refuses a bad value when it starts
        activity_by_id = {a.id: a for a in process.activities}
        outgoing_by_source = {}
        for transition in process.transitions:
            outgoing_by_source.setdefault(transition.source, []).append(transition)
        if event_output is not _NO_EVENT_OUTPUT:
            entry = activity_by_id.get(entry_activity_id)
            self.track_delivery(delivery_scope, event_output, managed=self.as_bool(entry and entry.config.get('confirmOnSuccess')))
        try:
            if lookup_overrides is None:
                lookup_overrides = (branch_context or {}).get('_lookupOverrides')
            context['_lookupOverrides'] = (lookup_snapshot(project, context['context']['environment'])
                                           if lookup_overrides is None else lookup_overrides)
            if branch_context is None:
                context['vars'] = initial_task_variables(process, getattr(project, 'schemas', ()))
            group_plans = self.compile_groups(process)
        except Exception as exc:
            if owns_deliveries:
                await self.release_delivery_scope(delivery_scope)
            # Record the configuration fault like any other job failure.
            task_state['error'] = {'message': str(exc), 'activityId': '', 'type': getattr(exc, 'fault_type', None) or exc.__class__.__name__}
            if branch_output is not None:  # the caller of a Sub Task reports the reason
                branch_output['fault'] = self.fault_payload(exc, '')
            self.log(logs, 'ERROR', str(exc)); return finish('failed', {})
        incoming = {t.target for t in process.transitions}
        starts = [activity_by_id[entry_activity_id]] if entry_activity_id in activity_by_id else ([a for a in process.activities if a.type == 'start'] or [a for a in process.activities if a.id not in incoming and a.type != 'catch'])
        if len(starts) != 1:
            # An activity left unconnected beside a Timer or a receiver is not another start, as in Debug.
            starts = effective_event_activities(starts) or starts
        if len(starts) != 1:
            if owns_deliveries:
                await self.release_delivery_scope(delivery_scope)
            problem = MinaFault('Process must have exactly one Start activity', fault_type='ConfigurationException')
            task_state['error'] = {'message': str(problem), 'activityId': '', 'type': problem.fault_type}
            if branch_output is not None:
                branch_output['fault'] = self.fault_payload(problem, '')
            self.log(logs, 'ERROR', str(problem))
            return finish('failed', {})
        current = starts[0]
        triggered_event_pending = event_output is not _NO_EVENT_OUTPUT and current.id == entry_activity_id
        def record_route(target, reason):
            self.log(logs, 'DEBUG', f'{current.name} -> {activity_by_id[target].name} ({reason})', kind='trace',
                     taskId=process.id, runtimeActivityId=current.id, targetActivityId=target, route=reason)

        async def follow_parallel(edges):
            source = activity_by_id[edges[0].source]
            plan = parallel_plan(
                [(edge.source, edge.target, edge.type) for edge in process.transitions],
                [edge.target for edge in edges],
                [node.id for node in process.activities if node.type in ('end', 'http_response')],
                boundary=stop_activity_id, fork=source.id)

            fork_vars = snapshot_value(context['vars'])
            branch_vars: list[tuple[int, str, dict]] = []
            order = {node.id: index for index, node in enumerate(process.activities)}

            async def run_branch(target, stop, value):
                branch_value = {}
                result = await self.run(process, value, resources=resources, properties=properties,
                    entry_activity_id=target, project=project, execution_state=execution_state,
                    transport=transport, jms_sender_scope=context['context']['jmsSenderScope'],
                    stop_activity_id=stop, branch_context=context, branch_output=branch_value,
                    capture_branch_variables=True, defer_process_catch=True)
                self.add_logs(logs, result.logs)
                if result.status != 'completed':
                    fault = branch_value.get('fault')
                    detail = f': {fault["message"]}' if fault and fault.get('message') else ''
                    raise ParallelBranchFault(f'Parallel branch {target} failed from {source.name}{detail}',
                                              fault, branch_value.get('error'))
                branch_vars.append((order.get(target, len(order)), target, branch_value.get('vars') or {}))
                return branch_value['last']

            for edge in edges:
                self.log(logs, 'DEBUG', f'Transition selected: {source.name} -> {activity_by_id[edge.target].name} ({edge.type})',
                    kind='trace', taskId=process.id, runtimeActivityId=source.id, targetActivityId=edge.target,
                    transitionId=edge.id, transitionType=edge.type, transitionLabel=edge.label, parallel=True)
            values = await execute_parallel(plan, run_branch, context['last'], stop_activity_id)
            if values:
                context['last'] = values[-1]
            # Merge task-variable writes from every branch back into the job in a
            # deterministic order (process activity order); a later branch wins
            # a conflicting write and the conflict is logged.
            written: dict[str, str] = {}
            for _index, target, variables in sorted(branch_vars, key=lambda item: (item[0], item[1])):
                for name, value in variables.items():
                    if name in fork_vars and fork_vars[name] == value:
                        continue
                    if name in written and context['vars'].get(name) != value:
                        self.log(logs, 'WARN', f'Parallel branches {written[name]} and {target} both wrote variable {name!r}; '
                                 f'keeping the value from {target}', kind='parallel', taskId=process.id, variable=name)
                    context['vars'][name] = value
                    written[name] = target
            join = plan['join']
            if join is not None:
                self.log(logs, 'DEBUG', f'Parallel branches joined before {activity_by_id[join].name}',
                    kind='parallel', taskId=process.id, targetActivityId=join)
            return join

        async def route_parallel_fault(branch_error):
            """Route a failed fork like an activity fault: group recovery, then Catch."""
            fault = branch_error.fault or self.fault_payload(branch_error, current.id)
            self.record_execution_fault(context, fault)
            retry_target = await self.recover_group_fault(context, group_plans, fault)
            if retry_target:
                record_route(retry_target, 'loop recovery')
                return retry_target
            if defer_process_catch:
                return None
            caught = self.route_catch(process.activities, context, fault)
            if not caught:
                return None
            # The branch recorded its failure on the shared task state; the job
            # now continues in the Catch path.
            task_state.pop('error', None)
            record_route(caught.id, 'catch')
            return caught.id

        async def route_boundary_fault(exc):
            """Route a fault raised after an activity completed like an activity fault.

            Choosing the next transition (a condition that fails) and leaving a
            group (a JDBC commit, a While/Repeat condition, an iteration limit)
            happen after the activity succeeded, so its error transition does not
            apply; the enclosing group handlers, then the task Catch, do. Debug
            (``DebugManager._follow_success``) routes these faults the same way.
            """
            fault = self.fault_payload(exc, current.id)
            self.log(logs, 'ERROR', f'Transition failed: {process.name} / {current.name}: {self.error_text(exc)}',
                     kind='transition', taskId=process.id, runtimeActivityId=current.id, activityName=current.name,
                     faultType=fault['type'])
            self.record_execution_fault(context, fault)
            retry_target = await self.recover_group_fault(context, group_plans, fault)
            if retry_target:
                record_route(retry_target, 'loop recovery')
                return retry_target
            caught = None if defer_process_catch else self.route_catch(process.activities, context, fault)
            if not caught:
                if branch_output is not None:
                    branch_output['fault'] = fault
                return None
            record_route(caught.id, 'catch')
            return caught.id

        try:
            step_count, iterations, turn = 0, 0, perf_counter()
            while True:
                if current.id == stop_activity_id: break
                # Every loop has its own iteration limit; this guard only has to
                # stop a flow that circles without completing iterations.
                step_count = step_count + 1 if context.get('_loopIterations', 0) == iterations else 1
                if context.get('_loopIterations', 0) != iterations and perf_counter() - turn > _LOOP_TURN_SECONDS:
                    # Quick activities never wait. Between two passes, Stop, timeouts and other jobs get their turn.
                    await asyncio.sleep(0)
                    turn = perf_counter()
                iterations = context.get('_loopIterations', 0)
                if step_count > self.step_limit(process):
                    raise MinaFault('Execution step limit exceeded; check loop conditions', fault_type='GROUP_ITERATION_LIMIT')
                boundary_error = None
                try: entered = await self.enter_group_boundaries(current.id, context, group_plans)
                except Exception as exc: entered, boundary_error = current.id, exc
                if entered is None: break
                if isinstance(entered, list):
                    try:
                        join = await follow_parallel(entered)
                    except ParallelBranchFault as branch_error:
                        handler = await route_parallel_fault(branch_error)
                        if handler is None: raise
                        current = activity_by_id[handler]; continue
                    if join is None:
                        break
                    current = activity_by_id[join]
                    continue
                if entered != current.id:
                    record_route(entered, 'loop boundary')
                    current = activity_by_id[entered]; continue
                activity_started = perf_counter()
                operation = str(current.config.get('operation') or current.type)
                event_handoff = triggered_event_pending
                idoc_intake = event_handoff and current.type == 'sap' and operation == 'idoc_listener'
                self.log(logs, 'INFO', f'Activity started: {process.name} / {current.name}', kind='activity', taskId=process.id, runtimeActivityId=current.id, activityName=current.name, activityType=current.type, operation=operation)
                context['context']['activityId'] = current.id
                activity_input = context['last']
                error = None
                if project and not protected:
                    self._active_activity[run_id] = {
                        'projectId': project.id, 'taskId': process.id, 'taskName': process.name,
                        'activityId': current.id, 'activityName': current.name, 'startedAt': log_timestamp(), 'since': monotonic(),
                    }
                stop_watching = (self._watch_step(slow_step, logs, process, current, operation=operation, correlationId=correlation_id, runId=run_id)
                                 if slow_step else None)
                try:
                    if boundary_error:
                        raise boundary_error
                    if triggered_event_pending:
                        context['last'] = event_output
                        activity_input = event_output
                        triggered_event_pending = False
                        self.log(logs, 'INFO', f'Event delivered: {process.name} / {current.name}', kind='event', taskId=process.id, runtimeActivityId=current.id, activityName=current.name, activityType=current.type, operation=operation)
                    elif current is starts[0] and branch_context is None and (owns_deliveries or event_output is not _NO_EVENT_OUTPUT):
                        # The starter's receipt triggers this job: hold "Auto"
                        # acknowledgement until the job outcome is known.
                        context['_eventReceive'] = True
                        try:
                            context['last'] = await self.execute_with_policy(current, context)
                        finally:
                            context.pop('_eventReceive', None)
                    else:
                        context['last'] = await self.execute_with_policy(current, context)
                    if current is starts[0] and self.as_bool(current.config.get('confirmOnSuccess')):
                        self.track_delivery(delivery_scope, context['last'], managed=True)
                    self.record_activity_output(current, context['last'], context, activity_input)
                except Exception as exc:
                    self.forget_activity_output(current.id, context)
                    error = exc
                finally:
                    self._active_activity.pop(run_id, None)
                    if stop_watching: stop_watching()
                activity_duration = (perf_counter() - activity_started) * 1000
                timing_scope = {'timingScope': 'event_handoff'} if event_handoff else {}
                if idoc_intake:
                    activity_duration += context['transport'].get('sapIntakeMs', 0.0)
                    timing_scope['timingScope'] = 'idoc_intake'
                activity_duration = round(activity_duration, 3)
                if error:
                    self.log(logs, 'ERROR', f'Activity failed: {process.name} / {current.name} in {activity_duration:.3f} ms: {self.error_text(error)}', kind='activity', taskId=process.id, runtimeActivityId=current.id, activityName=current.name, activityType=current.type, operation=operation, durationMs=activity_duration, **timing_scope)
                else:
                    publish_timing = context['last'].get('publishTiming') if current.type in ('ems', 'jms', 'pubsub') and isinstance(context['last'], dict) else None
                    self.log(logs, 'INFO', f'Activity completed: {process.name} / {current.name} in {activity_duration:.3f} ms', kind='activity', taskId=process.id, runtimeActivityId=current.id, activityName=current.name, activityType=current.type, operation=operation, durationMs=activity_duration, **timing_scope, **({'publishTiming': publish_timing} if publish_timing else {}))
                outgoing = outgoing_by_source.get(current.id, [])
                if current.type in ('end', 'http_response') and not error: break
                if error:
                    chosen = next((t for t in outgoing if t.type == 'error'
                                   and (boundary_error is None or self.leads_out_of_failed_group(t, context, group_plans))), None)
                    fault = self.fault_payload(error, current.id)
                    self.record_execution_fault(context, fault)
                    if not chosen:
                        retry_target = await self.recover_group_fault(context, group_plans, fault)
                        if retry_target:
                            record_route(retry_target, 'loop recovery')
                            current = activity_by_id[retry_target]
                            continue
                        # Parallel branches leave the process Catch to the parent
                        # job so the fork as a whole fails or is handled once.
                        caught = None if defer_process_catch else self.route_catch(process.activities, context, fault)
                        if not caught:
                            if branch_output is not None:
                                branch_output['fault'] = fault
                            raise error
                        record_route(caught.id, 'catch')
                        current = caught
                        continue
                if error:
                    chosen_edges = [chosen] if chosen else []
                    target_id = await self.leave_group_for_transitions(current.id, chosen_edges, context, group_plans, success=False)
                else:
                    try:
                        chosen_edges = self.select_group_transitions(self.eligible_success_transitions(outgoing, context), context, group_plans)
                        target_id = await self.leave_group_for_transitions(current.id, chosen_edges, context, group_plans)
                    except Exception as boundary_fault:
                        handler = await route_boundary_fault(boundary_fault)
                        if handler is None: raise
                        current = activity_by_id[handler]; continue
                if target_id is None:
                    if context.get('groupStack'): raise RuntimeErrorWithLogs(f'{current.name} has no matching outgoing transition')
                    break
                if not chosen_edges or target_id != chosen_edges[0].target:
                    record_route(target_id, 'loop redirect')
                    current = activity_by_id[target_id]
                    continue
                if len(chosen_edges) == 1:
                    edge = chosen_edges[0]
                    self.log(logs, 'DEBUG', f'Transition selected: {current.name} -> {activity_by_id[edge.target].name} ({edge.type})', kind='trace', taskId=process.id, runtimeActivityId=current.id, targetActivityId=edge.target, transitionId=edge.id, transitionType=edge.type, transitionLabel=edge.label, parallel=False)
                    current = activity_by_id[target_id]
                else:
                    try:
                        join = await follow_parallel(chosen_edges)
                    except ParallelBranchFault as branch_error:
                        handler = await route_parallel_fault(branch_error)
                        if handler is None: raise
                        current = activity_by_id[handler]; continue
                    if join is None:
                        break
                    current = activity_by_id[join]
            # End / HTTP Response (or a branch stop) can be reached inside groups.
            # Close them innermost-first as successful: commit JDBC transactions
            # and release critical-section locks. A failure here fails the job
            # (the except path below rolls back whatever is still open).
            while context.get('groupStack'):
                state = context['groupStack'][-1]
                await self._finish_group(state, group_plans[state['id']], context, True)
                context['groupStack'].pop()
            if delivery_scope and branch_context is None and (owns_deliveries or event_output is not _NO_EVENT_OUTPUT):
                # The root job (or a listener-triggered job whose caller owns the
                # scope, as in the exported engine) settles its deliveries.
                # Kafka offsets / Pub/Sub acks received in "Auto" mode are settled
                # only now that the job succeeded. The job's side effects already
                # ran, so a failed confirm does not fail it: it is logged and the
                # message may be redelivered (at-least-once).
                try:
                    # A Stop must not cut this short: a receipt that is taken but neither
                    # confirmed nor released stays with this application.
                    settling = asyncio.ensure_future(self.confirm_auto_deliveries(delivery_scope))
                    await self._run_to_end(settling)
                except asyncio.CancelledError:
                    if not settling.done() or settling.cancelled() or settling.exception() is not None: raise
                    # The work is done and confirmed. Return the result, so that the job is
                    # reported as completed, and let the Stop take effect at the caller's next await.
                    stopped = asyncio.current_task()
                    stopped.uncancel()
                    stopped.cancel()
                except Exception as exc:
                    logging.getLogger(__name__).error('Message confirmation failed after job %s completed; the message may be redelivered: %s', run_id, exc)
                    self.log(logs, 'ERROR', f'Message confirmation failed; the message may be redelivered: {exc}',
                             kind='delivery', taskId=process.id, confirmationFailed=True)
                    task_state['confirmationWarning'] = str(exc)
            final_output = context['last'] if isinstance(context['last'], dict) else {'result': context['last']}
            task_state['output'] = final_output
            return finish('completed', final_output)
        except asyncio.CancelledError:
            self._active_execution.pop(run_id, None)
            # Cancellation must unwind JDBC transaction groups and critical
            # sections just like a failed execution. Without this path a
            # Debug Stop could leave a connection or lock alive on Windows.
            await self._unwind_groups(context, group_plans)
            raise
        except Exception as exc:
            await self._unwind_groups(context, group_plans)
            self.log(logs, 'ERROR', self.error_text(exc), current.id)
            if branch_output is not None:
                branch_output['error'] = exc
                branch_output.setdefault('fault', getattr(exc, 'fault', None) or self.fault_payload(exc, current.id))
            if execution_capture is not None and getattr(exc, 'fault_type', '') in ('HTTP_CLIENT_ERROR', 'HTTP_SERVER_ERROR'):
                status = getattr(exc, 'status', None)
                if isinstance(status, int) and 400 <= status <= 599:
                    execution_capture['httpStatus'] = status
            escaped = getattr(exc, 'fault', None) if isinstance(exc, ParallelBranchFault) else None
            escaped = escaped if isinstance(escaped, dict) else {}
            task_state['error'] = {'message': self.error_text(exc), 'activityId': current.id,
                                   'type': str(escaped.get('type') or getattr(exc, 'fault_type', None) or exc.__class__.__name__),
                                   'code': str(escaped.get('code') or getattr(exc, 'code', '') or '')}
            return finish('failed', {})
        finally:
            if owns_deliveries and delivery_scope:
                await self.release_delivery_scope(delivery_scope)

    def eligible_success_transitions(self, outgoing, context: dict):
        """Return every success edge eligible after an activity completes.

        Conditional and Otherwise edges form one branch family. Plain Success
        also runs whenever the activity succeeds.
        """
        def evaluate(edge):
            if edge.bw_xpath is not None:
                from .mapper_xml import bw_transition_condition
                return bw_transition_condition(edge.condition, edge.bw_xpath, lambda path: get_path(context, path),
                                               context.get('properties', {}))
            return self.condition(edge.condition, context)

        def matches(edge):
            # Several conditions can leave one activity: say which arrow failed.
            activities = getattr(context.get('_process'), 'activities', None) or ()
            name = next((item.name for item in activities if item.id == edge.target), edge.target)
            return self._named_setting(f'condition to {name}', lambda: evaluate(edge))

        conditions = [edge for edge in outgoing if edge.type == 'success_condition']
        conditional = [edge for edge in conditions if matches(edge)]
        # Older project files omitted the type on ordinary success edges;
        # preserve their historical behavior as executable success paths.
        success = [edge for edge in outgoing if edge.type in ('success', None)]
        # A matching condition is not an exclusive if/else switch.  Normal
        # success edges are also executable branches, so retain them whenever
        # they coexist with matching conditional edges. This prevents a
        # conditional branch from silently suppressing a parallel publisher,
        # logger, or audit path.
        otherwise = [edge for edge in outgoing if edge.type == 'success_no_match'] if not conditional and (conditions or not success) else []
        return [*(conditional or otherwise), *success]

    @staticmethod
    def select_group_transitions(edges, context: dict, plans: dict[str, dict]):
        """Apply Pick First semantics before the generic parallel fan-out.

        Pick First is a first-match branch construct: once execution reaches a
        branch in the group, only that eligible branch continues. Ordinary
        success fan-out remains unchanged for every other group type.
        """
        if len(edges) <= 1:
            return edges
        active = next((state for state in reversed(context.get('groupStack', []))
                       if getattr(plans.get(state.get('id'), {}).get('group'), 'type', None) == 'pick_first'), None)
        if active:
            return edges[:1]
        pick_lists = [plan for plan in plans.values() if plan['group'].type in MULTI_ROUTE_GROUPS | {'pick_first'}]
        chosen = set()
        result = []
        for edge in edges:
            matches = [plan['group'].id for plan in pick_lists if edge.target in plan['entries']]
            if any(group_id in chosen for group_id in matches):
                continue
            chosen.update(matches)
            result.append(edge)
        return result

    @staticmethod
    def begin_task_outputs(task, initial, activities, tasks):
        WorkflowRuntime.clear_task_outputs(task.id, activities, tasks)
        # Child calls receive a private activity index. A skipped local step
        # must not resolve to a same-ID caller step. Qualified task paths remain.
        if activities:
            for node in task.activities:
                activities.pop(node.id, None)
        state = {'name': task.name, 'input': snapshot_value(initial), 'activities': {}}
        tasks[task.id] = state
        return state

    @staticmethod
    def clear_task_outputs(task_id, activities, tasks):
        for activity_id, record in tasks.get(task_id, {}).get('activities', {}).items():
            if activities.get(activity_id) is record:
                activities.pop(activity_id)

    @staticmethod
    def fork_activity_records(state):
        """Own containers for a route. The finished records in them are never changed, only replaced."""
        return {'activities': dict(state['activities']),
                'tasks': {key: {**task, 'activities': dict(task.get('activities') or {})} for key, task in state['tasks'].items()}}

    @staticmethod
    def fork_call_outputs(ctx):
        baseline = dict(ctx.get('tasks', {}))
        return {'activities': dict(ctx.get('activities', {})), 'tasks': dict(baseline)}, baseline

    @staticmethod
    def publish_call_outputs(ctx, call_state, baseline):
        activities = ctx.setdefault('activities', {})
        tasks = ctx.setdefault('tasks', {})
        caller_id = ctx.get('context', {}).get('taskId')
        # Reserve even unexecuted local IDs when publishing child results.
        caller = ctx.get('_process')
        caller_records = ({node.id for node in caller.activities} if caller is not None
                          else tasks.get(caller_id, {}).get('activities', {}))
        for task_id, record in call_state['tasks'].items():
            if task_id == caller_id or record is baseline.get(task_id):
                continue
            WorkflowRuntime.clear_task_outputs(task_id, activities, tasks)
            # Match activity records by identity when a nested task shares an activity ID.
            activities.update({key: value for key, value in record.get('activities', {}).items()
                               if key not in caller_records and call_state['activities'].get(key) is value})
            tasks[task_id] = record

    @staticmethod
    def forget_activity_output(activity_id, ctx):
        task_id = ctx.get('context', {}).get('taskId')
        task_records = ctx.get('tasks', {}).get(task_id, {}).get('activities', {})
        record = task_records.pop(activity_id, None)
        activities = ctx.get('activities', {})
        if record is not None and activities.get(activity_id) is record:
            activities.pop(activity_id)
        ctx.get('_resolvedActivityInputs', {}).pop(activity_id, None)
        ctx.pop('_activityMetadata', None)

    @staticmethod
    def record_activity_output(activity: Activity, result, ctx: dict, input_value: Any = _NO_EVENT_OUTPUT):
        """Retain every executed activity result for downstream mappings and debugging."""
        # A pass-through payload (the common case) is snapshotted once and the
        # record's input and output share that copy, as they share the object.
        passed = ctx.get('_passedPayload')
        if passed is not None and passed[0] is result and passes_payload(activity):
            # Only steps that hand their input on ran since this copy was taken.
            output = passed[1]
        else:
            output = snapshot_value(result)
        if isinstance(result, (dict, list)):
            ctx['_passedPayload'] = (result, output)
        record = {'activityId': activity.id, 'name': activity.name, 'type': activity.type, 'output': output}
        input_value = ctx.get('_resolvedActivityInputs', {}).pop(activity.id, input_value)
        if input_value is not _NO_EVENT_OUTPUT:
            record['input'] = output if input_value is result else snapshot_value(input_value)
        if activity.type in ('xml', 'flat') and activity.config.get('operation') == 'parse' and isinstance(result, dict) and result.get('xml'):
            record['displayOutput'] = result['xml']
        record.update(ctx.pop('_activityMetadata', {}))
        ctx.setdefault('activities', {})[activity.id] = record
        task_id = ctx.get('context', {}).get('taskId')
        if task_id:
            task = ctx.setdefault('tasks', {}).setdefault(task_id, {'activities': {}})
            task.setdefault('activities', {})[activity.id] = record

    @staticmethod
    def record_execution_fault(ctx, fault):
        ctx['last'] = ctx['context']['error'] = fault
        if 'error' not in declared_task_variables(ctx.get('_process')):
            ctx['vars']['error'] = fault

    @staticmethod
    def fault_stack_trace(error: BaseException) -> str:
        """Standard chained traceback text without Python 3.11+ caret markers.

        traceback.format_exception locates column positions for every frame by
        scanning bytecode positions linearly and re-parsing source with ast,
        which costs milliseconds per fault in large runtime functions. Frames,
        source lines, chaining and the final exception line are unchanged.
        """
        chain, seen, current, link = [], set(), error, None
        while current is not None and id(current) not in seen and len(chain) < 16:
            seen.add(id(current))
            chain.append((current, link))
            if current.__cause__ is not None:
                current, link = current.__cause__, '\nThe above exception was the direct cause of the following exception:\n\n'
            elif current.__context__ is not None and not current.__suppress_context__:
                current, link = current.__context__, '\nDuring handling of the above exception, another exception occurred:\n\n'
            else:
                current = None
        parts = []
        for index, (item, _) in enumerate(reversed(chain)):
            if index:
                parts.append(chain[len(chain) - index][1])
            if item.__traceback__ is not None:
                parts.append('Traceback (most recent call last):\n')
                parts.extend(traceback.StackSummary.extract(traceback.walk_tb(item.__traceback__)).format())
            parts.extend(traceback.format_exception_only(type(item), item))
        return ''.join(parts)

    @staticmethod
    def error_text(error: BaseException) -> str:
        """The message of an error; never empty, so logs and faults say what failed.

        Some client libraries raise errors without a message (for example a
        refused AMQP or socket connection), often wrapped in a MinaFault that
        copies the empty message. Those report the first cause with a message,
        or else the class name of the innermost cause."""
        seen = set()
        while id(error) not in seen:
            seen.add(id(error))
            text = str(error)
            if text.strip():
                return plain_message(text)
            cause = error.__cause__ or error.__context__
            if cause is None:
                break
            error = cause
        return error.__class__.__name__

    @staticmethod
    def fault_payload(error: Exception, activity_id: str) -> dict:
        stack_trace = WorkflowRuntime.fault_stack_trace(error)
        cause = getattr(error, 'cause', None)
        # A connector may keep the original exception as the cause. Publish its
        # text, as Debug and the exported engine do, so Catch output stays JSON.
        if isinstance(cause, BaseException):
            cause = str(cause)
        return {'type': getattr(error, 'fault_type', error.__class__.__name__), 'code': str(getattr(error, 'code', '') or ''), 'message': WorkflowRuntime.error_text(error),'stackTrace': stack_trace, 'activityId': activity_id, 'details': getattr(error, 'details', {}) or {}, 'cause': cause}

    def route_catch(self, activities, ctx, fault):
        used = ctx['context'].setdefault('handledCatchIds', [])
        candidates = [activity for activity in activities if activity.type == 'catch' and activity.id not in used]

        def catches_all(config):
            # An unset Catch All only means "all" when no type/code filter is configured.
            if config.get('catchAll') in (None, ''):
                return not (config.get('errorType') or config.get('errorCode'))
            return self.as_bool(config['catchAll'])
        # Catch All handles only faults that no specific Catch matches, whatever the canvas order.
        specific = [activity for activity in candidates if not catches_all(activity.config)]
        general = [activity for activity in candidates if catches_all(activity.config)]
        general_ids = {activity.id for activity in general}
        for activity in specific + general:
            config = activity.config
            if (activity.id in general_ids
                    or (config.get('errorType') and config['errorType'] == fault['type'])
                    or (config.get('errorCode') and str(config['errorCode']) == fault['code'])):
                used.append(activity.id)
                self.log(ctx['logs'], 'WARN', f'{activity.name} caught {fault["type"]}: {fault["message"]}',
                         activity.id, kind='exception', fault=fault)
                return activity
        return None

    # A long-running job (a loop with a Log inside) must not grow without bound:
    # keep the first entries and the most recent ones, and say how many were dropped.
    MAX_JOB_LOG_ENTRIES = 5000

    # Optional callable(entry) that sees each entry as it is written (the
    # exported engine uses it to write Log activity output immediately).
    log_sink = None

    def log(self, logs, level, message, activity_id=None, **details):
        entry = {'time': log_timestamp(), 'level': level, 'message': message, 'activityId': activity_id, **trace_fields(), **details}
        logs.append(entry)
        sink = self.log_sink
        if sink is not None:
            try: sink(entry)
            except Exception:  # noqa: BLE001 - a log sink must never fail the job
                pass
        if isinstance(logs, list) and len(logs) > self.MAX_JOB_LOG_ENTRIES:
            self._bound_logs(logs)

    def add_logs(self, logs, entries):
        """Append the entries of a Sub Task, route or branch within the same limit as the job's own."""
        logs.extend(entries)
        if len(logs) > self.MAX_JOB_LOG_ENTRIES:
            self._bound_logs(logs)

    def _bound_logs(self, logs):
        # Keep the first tenth (how the job started) and the newest entries;
        # one marker entry in between counts what was dropped.
        limit = self.MAX_JOB_LOG_ENTRIES
        head = limit // 10
        marker, dropped = logs[head], 0
        if not (isinstance(marker, dict) and marker.get('kind') == 'log_truncated'):
            marker = {'time': log_timestamp(), 'level': 'WARN', 'kind': 'log_truncated', 'dropped': 1, 'activityId': None}
            logs[head] = marker
        excess = slice(head + 1, head + 1 + len(logs) - limit)
        for entry in logs[excess]:  # an entry that was dropped may itself count the dropped entries of a Sub Task
            dropped += entry.get('dropped', 1) if entry.get('kind') == 'log_truncated' else 1
        del logs[excess]
        marker['dropped'] = int(marker.get('dropped', 0)) + dropped
        marker['message'] = f"{marker['dropped']} log entries were dropped to bound memory."

    # ------------------------------------------------------------ Log activity
    _LOG_LEVELS = {'TRACE': 'DEBUG', 'DEBUG': 'DEBUG', 'INFO': 'INFO', 'WARN': 'WARN', 'WARNING': 'WARN',
                   'ERROR': 'ERROR', 'CRITICAL': 'ERROR', 'FATAL': 'ERROR'}
    # Field names whose values are masked in logged payloads.
    _LOG_SENSITIVE_KEY = re.compile(
        r'(?i)^(?:.*[-_])?(password|passwd|pwd|passphrase|secret|client[-_]?secret|private[-_]?key|api[-_]?key|access[-_]?key|'
        r'token|access[-_]?token|refresh[-_]?token|id[-_]?token|authorization|cookie|set[-_]?cookie|credentials?|'
        r'card[-_]?number|cardnumber|pan|cvv|cvc|ssn|sas[-_]?key)$')
    _LOG_MASK = '****'
    LOG_PAYLOAD_LIMIT = 65536  # characters; logPayloadLimit on the activity overrides it

    @staticmethod
    def _log_secret_values(ctx) -> list[str]:
        """Values of password-typed properties in effect for this run."""
        project = ctx.get('project')
        environment = (ctx.get('context') or {}).get('environment') or getattr(project, 'active_environment', '') or ''
        groups = getattr(project, 'properties', None) or {}
        secret_keys = set()
        if isinstance(groups, dict):
            for name, items in groups.items():
                if environment and name not in (environment, 'local', 'default', 'common', 'global'):
                    continue
                for item in items or []:
                    data_type = getattr(item, 'data_type', None) or (item.get('data_type') if isinstance(item, dict) else None)
                    key = getattr(item, 'key', None) or (item.get('key') if isinstance(item, dict) else None)
                    if data_type == 'password' and key: secret_keys.add(key)
        values = []
        for key in secret_keys:
            value = (ctx.get('properties') or {}).get(key)
            if isinstance(value, str) and len(value) >= 3:
                values.append(value)
        return sorted(set(values), key=len, reverse=True)

    def _mask_log_value(self, value, secrets, depth=0):
        if depth > 64:
            return value
        if isinstance(value, dict):
            return {key: (self._LOG_MASK if isinstance(key, str) and self._LOG_SENSITIVE_KEY.search(key) and value[key] not in (None, '')
                          else self._mask_log_value(item, secrets, depth + 1)) for key, item in value.items()}
        if isinstance(value, list):
            return [self._mask_log_value(item, secrets, depth + 1) for item in value]
        if isinstance(value, str) and secrets:
            for secret in secrets:
                if secret in value: value = value.replace(secret, self._LOG_MASK)
        return value

    def _log_template(self, message: str, ctx) -> str:
        """Fill ${...} references left in a Log message; a missing field shows as <missing: path>."""
        def replace(match):
            reference = match.group(1).strip()
            exists = True
            try:
                if '[' in reference:
                    exists, value = self.input_mapping_source('${' + reference + '}', ctx, omit_missing=True)
                else:
                    value = self.resolve('${' + reference + '}', ctx)
                    head, *rest = reference.split('.')
                    current = ctx.get(head) if head in ('input', 'last', 'vars', 'activities', 'tasks', 'context', 'properties') else None
                    if current is not None:
                        for part in rest:
                            if isinstance(current, dict) and part in current: current = current[part]
                            elif isinstance(current, list) and part.isdigit() and int(part) < len(current): current = current[int(part)]
                            else: exists = False; break
            except Exception:  # noqa: BLE001 - a bad reference is shown, not fatal
                return f'<invalid: {reference}>'
            if not exists:
                return f'<missing: {reference}>'
            return value if isinstance(value, str) else self.payload_text(value)
        return re.sub(r'\$\{([^{}]+)\}', replace, message)

    def _log_activity(self, activity, cfg, ctx):
        mappings = activity.config.get('inputMappings', {}) or {}
        raw_level = str(cfg.get('level') or 'INFO').strip().upper()
        level = self._LOG_LEVELS.get(raw_level, 'INFO')
        message = cfg.get('message')
        if message in (None, ''):
            # A mapped message that resolved to nothing is a broken mapping, not "no message".
            message = (f'{activity.name}: the message mapping resolved to no value ({mappings.get("message")})'
                       if mappings.get('message') not in (None, '') else f'{activity.name} payload')
        if not isinstance(message, str): message = self.payload_text(message)
        # Only the designer's template holds references. Text that arrives in a mapped
        # message is data: a payload containing ${properties.x} must be logged as it is.
        if '${' in message and mappings.get('message') in (None, ''): message = self._log_template(message, ctx)
        payload = cfg.get('payload', ctx['last'])
        # Treat an untouched empty payload editor as "current activity
        # payload". This keeps a Log activity useful after an inbound
        # listener/parser without requiring a redundant mapping, while
        # still honoring an explicit payload mapping.
        if payload in (None, '') and 'payload' not in mappings:
            payload = ctx['last']
        # Existing projects commonly mapped a parser branch such as
        # `${activities.<id>.output.SAPIDoc.ARTMAS05}`. That branch is the
        # JSON view of the IDoc, while the parser also publishes IDocXML
        # as the canonical XML view. Preserve the old mapping and log the
        # requested IDoc in the configured output format.
        payload_mapping = mappings.get('payload')
        if isinstance(payload_mapping, str) and '.output.' in payload_mapping and isinstance(payload, dict):
            match = re.search(r'\$\{activities\.([^\.}]+)\.output(?:\.|\})', payload_mapping)
            source_record = ctx.get('activities', {}).get(match.group(1)) if match else None
            source_output = source_record.get('output') if isinstance(source_record, dict) else None
            if isinstance(source_output, dict) and str(source_output.get('format', '')).upper() == 'XML' and source_output.get('IDocXML'):
                payload = source_output['IDocXML']
        # The "Include payload" checkbox decides when it is set. Activities saved
        # before it existed include the payload when they map one.
        # These can come from an environment property, like every other setting.
        settings = {key: self.resolve(activity.config[key], ctx)
                    for key in ('includePayload', 'maskSensitive', 'logPayloadLimit') if key in activity.config}
        # Only an explicit "off" stops masking: a reference to a missing property does not.
        mask = str(settings.get('maskSensitive', True)).strip().lower() not in ('false', '0', 'no', 'off')
        include_payload = (self.as_bool(settings['includePayload']) if 'includePayload' in settings
                           else 'payload' in mappings)
        # Secrets never reach a log: password-typed property values and
        # sensitive field names are masked, unless masking is switched off.
        if mask:
            secrets = self._log_secret_values(ctx)
            message = self._mask_log_value(message, secrets)
            if include_payload: payload = self._mask_log_value(payload, secrets)
        payload_format = None
        details = {}
        if include_payload:
            payload_format = 'XML' if isinstance(payload, str) and payload.lstrip().startswith('<') else 'JSON' if isinstance(payload, (dict, list)) else 'TEXT'
            try: limit = int(settings.get('logPayloadLimit', self.LOG_PAYLOAD_LIMIT))
            except (TypeError, ValueError): limit = self.LOG_PAYLOAD_LIMIT
            payload, truncated = self._limit_log_payload(payload, limit)
            details = {'payload': payload, 'payloadFormat': payload_format, **({'payloadTruncated': True} if truncated else {})}
        fields = cfg.get('fields')
        if isinstance(fields, dict) and fields:
            # Business fields (orderId, customer ...) attached to this entry for search.
            details['fields'] = self._mask_log_value(fields, self._log_secret_values(ctx)) if mask else fields
        event = {'level': level, 'message': message, 'activityId': activity.id, 'activityName': activity.name, **details}
        self.log(ctx.setdefault('logs', []), level, message, activity.id, activityName=activity.name,
                 **({'kind': 'library_log'} if getattr(ctx.get('_process'), 'library_origin', None) and cfg.get('message') not in (None, '') else {}),
                 **details)
        ctx['_activityMetadata'] = {'logEvent': event}
        return ctx['last']

    def _limit_log_payload(self, payload, limit):
        if limit <= 0:
            return payload, False
        text = payload if isinstance(payload, str) else self.payload_text(payload)
        if len(text) <= limit:
            return payload, False
        return text[:limit] + f'… [{len(text) - limit} more characters not logged]', True

    @staticmethod
    def _next_cron_time(expression: str, now: datetime, zone: str | None = None) -> datetime:
        try:
            return next_cron_time(expression, now, zone)
        except (ValueError, OverflowError) as error:
            raise MinaFault(str(error), fault_type='SCHEDULER') from error

    @instrument('mina.activity', lambda self, activity, ctx: None if getattr(ctx.get('_process'), 'library_origin', None) else {
        'mina.activity.id': activity.id, 'mina.activity.type': activity.type,
        'mina.task.id': ctx.get('context', {}).get('taskId', ''),
        'mina.mode': 'debug' if ctx.get('context', {}).get('debugSessionId') else 'run',
    })
    async def execute_with_policy(self, activity: Activity, ctx: dict):
        if not passes_payload(activity):
            ctx.pop('_passedPayload', None)
        policy = self.resolve(activity.config.get('errorPolicy', {}), ctx)
        outbound = self.is_outbound(activity)
        advanced = resolve_advanced_settings(activity.config.get('advanced') or {},
                                             ctx.get('properties', {}), outbound, policy, lambda value: self.resolve(value, ctx),
                                             inherit_enabled=activity.type != 'basic')
        log_payload = self.as_bool(advanced.get('logPayload', False))
        retry = RetryPlan(outbound, advanced, policy)
        operation = activity.config.get('operation', '')
        circuit = CircuitPlan(activity.type, operation, advanced)
        if circuit.enabled:
            metadata = ctx.get('context', {})
            key = (getattr(ctx.get('project'), 'id', ''), metadata.get('environment') or 'local',
                   'debug' if metadata.get('debugSessionId') else 'run', metadata.get('taskId', ''),
                   activity.id, activity.type, operation)

            def circuit_event(state):
                self.log(ctx.setdefault('logs', []), 'INFO' if state == 'closed' else 'WARN',
                         f'{activity.name} circuit {state}', activity.id, kind='circuitBreaker',
                         circuitState=state, taskId=metadata.get('taskId'))
        started = perf_counter()
        if log_payload:
            self.log(ctx.setdefault('logs', []), 'INFO', f'{activity.name} input payload: {self.payload_text(ctx.get("last"))}', activity.id)
        for attempt in range(retry.count + 1):
            ticket = None
            try:
                output_name = activity.config.get('outputName')
                if output_name and output_name in declared_task_variables(ctx.get('_process')) - shadowed_task_variables(ctx):
                    raise ValueError('Use Assign to update a declared Task Variable')
                with self.activity_circuits.attempt(key, circuit, circuit_event) if circuit.enabled else nullcontext() as ticket:
                    result = await self.execute(activity, ctx)
                if output_name: ctx['vars'][output_name] = result
                if log_payload:
                    self.log(ctx.setdefault('logs', []), 'INFO', f'{activity.name} output payload: {self.payload_text(result)}', activity.id)
                return result
            except Exception as exc:
                retry_delay = None if ticket and ticket.stops_retry else retry.delay(attempt, exc, perf_counter() - started)
                if retry_delay is not None:
                    self.log(ctx.setdefault('logs', []), 'WARN', f'{activity.name} failed; retry {attempt + 1} of {retry.count} in {retry_delay:g} seconds: {self.error_text(exc)}', activity.id)
                    if retry_delay: await asyncio.sleep(retry_delay)
                    if not retry.elapsed_limit or perf_counter() - started < retry.elapsed_limit:
                        continue
                fault = {'type': getattr(exc, 'fault_type', exc.__class__.__name__), 'description': self.error_text(exc), 'activityId': activity.id}
                if isinstance(found := getattr(exc, 'details', None), dict) and found.get('errorCount'): fault['details'] = found  # every error of the input
                if self.as_bool(policy.get('includeInput'), True): fault['input'] = ctx.get('last')
                if fault_variable := policy.get('outputVariable'):
                    if fault_variable in declared_task_variables(ctx.get('_process')) - shadowed_task_variables(ctx):
                        self.log(ctx.setdefault('logs', []), 'WARN',
                                 f'{activity.name} skipped writing its error to Task Variable "{fault_variable}". Use Assign to update it.',
                                 activity.id)
                    else:
                        ctx.setdefault('vars', {})[fault_variable] = fault
                if policy.get('action') == 'continue': return fault
                if policy.get('action') == 'ignore': return ctx.get('last')
                raise

    @staticmethod
    def as_bool(value, default=False):
        if value is None or value == '':  # a cleared field has the default, like an absent one
            return default
        return value if isinstance(value, bool) else str(value).strip().lower() in ('true','1','yes','on')

    payload_text = staticmethod(payload_text)

    @staticmethod
    def is_outbound(activity: Activity) -> bool:
        return outbound_activity(activity.type, activity.config.get('operation', ''))

    def resolve_sap_connection(self, settings: dict, ctx: dict) -> dict:
        connection_type = str(self.resolve(settings.get('connectionType', 'dedicated'), ctx)).strip().lower()
        mode = str(self.resolve(settings.get('sncMode', ''), ctx)).strip().lower()
        enabled = connection_type in {'snc', 'sncwithlogongroup'} or mode not in {'', '0', 'false', 'none', 'off'}
        optional = {'sncPartnerName', 'sncLibraryPath', 'sncMyName', 'sncQop',
                    'snc_partnername', 'snc_lib', 'snc_myname', 'snc_qop'}
        active = {k: v for k, v in settings.items() if enabled or k not in optional}
        return self._resolve_sap_settings(active, ctx)

    def _resolve_sap_settings(self, settings: dict, ctx: dict) -> dict:
        # Fetched SAP metadata is literal and read-only. Resolve a binding to
        # a catalog, but do not walk every field in an embedded catalog.
        return {key: value if key in {'idocCatalog', 'selectedIdoc'} and isinstance(value, (list, dict))
                else self.resolve(value, ctx) for key, value in settings.items()}

    @staticmethod
    def lookup_scope(ctx):
        if '_lookupTables' in ctx:
            return ctx['_lookupTables']
        project = ctx.get('project')
        environment = (ctx.get('context') or {}).get('environment') or getattr(project, 'active_environment', 'local')
        tables = {}
        for name, layers in getattr(project, 'lookup_tables', {}).items():
            tables[name] = LookupIndex(layers['*'])
            tables[name].update(layers.get(environment, {}))
            tables[name].update(copy.deepcopy(ctx.get('_lookupOverrides', {}).get(name, {})))
        # A job owns its snapshot. Concurrent jobs, profiles and projects never share mutable state.
        ctx['_lookupTables'] = tables
        return tables

    def resolve_activity_config(self, activity: Activity, ctx: dict):
        # Resolve environment, input, variable, and previous-output expressions in every activity field.
        literal_keys = {'script', 'libraries', 'outputs', 'sourceSchema', 'mappings', 'inputMappings', 'targetSchema', 'targetSchemaText', 'sourceSchemaText', 'schemaText', 'interfaceSchemaText', 'lookupTables', 'testCases', 'templateHistory', 'customFunctions', 'contractBaseline', 'xmlSource', 'xmlStylesheet', 'xmlNamespaces', 'xmlVariables', 'sourceTypeOverrides', 'sourceCoercions'}
        if activity.type == 'basic' and activity.config.get('operation') == 'external_command':
            # Quotes around a program path belong to argv parsing, not a string literal.
            for key in ('command', 'commandToExecute'):
                command = activity.config.get(key)
                if isinstance(command, str) and '${properties.' not in command and '${connections.' not in command and command.startswith(('"', "'")):
                    literal_keys.add(key)
        resolve_settings = self._resolve_sap_settings if activity.type == 'sap' else self.resolve
        if activity.type == 'file':
            refuse_changes({key: fill_properties(value, ctx.get('properties')) if isinstance(value, str) and value.startswith('${') else value
                            for key, value in activity.config.items()})
        tables = self.lookup_scope(ctx)
        if activity.config.get('lookupTables'):
            tables = {**tables, **activity.config['lookupTables']}
        local = {**ctx, '_lookupTables': tables}
        cfg = resolve_settings({key: value for key, value in activity.config.items() if key not in literal_keys | {'advanced', 'errorPolicy'}}, local)
        cfg.update({key: value for key, value in activity.config.items() if key in literal_keys})
        if tables and activity.type in ('mapper', 'transform', 'ai_transform'):
            cfg['lookupTables'] = tables
        if activity.type == 'http' and cfg.get('operation') == 'write_precondition':
            # HTTP entity tags include their quotes. The expression resolver
            # otherwise treats a strong tag as a quoted string literal.
            from .http_policy import _entity_tags

            def restore_tags(raw, resolved):
                if isinstance(raw, list) and isinstance(resolved, list) and len(raw) == len(resolved):
                    return [restore_tags(a, b) for a, b in zip(raw, resolved)]
                if isinstance(raw, str) and '${' not in raw and _entity_tags(raw):
                    return raw
                return resolved

            if 'currentETag' in cfg:
                cfg['currentETag'] = restore_tags(activity.config['currentETag'], cfg['currentETag'])
            headers = activity.config.get('headers')
            if isinstance(headers, dict) and isinstance(cfg.get('headers'), dict):
                for name, raw in headers.items():
                    if name.lower() in ('if-match', 'if-none-match'):
                        cfg['headers'][name] = restore_tags(raw, cfg['headers'].get(name))
        if activity.type in ('mapper', 'transform', 'ai_transform') and (cfg.get('targetSchemaId') or cfg.get('generatedXmlBinding') and cfg.get('sourceSchemaId')):
            from .xsd_catalog import inherit_schema_selection
            schemas = getattr(ctx.get('project'), 'schemas', ())
            if cfg.get('targetSchemaId'):
                asset = find_schema(schemas, cfg['targetSchemaId'])
                if not asset or not asset.content:
                    raise MinaFault('Selected DataCompose target schema was not found', fault_type='ValidationException')
                cfg.update(targetSchema={}, targetSchemaText=inherit_schema_selection(asset.content, cfg.get('targetSchemaText')),
                           xmlTargetSchemaPath=asset.source_path or asset.name)
            if cfg.get('generatedXmlBinding') and cfg.get('sourceSchemaId'):
                source = find_schema(schemas, cfg['sourceSchemaId'])
                if source and source.content:
                    cfg['sourceSchemaText'] = inherit_schema_selection(source.content, cfg.get('sourceSchemaText'))
        mapped_input = {}
        execution_scope = str(ctx.get('context', {}).get('executionId') or ctx.get('context', {}).get('debugSessionId') or '')
        if execution_scope: cfg['_executionScope'] = execution_scope
        mapped_input = self.map_input_values(activity.config.get('inputMappings', {}), local)
        merge_mapped_input(cfg, mapped_input, activity.config.get('inputMappings') or {})
        for key, rule in (activity.config.get('inputMappings') or {}).items():
            # Only a path written in the mapping itself or in a property; incoming data never selects a project file.
            if (isinstance(mapped_input.get(key), str) and mapped_input[key].startswith(PROJECT_FILE)
                    and (PROJECT_FILE in str(rule) or mapped_input[key] in [item for item in (ctx.get('properties') or {}).values() if isinstance(item, str)])
                    and re.search(r'(?:path|file|filename)$', key, re.I) and 'project' in ctx):
                cfg[key] = resolve_file(mapped_input[key], ctx['project'])
        if activity.type in ('start', 'end', 'json'): cfg['_mappedInput'] = mapped_input
        for key, value in ctx.get('_debugInputOverrides', {}).get(activity.id, {}).items():
            self.assign_path(cfg, key, value)
            self.assign_path(mapped_input, key, copy.deepcopy(value))
        if activity.type == 'kafka':
            if mapped_input.get('partitionId') not in (None, ''):
                cfg['assignCustomPartition'] = True
            if mapped_input.get('topic'):
                cfg['destination'] = mapped_input['topic']
            if 'message' in mapped_input and 'data' not in mapped_input:
                cfg.pop('data', None)
        if activity.config.get('inputMappings') or ctx.get('_debugInputOverrides', {}).get(activity.id):
            ctx.setdefault('_resolvedActivityInputs', {})[activity.id] = mapped_input
        if activity.type in ('ftp','sftp','http','http_listener','http_response','rest','soap','sap') and cfg.get('resourceId'):
            shared = ctx['resources'].get(cfg['resourceId'])
            if not shared and activity.type == 'sap' and cfg.get('operation') == 'idoc_parser': return cfg
            if not shared: raise RuntimeError(f'{activity.name} requires a valid shared connection')
            shared_settings = (self.resolve_sap_connection(shared.config, ctx) if activity.type == 'sap'
                               else resolve_settings(shared.config, ctx))
            cfg = (merge_http_config(shared_settings, cfg) if activity.type in ('http','rest','soap','http_listener')
                   else sap_settings(shared_settings, cfg) if activity.type == 'sap' else {**shared_settings, **cfg})
        return cfg

    async def resolve_execution_config(self, activity: Activity, ctx: dict):
        mappings = activity.config.get('inputMappings') or {}
        if not (mappings.get(INPUT_OCCURRENCES) or any(isinstance(rule, dict) and
                rule.get('$rule') in ('for-each', 'for-each-group', 'copy-of') for rule in mappings.values())):
            return self.resolve_activity_config(activity, ctx)
        # Never publish a late worker result into a cancelled job or debugger frame.
        stop = threading.Event()
        local = {**ctx, '_mappingCancelled':stop.is_set, '_resolvedActivityInputs':{}}
        try:
            cfg = await asyncio.to_thread(self.resolve_activity_config, activity, local)
        except asyncio.CancelledError:
            stop.set()
            raise
        ctx.setdefault('_resolvedActivityInputs', {}).update(local['_resolvedActivityInputs'])
        return cfg

    async def execute(self, activity: Activity, ctx: dict):
        if activity.type in ('kafka', 'pubsub', 'ems', 'jms', 'amqp') and activity.config.get('deliveryRecovery'):
            from .delivery_recovery import deliver
            return await deliver(activity, ctx, self._execute_activity)
        return await self._execute_activity(activity, ctx)

    async def _execute_activity(self, activity: Activity, ctx: dict):
        if message := transport_placeholder_message(activity.config):
            raise ValueError(message)
        cfg = await self.resolve_execution_config(activity, ctx)
        if (activity.type, cfg.get('operation')) in (('file', 'write'), ('basic', 's3_put')):
            field = 'binaryContent' if activity.type == 'file' else 'contentBase64'
            source = (cfg.get('inputMappings') or {}).get(field)
            overrides = ctx.get('_debugInputOverrides', {}).get(activity.id, {})
            text_selected = (activity.type == 'file' and 'textContent' in cfg
                             and str(cfg.get('writeAs') or 'Text').lower() != 'binary')
            if (not text_selected and field not in overrides and cfg.get(field) in (None, '')
                    and isinstance(source, str) and re.fullmatch(r'\$\{[^}]+\}', source.strip())
                    and (cfg.get(field) is None or not self.input_mapping_source(source, ctx, omit_missing=True)[0])):
                raise MinaFault(f'{activity.name}: missing binary input for {field}', fault_type='InvalidInputException')
        if activity.type == 'start':
            mapped = cfg['_mappedInput']
            return mapped_boundary(mapped, 'payload', ctx['input'], cfg.get('inputMappings'))
        if activity.type == 'end':
            mapped = cfg['_mappedInput']
            return mapped_boundary(mapped, 'result', ctx['last'], cfg.get('inputMappings'))
        if activity.type == 'timer':
            now = datetime.now(timezone.utc)
            environment = str(ctx.get('context', {}).get('environment') or '').lower()
            # The designer's Run once option is intended for local Run/Debug.
            # Debug sessions may execute against a named environment profile
            # (for example production), so identify Debug explicitly rather
            # than accidentally making it wait for the production schedule.
            is_debug = bool(ctx.get('context', {}).get('debugSessionId'))
            run_once = self.as_bool(cfg.get('runOnceOnLocalStart'), True) and (environment == 'local' or is_debug)
            mode = str(cfg.get('scheduleMode') or 'dateTime').strip().lower()
            if run_once:
                scheduled = now
                trigger_mode = 'local-run-once'
            elif mode == 'cron':
                scheduled = self._next_cron_time(str(cfg.get('cronExpression') or ''), now, cfg.get('timezone'))
                trigger_mode = 'cron'
            else:
                raw = str(cfg.get('scheduledDateTime') or '').strip()
                if not raw: raise MinaFault('Scheduler requires a date/time or local Run once option', fault_type='SCHEDULER')
                try:
                    scheduled = datetime.fromisoformat(raw.replace('Z', '+00:00'))
                    if scheduled.tzinfo is None:
                        # The editor stores a zone-less datetime-local value plus its Time zone choice.
                        utc, zone = str(cfg.get('timezone') or 'local').strip().upper() == 'UTC', schedule_zone(cfg.get('timezone'))
                        scheduled = scheduled.replace(tzinfo=zone or timezone.utc) if utc or zone else scheduled.astimezone()
                    scheduled = scheduled.astimezone(timezone.utc)
                except CronScheduleError as error: raise MinaFault(str(error), fault_type='SCHEDULER') from error
                except ValueError as error: raise MinaFault(f'Invalid scheduler date/time: {raw}', fault_type='SCHEDULER') from error
                trigger_mode = 'dateTime'
            delay = max(0.0, (scheduled - now).total_seconds())
            self.log(ctx['logs'], 'INFO', f'Scheduler armed for {scheduled.isoformat()}', activity.id, kind='scheduler', triggerMode=trigger_mode, waitSeconds=round(delay, 3))
            if waiting := ctx.get('_timerWaiting'): waiting(delay)
            # One long sleep follows another clock than the schedule: after a correction of the
            # system time it ended early, and a cron job then ran twice for the same time.
            while (left := (scheduled - datetime.now(timezone.utc)).total_seconds()) > 0:
                await asyncio.sleep(min(left, 30.0))
            fired = datetime.now(timezone.utc)
            return {'scheduledTime': scheduled.isoformat(), 'actualTime': fired.isoformat(), 'sequence': 1, 'triggerMode': trigger_mode, 'payload': ctx['last']}
        if activity.type == 'basic':
            operation = str(cfg.get('operation') or 'empty')
            if operation in {'join_records', 'compare_records'}:
                from .record_tools import execute
                return await asyncio.to_thread(execute, operation, cfg)
            if operation == 'control_totals':
                from .control_totals import execute
                return await asyncio.to_thread(execute, cfg)
            if operation in {'watermark_read', 'watermark_save'}:
                from .watermark_state import execute
                return await asyncio.to_thread(execute, operation, cfg)
            if operation in {'store_message', 'take_message', 'settle_message', 'find_changes', 'confirm_changes',
                             'golden_match', 'golden_get'}:
                from .integration_stores import execute, scope_of
                # One application and environment, like the Control Plane's view of these stores.
                cfg['_storeScope'] = scope_of(getattr(ctx.get('project'), 'id', None),
                                              ctx.get('_variableEnvironment') or ctx.get('context', {}).get('environment'))
                return await asyncio.to_thread(execute, operation, cfg, cfg.get('payload', ctx['last']))
            if operation == 'mcp_server':
                from .mcp_server import execute
                project = ctx.get('project')
                if not project: raise RuntimeError('MCP Server requires project execution context')

                async def call(task, arguments):
                    # Arguments are data: they are passed as the previous output, never as a mapping expression.
                    step = Activity(id=activity.id, type='call_task', name=activity.name, config={'operation': 'call', 'taskId': task.id})
                    return await self._execute_activity(step, {**ctx, 'last': arguments, '_resolvedActivityInputs': {}, '_debugInputOverrides': {}})
                return await execute(cfg, ctx['last'], project, str(ctx.get('context', {}).get('taskId') or ''), call)
            if operation in {'cache_get', 'cache_put', 'cache_delete', 'rate_limit', 'claim_check_store',
                             'claim_check_retrieve', 'claim_check_delete', 'resequence'}:
                from .integration_patterns import execute
                # Same application scope as shared variables: project, environment, library alias.
                origin = getattr(ctx.get('_process'), 'library_origin', None) or {}
                cfg['_patternScope'] = [getattr(ctx.get('project'), 'id', None),
                                        ctx.get('_variableEnvironment') or ctx.get('context', {}).get('environment') or 'local',
                                        origin.get('alias')]
                return await execute(operation, cfg, cfg.get('payload', ctx['last']))
            if operation in {'signal_wait', 'signal_notify'}:
                from .signals import execute
                # Signals are shared by the jobs of one application, like shared variables.
                origin = getattr(ctx.get('_process'), 'library_origin', None) or {}
                cfg['_patternScope'] = [getattr(ctx.get('project'), 'id', None),
                                        ctx.get('_variableEnvironment') or ctx.get('context', {}).get('environment') or 'local',
                                        origin.get('alias')]
                return await execute(operation, cfg, cfg.get('payload', ctx['last']))
            if operation in {'hl7_parse', 'hl7_render', 'hl7_ack', 'mllp_send'}:
                from .hl7 import execute
                return await asyncio.to_thread(execute, operation, cfg, cfg.get('payload', ctx['last']))
            if operation in {'mllp_receive', 'mllp_reply'}:
                from .mllp_listener import receive, reply
                return await (receive(self, cfg, ctx, activity.id) if operation == 'mllp_receive' else reply(self, cfg, ctx))
            if operation in {'mqtt_publish', 'mqtt_receive'}:
                from .mqtt_connector import execute, receive
                if operation == 'mqtt_receive':
                    return await receive(self, cfg, ctx)
                return await asyncio.to_thread(execute, operation, cfg, cfg.get('payload', ctx['last']))
            if operation in {'yaml_parse', 'yaml_render'}:
                from .yaml_documents import execute
                return await asyncio.to_thread(execute, operation, cfg, cfg.get('payload', ctx['last']))
            if operation in {'copybook_parse', 'copybook_render', 'copybook_layout'}:
                from .copybook import execute
                return await asyncio.to_thread(execute, operation, cfg, cfg.get('payload', ctx['last']))
            if operation in {'protobuf_parse', 'protobuf_render', 'grpc_invoke'}:
                from .protobuf_grpc import execute
                return await asyncio.to_thread(execute, operation, cfg, cfg.get('payload', ctx['last']))
            if operation in {'compress_payload', 'decompress_payload', 'transcode_payload_text', 'pack_zip_payload', 'unpack_zip_payload'}:
                from .payload_codecs import execute
                return await asyncio.to_thread(execute, operation, cfg, cfg.get('payload', ctx['last']))
            if operation in {'edi_parse', 'edi_split', 'edi_render', 'edi_ack_create', 'edi_ack_read', 'as2_send', 'as2_receive', 'as2_receipt', 'as2_lookup', 'as2_mdn_receive', 'as2_mdn_deliver'}:
                from .trading_partner import execute
                partner = ctx['resources'].get(cfg.get('resourceId'))
                profile = self.resolve(partner.config, ctx) if partner and partner.type == 'trading_partner' else None
                return await asyncio.to_thread(execute, operation, cfg, cfg.get('payload', ctx['last']),
                                               partner.id if profile is not None else '', profile)
            if operation in {'s3_list', 's3_get', 's3_put', 's3_event', 'sqs_send', 'sqs_receive', 'sqs_ack', 'cdc_receive', 'cdc_ack'}:
                from .platform_connectors import execute
                return await asyncio.to_thread(execute, operation, cfg, cfg.get('payload', ctx['last']))
            if operation in {'email_send', 'email_receive', 'email_parse', 'graphql_invoke', 'ldap_search', 'ldap_modify'}:
                # Shared SMTP, IMAP, LDAP or HTTP connection; the module checks its type.
                shared = (ctx.get('resources') or {}).get(cfg.get('resourceId')) if cfg.get('resourceId') else None
                args = (shared.type if shared else None, self.resolve(shared.config, ctx) if shared else None)
                if operation.startswith('email_'):
                    from .email_connectors import execute
                    if operation == 'email_receive':
                        stopping = threading.Event()
                        return await self._receive_batch(lambda: execute(operation, cfg, None, *args, stopping), ctx, False, stopping)
                    return await asyncio.to_thread(execute, operation, cfg, cfg.get('payload', ctx['last']), *args)
                if operation == 'graphql_invoke':
                    from .graphql_connector import execute
                    cfg['_httpScope'] = getattr(ctx.get('project'), 'id', None) or str(id(self))
                    return await asyncio.to_thread(execute, operation, cfg, *args)
                from .directory_connectors import execute
                return await asyncio.to_thread(execute, operation, cfg, *args)
            if operation in {'asyncapi_validate', 'cloudevent_encode', 'cloudevent_decode'}:
                from .event_contracts import execute
                return await asyncio.to_thread(execute, operation, cfg, cfg.get('payload', ctx['last']))
            if operation in {'jwt_sign', 'jwt_verify', 'encrypt_payload', 'decrypt_payload', 'sign_payload', 'verify_signature'}:
                from .security_activities import execute
                # The saved config proves keys are property-bound, not inline or recorded inputs.
                return await asyncio.to_thread(execute, operation, cfg, cfg.get('payload', ctx['last']), activity.config)
            if operation in {'webhook_verify', 'webhook_sign', 'hash_payload', 'schedule_window', 'render_template',
                             'json_patch', 'query_records'}:
                from .integration_toolkit import execute
                # The saved config proves webhook secrets are property-bound, not inline or recorded inputs.
                return await asyncio.to_thread(execute, operation, cfg, cfg.get('payload', ctx['last']), activity.config)
            if operation == 'odata_query':
                from .odata_connector import execute
                shared = (ctx.get('resources') or {}).get(cfg.get('resourceId')) if cfg.get('resourceId') else None
                cfg['_httpScope'] = getattr(ctx.get('project'), 'id', None) or str(id(self))
                return await asyncio.to_thread(execute, operation, cfg, shared.type if shared else None,
                                               self.resolve(shared.config, ctx) if shared else None)
            if operation in {'data_mask', 'validate_document'}:
                from .data_quality import execute
                return await asyncio.to_thread(execute, operation, cfg, cfg.get('payload', ctx['last']),
                                               tuple(getattr(ctx.get('project'), 'schemas', ()) or ()), activity.config)
            if operation in {'deduplicate', 'message_receipt', 'replay_messages', 'aggregate_messages', 'split_records'}:
                return await asyncio.to_thread(mediation_operation, operation, cfg, cfg.get('payload', ctx['last']))
            if operation == 'empty': return ctx['last']
            if operation in {'assign', 'get_process_variable'}:
                shadowed = shadowed_task_variables(ctx)
                variables = [variable for variable in getattr(ctx.get('_process'), 'task_variables', ())
                             if variable.name not in shadowed]
                declared = {variable.name: variable.data_type for variable in variables}
                bindings = {variable.name: (variable.schema_id, variable.schema_root) for variable in variables if variable.schema_id}
                assets = {item.id: item for item in getattr(ctx.get('project'), 'schemas', ())} if bindings else {}
                return access_task_variable(operation, cfg, ctx['vars'], ctx['last'], declared, bindings, assets)
            if operation == 'checkpoint':
                checkpoint_id, created = str(uuid.uuid4()), log_timestamp()
                checkpoint = {'checkpointId': checkpoint_id, 'name': str(cfg.get('checkpointName') or activity.name), 'timestamp': created, 'activityId': activity.id}
                if self.as_bool(cfg.get('includeProcessState'), True):
                    try:
                        checkpoint['state'] = copy.deepcopy({key: ctx.get(key, {}) for key in ('last', 'vars', 'context')})
                    except Exception as exc:
                        raise MinaFault('Unable to snapshot checkpoint state', fault_type='CheckpointException') from exc
                ctx.setdefault('checkpoints', []).append(checkpoint)
                self.log(ctx['logs'], 'INFO', f"Checkpoint created: {checkpoint['name']}", activity.id, kind='checkpoint', checkpointId=checkpoint_id)
                return {key: value for key, value in checkpoint.items() if key != 'state'}
            if operation == 'sleep':
                unit = str(cfg.get('unit') or 'milliseconds').strip().lower()
                try:
                    duration = cfg.get('duration')
                    if isinstance(duration, bool):
                        raise ValueError
                    seconds = float(0 if duration in (None, '') else duration) * {
                        'minutes': 60, 'seconds': 1, 'milliseconds': .001}[unit]
                    if seconds < 0 or not math.isfinite(seconds * 1000):
                        raise ValueError
                except (KeyError, TypeError, ValueError, OverflowError) as exc:
                    raise MinaFault('Sleep requires a finite nonnegative duration in milliseconds, seconds or minutes',
                                    fault_type='InvalidInputException') from exc
                await asyncio.sleep(seconds)
                return {'sleptMilliseconds': round(seconds * 1000), 'payload': ctx['last']}
            if operation == 'get_context': return dict(ctx.get('context', {}))
            if operation == 'set_context':
                values = cfg.get('values', {})
                if not isinstance(values, dict): raise MinaFault('Set Process Context requires an object', fault_type='InvalidInputException')
                ctx['context'].update(values); return {'context': dict(ctx['context'])}
            if operation in {'get_shared_variable', 'set_shared_variable'}:
                origin = getattr(ctx.get('_process'), 'library_origin', None) or {}
                project = ctx.get('project')
                application = (getattr(project, 'id', None),
                               ctx.get('_variableEnvironment') or ctx.get('context', {}).get('environment') or 'local', origin.get('alias'))
                return self.shared_variables.access(operation, cfg, ctx['last'], application=application,
                                                    job=ctx.setdefault('_jobVariables', {}),
                                                    application_state=ctx.get('_applicationVariables'),
                                                    declarations=() if origin else getattr(project, 'shared_variables', ()),
                                                    assets=getattr(project, 'schemas', ()))
            if operation == 'external_command':
                command = str(cfg.get('command') or cfg.get('commandToExecute') or '').strip()
                if not command: raise MinaFault('External Command requires a command to execute', fault_type='InvalidInputException')
                split = str(cfg.get('outputLineSplitting') or 'None')
                token = str(cfg.get('splitToken') or '')
                if split == 'AtSpecifiedToken' and not token:
                    raise MinaFault('A split token is required', fault_type='InvalidInputException')
                encoding = cfg.get('encoding') or 'utf-8'
                try:
                    arguments = shlex.split(command, posix=os.name != 'nt')
                    if os.name == 'nt':
                        arguments = [item[1:-1] if len(item) > 1 and item[0] == item[-1] and item[0] in ('"', "'") else item for item in arguments]
                    if not arguments or not arguments[0]:
                        raise ValueError('External Command is empty')
                    raw_timeout = cfg.get('timeoutSeconds')
                    timeout = float(300 if raw_timeout in (None, '') else raw_timeout)
                    if isinstance(raw_timeout, bool) or not math.isfinite(timeout) or timeout <= 0:
                        raise ValueError('Timeout must be a positive finite number of seconds')
                    # Check both codec directions before allowing command side effects.
                    'test'.encode(encoding).decode(encoding)
                    environment = cfg.get('environment')
                    if environment in (None, ''):
                        environment = {}
                    if isinstance(environment, str):
                        entries = [item.split('=', 1) for item in environment.split(',') if item.strip()]
                        if any(len(pair) != 2 for pair in entries):
                            raise ValueError('Environment entries must use NAME=value')
                        environment = {key.strip(): value for key, value in entries}
                    if not isinstance(environment, dict) or any(not str(k) or '=' in str(k) for k in environment):
                        raise ValueError('Expected environment variables as an object or NAME=value pairs')
                    process_env = {} if self.as_bool(cfg.get('replaceEnvironment')) else dict(os.environ)
                    process_env.update({str(key): str(value) for key, value in environment.items()})
                    value = cfg.get('input')
                    if isinstance(value, (dict, list)):  # a mapped document is sent as JSON, not a Python repr
                        value = dumps_exact(value, ensure_ascii=False)
                    from .text_safety import decode_received, split_lines, text_bytes
                    stdin = value if isinstance(value, bytes) else text_bytes(str('' if value is None else value), '', encoding)
                except (ValueError, LookupError, TypeError, OverflowError) as exc:
                    raise MinaFault(str(exc), fault_type='InvalidInputException') from exc
                try:
                    # Own process group on POSIX so a timeout can stop the whole tree.
                    process = await asyncio.create_subprocess_exec(*arguments, cwd=str(cfg.get('workingDirectory') or '').strip() or None, env=process_env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                                                                   **({} if os.name == 'nt' else {'start_new_session': True}))
                except (OSError, ValueError) as exc:
                    raise MinaFault(f'The command {arguments[0]!r} could not be started: {exc}', fault_type='CommandExecutionError') from exc
                try:
                    stdout, stderr = await asyncio.wait_for(process.communicate(stdin), timeout=timeout)
                except (asyncio.CancelledError, asyncio.TimeoutError) as exc:
                    if process.returncode is None:
                        await self._kill_process_tree(process)
                    await process.wait()
                    if isinstance(exc, asyncio.CancelledError):
                        raise
                    raise MinaFault('External command exceeded its timeout', fault_type='CommandExecutionError') from exc
                output, error = decode_received(stdout, encoding), decode_received(stderr, encoding)
                output_file = str(cfg.get('outputFile') or cfg.get('outputFilename') or '').strip()
                if output_file:
                    try: Path(output_file).write_bytes(text_bytes(output + error, '', encoding))
                    except (OSError, ValueError) as exc: raise MinaFault(str(exc), fault_type='FileIOError') from exc
                if split == 'AtOperatingSystemLineEnd': output, error = split_lines(output), split_lines(error)
                elif split == 'AtSpecifiedToken':
                    output, error = output.split(token), error.split(token)
                return {'returnCode': process.returncode, 'output': output if self.as_bool(cfg.get('provideCommandOutput'), True) else None, 'error': error if self.as_bool(cfg.get('provideCommandOutput'), True) else None, 'outputFile': output_file or None}
            raise RuntimeError(f'Unsupported Basic/General operation {operation}')
        if activity.type == 'catch': return ctx.get('context', {}).get('error') or ctx['last']
        if activity.type == 'throw':
            raise configured_fault(cfg)
        if activity.type == 'rethrow':
            fault = ctx.get('context', {}).get('error')
            if not fault: raise MinaFault('Rethrow requires an active caught exception', fault_type='RethrowException')
            raise MinaFault(fault.get('message', 'Rethrown exception'), fault_type=fault.get('type', 'RethrowException'), code=fault.get('code', ''), details=fault.get('details', {}), cause=fault)
        if activity.type in ('http_listener',) or (activity.type == 'rest' and cfg.get('operation') == 'receiver') or (activity.type == 'soap' and cfg.get('operation') == 'service'):
            return ctx['last']
        if activity.type == 'http_response':
            # Configuration and Input mappings are already resolved. Literal API
            # examples may contain ${...} text and must not be evaluated twice.
            from .http_messages import response_message
            return {'__httpResponse': True, **response_message(cfg,ctx.get('last'))}
        if activity.type == 'log':
            try:
                return self._log_activity(activity, cfg, ctx)
            except MinaFault:
                raise
            except Exception as error:  # noqa: BLE001 - surfaced as the documented LOGGING fault
                raise MinaFault(f'{activity.name} could not write its log entry: {error}', fault_type='LOGGING') from error
        if activity.type == 'confirm':
            # SAP IDoc listeners carry their transaction handle out-of-band in
            # the workflow transport.  An explicit Confirm activity can close
            # that tRFC immediately, allowing SAP to deliver the next IDoc
            # while downstream activities continue.  This is deliberately
            # opt-in: failures after this point cannot roll the IDoc back.
            transport = ctx.get('transport') or {}
            sap_delivery_id = transport.get('deliveryId')
            sap_listener_key = transport.get('listenerKey')
            if sap_delivery_id and sap_listener_key and not transport.get('completed'):
                try:
                    sap_adapter.acknowledge_idoc(sap_listener_key, sap_delivery_id, True)
                except MinaFault: raise
                except Exception as exc:
                    raise MinaFault(str(exc), fault_type='SAP_EARLY_CONFIRM_FAILED') from exc
                transport['completed'] = True
                transport['earlyConfirmed'] = True
                return {'confirmed': True, 'count': 1, 'ackIds': [str(sap_delivery_id)], 'technologies': ['SAP'], 'early': True}
            previous = ctx['last'] if isinstance(ctx['last'], dict) else {}
            handles = cfg.get('ackIds') or cfg.get('ackId')
            if not handles and not ({'ackId', 'ackIds'} & (activity.config.get('inputMappings') or {}).keys()):
                handles = previous.get('ackIds') or previous.get('ackId') or previous.get('AckID')
            if not handles:
                if self.as_bool(cfg.get('failIfMissing'), True):
                    raise RuntimeFault('Confirm Message requires an acknowledgement handle from a client/manual receiver',
                                       fault_type='ACKNOWLEDGEMENT_NOT_FOUND')
                return {'confirmed': False, 'count': 0, 'ackIds': [], 'technologies': []}
            try:
                return await self._run_to_end(self.confirm_messages(handles, owner=self._memory_owner(ctx) if ctx.get('project') is not None else None))
            except MinaFault: raise
            except Exception as exc:  # the broker rejected the settle
                raise MinaFault(str(exc), fault_type='ACKNOWLEDGEMENT_FAILED') from exc
        if activity.type in ('mapper', 'transform', 'ai_transform'):
            if self.as_bool(cfg.get('streamEnabled', False)):
                plan = await execute_transform_activity(cfg, ctx.get('last'), ctx.get('attributes'), ctx.get('vars'), getattr(ctx.get('project'), 'schemas', ()), kind='mapper', mapping_context={key: ctx.get(key, {}) for key in ('properties', 'activities', 'context', 'tasks', 'attributes', '_iterationFocus')})
                return plan['output']
            if (cfg.get('xmlStylesheet') or cfg.get('generatedXmlBinding') or cfg.get('sourceCoercions') or cfg.get('nativeXmlOutput')
                    or has_linked_xsd(cfg.get('targetSchema') or cfg.get('targetSchemaText'))):
                cfg['xmlSchemaDocuments'] = {**(activity.config.get('xmlSchemaDocuments') or {}),
                    **{asset.source_path or asset.name: asset.content for asset in getattr(ctx.get('project'), 'schemas', [])
                       if (asset.source_path or asset.name).lower().endswith('.xsd')}}
            source = {
                **(ctx['last'] if isinstance(ctx.get('last'), dict) else {}),
                'last': ctx.get('last'), 'input': ctx.get('input'),
                'properties': ctx.get('properties', {}), 'vars': ctx.get('vars', {}),
                'context': ctx.get('context', {}), 'activities': ctx.get('activities', {}),
                '_iterationFocus': ctx.get('_iterationFocus', {}),
            }
            functions = list({item['name']: item for item in [*cfg.get('customFunctions', []), *[item.model_dump() for item in getattr(ctx.get('project'), 'custom_functions', [])]]}.values())
            return await execute_mapping_async(source, activity.config.get('mappings'), {**cfg, 'customFunctions': functions})
        if activity.type == 'script_transform':
            try:
                plan = await execute_transform_activity(cfg, ctx.get('last'), ctx.get('attributes'), ctx.get('vars'), getattr(ctx.get('project'), 'schemas', ()))
                if plan['variables'].keys() & (declared_task_variables(ctx.get('_process')) - shadowed_task_variables(ctx)):
                    raise ValueError('Use Assign to update a declared Task Variable')
                if plan['attributesChanged']: ctx['attributes'] = plan['attributes']
                ctx.setdefault('vars', {}).update(plan['variables'])
                return plan['output']
            except ScriptTransformError as exc:
                raise MinaFault(str(exc), fault_type=getattr(exc, 'fault_type', 'SCRIPT_TRANSFORM_SYNTAX'), cause=exc.__class__.__name__) from exc
        if activity.type == 'sap':
            resource = ctx['resources'].get(cfg.get('resourceId'))
            parser = cfg.get('operation') == 'idoc_parser'
            # Only SAP's own IDoc library takes settings (its driver folder) from a connection.
            if (not resource or resource.type != 'sap') and (not parser or uses_jidoc_library(cfg)): raise SapConfigurationError('SAP activity requires an SAP ECC shared connection', code='CONNECTION_RESOURCE', cause='RuntimeError')
            sap_cfg = cfg
            # SAP's TID manager is a separate shared resource in the reference
            # plug-in. Resolve it here so the listener uses the configured
            # durable store instead of silently falling back to a process-local
            # file. Keep the fallback for older projects that never selected a
            # TID resource.
            operation = cfg.get('operation', 'invoke_rfc_bapi')
            if operation in ('idoc_listener', 'rfc_bapi_listener'):
                tid_resource_id = cfg.get('tidManagerId')
                tid_resource = ctx['resources'].get(tid_resource_id) if tid_resource_id else None
                if tid_resource and tid_resource.type == 'sap_tid':
                    tid_cfg = self.resolve(tid_resource.config, ctx)
                    if str(tid_cfg.get('mode') or 'active').lower() not in ('none', 'disabled', 'off', 'false', '0'):
                        configured_store = tid_cfg.get('storageFile') or tid_cfg.get('tidStorePath') or tid_cfg.get('url')
                        if configured_store:
                            sap_cfg['tidStorePath'] = configured_store
                    else:
                        sap_cfg['tidManagement'] = 'disabled'
            members = getattr(ctx.get('_process'), 'activities', None) or ()
            if parser:
                sap_cfg = idoc_parser_config(sap_cfg, members, ctx['resources'], getattr(ctx.get('project'), 'schemas', ()))
            catalog = [item for item in sap_cfg.get('idocCatalog') or [] if item.get('idocType') == sap_cfg.get('idocType')]
            extension = str(sap_cfg.get('extensionType') or '')
            selected_idoc = next((item for item in catalog if str(item.get('extensionType') or '') == extension), None) or next(iter(catalog), None) or sap_cfg.get('selectedIdoc')
            if selected_idoc:
                sap_cfg = {**sap_cfg, 'selectedIdoc': selected_idoc, 'idocType': sap_cfg.get('idocType') or selected_idoc.get('idocType'), 'extensionType': sap_cfg.get('extensionType') or selected_idoc.get('extensionType',''), 'release': sap_cfg.get('release') or selected_idoc.get('release',''), 'idocSchema': selected_idoc.get('schema')}
            payload = cfg.get('payload', ctx['last'])
            if parser:
                sap_cfg, payload = idoc_parser_input(activity.config, sap_cfg, payload, members, ctx.get('activities', {}))
            if operation in ('idoc_listener', 'rfc_bapi_listener'):
                source = str(sap_cfg.get('messagingSource') or 'NoMessaging').strip().lower().replace(' ', '')
                if operation == 'idoc_listener' and source not in ('', 'nomessaging', 'direct', 'sapjcorfc/idoc_inbound_asynchronous'):
                    technology = {'ems':'ems', 'jms':'jms', 'kafka':'kafka'}.get(source)
                    if not technology:
                        raise SapConfigurationError(f'Unsupported SAP IDoc messaging source {sap_cfg.get("messagingSource")!r}', code='MESSAGING_SOURCE', cause='RuntimeError')
                    broker_cfg = {
                        **sap_cfg,
                        'resourceId': sap_cfg.get('messagingResourceId'),
                        'operation': 'queue_receiver' if technology == 'ems' else 'receive_message' if technology == 'jms' else 'receive',
                        'destination': sap_cfg.get('messagingDestination') or sap_cfg.get('destination') or sap_cfg.get('topic'),
                        'topic': sap_cfg.get('messagingDestination') or sap_cfg.get('topic'),
                        'maxMessages': 1,
                    }
                    if technology != 'kafka' and not sap_cfg.get('acknowledgeMode'):
                        # Like a direct SAP delivery: a failed job must not lose the IDoc.
                        broker_cfg['acknowledgeMode'] = 'After job succeeds'
                    received = await self.messaging(technology, broker_cfg, ctx)
                    messages = received.get('messages') if isinstance(received, dict) else []
                    first = messages[0] if isinstance(messages, list) and messages else {}
                    broker_payload = received.get('body') if technology in ('ems', 'jms') else first.get('data')
                    properties = received.get('properties', {}) if isinstance(received, dict) else {}
                    if technology == 'kafka': properties = first.get('headers') or properties
                    sap_idoc = properties.get('SAPIDoc', {}) if isinstance(properties, dict) else {}
                    if isinstance(sap_idoc, str):  # message properties and headers carry JSON as text
                        try: sap_idoc = loads_exact(sap_idoc)
                        except ValueError: pass
                    return {**received, 'payload': broker_payload, 'SAPIDoc': sap_adapter._normalize_idoc_arrays(sap_idoc, sap_cfg), 'messagingSource': technology.upper()}
                if operation == 'idoc_listener' and ctx.get('captureSapIntakeTiming'):
                    sap_cfg['_captureReceiveTiming'] = True
                sap_cfg['_listenerOwner'] = sap_listener_owner(getattr(ctx.get('project'), 'id', ''), (ctx.get('context') or {}).get('taskId'), activity.id)
                return await sap_adapter.receive_idoc(sap_cfg)
            if operation == 'reply_rfc_bapi' and sap_adapter._mode(sap_cfg) != 'mock':
                delivery = ctx.get('transport') or {}
                # SAP_LISTENER/SAP_TIMEOUT faults for a missing, duplicate or late reply.
                response = sap_adapter.reply_rfc(delivery, payload)
                return {'replied': True, 'functionName': delivery.get('functionName'), 'response': response}
            warnings = []
            if operation in ('idoc_renderer', 'post_idoc', 'idoc_reader'):
                sap_cfg['_activityWarnings'] = warnings
            try:
                return await asyncio.to_thread(sap_adapter.execute, operation, sap_cfg, payload)
            finally:
                for message in warnings:
                    self.log(ctx.setdefault('logs', []), 'WARN', f'{activity.name}: {message}', activity.id, kind='dataLoss')
        if activity.type == 'http' or activity.type == 'rest' and cfg.get('operation') == 'invoke':
            if cfg.get('requireMappedBody') is True and cfg.get('body') in (None, ''):
                raise MinaFault(f'{activity.name}: required intermediate request body is missing',
                                fault_type='InvalidInputException')
            cfg['_httpScope'] = getattr(ctx.get('project'), 'id', None) or str(id(self))
            response = await asyncio.to_thread(http_request, cfg)
            if cfg.get('operation') in ('sse_read', 'websocket_exchange', 'write_precondition'):
                return response
            return response['body'] if activity.type == 'http' and cfg.get('responseMode', 'payload') == 'payload' and not (cfg.get('RestInputRequest') is not None or cfg.get('requestModel') == 'tree') else response
        if activity.type == 'soap' and cfg.get('operation') == 'request_reply':
            from .http_messages import soap_fault
            from .http_transport import HTTPFault, boolean, http_status_fault, success_status_ranges
            from .soap_contract import outbound
            request_cfg, service, _ = await asyncio.to_thread(outbound, cfg, cfg.get('envelope') or ctx['last'], self.render_xml)
            request_cfg['_httpScope'] = getattr(ctx.get('project'), 'id', None) or str(id(self))
            strict = boolean(cfg.get('raiseForStatus'), True)
            if strict: request_cfg['raiseForStatus'] = False  # Inspect the body for a SOAP Fault first.
            response = await asyncio.to_thread(http_request, request_cfg)
            if strict:
                fault = soap_fault(response.get('body'))
                if fault:
                    raise MinaFault(f"SOAP fault {fault['faultCode']}: {fault['faultString']}".strip(), fault_type='SOAP_FAULT',
                                    code=fault['faultCode'], details={'statusCode': response['statusCode'], **fault})
                if not any(start <= response['statusCode'] <= end for start, end in success_status_ranges(cfg.get('successStatusCodes'))):
                    raise http_status_fault(response['statusCode'], response.get('headers') or {})
            if service:
                problems = service.errors(response.get('body') or '', 'output', cfg.get('operationName') or None)
                if problems: raise HTTPFault('SOAP response validation failed: ' + '; '.join(problems[:5]), 'REST_VALIDATION', 502)
            return response
        if activity.type == 'file':
            from .file_operations import file_activity, run_io
            operation = cfg.get('operation', 'read')
            if operation.startswith('read_batch_'):
                from .file_batches import read_file_batch
                return await run_io(read_file_batch, operation, cfg, ctx.setdefault('_fileBatchCursors', {}), activity.id)
            return await run_io(file_activity, operation, cfg, ctx['last'])
        if activity.type == 'jdbc':
            resource = ctx['resources'].get(cfg.get('resourceId'))
            if not resource or resource.type != 'jdbc': raise MinaFault('JDBC activity requires a valid shared JDBC connection', fault_type='JDBCConnectionNotFoundException')
            transaction = ctx.get('jdbcTransactions', {}).get(cfg.get('resourceId'))
            worker = self._jdbc_transaction_workers.get(id(transaction)) if transaction is not None else None
            try:
                if worker is not None:
                    return await self._transaction_call(worker, jdbc_adapter.execute, self.resolve(resource.config, ctx), cfg, transaction, False)
                return await asyncio.to_thread(jdbc_adapter.execute, self.resolve(resource.config, ctx), cfg, transaction, transaction is None)
            except Exception as exc: raise MinaFault(str(exc), fault_type=getattr(exc, 'fault_type', 'JDBCSQLException')) from exc
        if activity.type == 'snowflake':
            resource = ctx['resources'].get(cfg.get('resourceId'))
            if not resource or resource.type != 'snowflake': raise MinaFault('Snowflake activity requires a valid Snowflake JDBC shared connection', fault_type='SNOWFLAKE_CONNECTION')
            try: return await asyncio.to_thread(snowflake_adapter.execute, self.resolve(resource.config, ctx), cfg, ctx.get('last'))
            except Exception as exc: raise MinaFault(str(exc), fault_type='SNOWFLAKE_DATABASE_JDBC', code=str(getattr(exc, 'code', '') or '500009')) from exc
        if activity.type == 'amqp':
            if self.as_bool(cfg.get('confirmOnSuccess')):
                cfg = {**cfg, 'acknowledgeMode': 'Client'}
            # As for EMS and JMS: only the message that starts a job can wait for that job.
            after_job = str(cfg.get('acknowledgeMode') or '').strip().lower() == 'after job succeeds'
            if after_job:
                after_job = self._settles_after_job(ctx)
                cfg = {**cfg, 'acknowledgeMode': 'Client' if after_job else 'Auto'}
            resource = ctx['resources'].get(cfg.get('resourceId'))
            if not resource or resource.type != 'amqp': raise MinaFault('AMQP activity requires a valid AMQP shared connection', fault_type='AMQPConnectionException')
            rcfg, operation = self.resolve(resource.config, ctx), str(cfg.get('operation') or 'get')
            owner = self._memory_owner(ctx, resource)
            if operation == 'dead_letter':
                token = str(cfg.get('settlementToken') or '')
                pending = self.acknowledgements.get(token)
                if (not pending or pending.get('technology') != 'amqp' or pending.get('amqpResource') != resource.id
                        or pending.get('memoryOwner', owner) != owner):
                    raise MinaFault('Settlement token was not found or expired for this AMQP connection', fault_type='AMQPPluginException')
                # Only consume the handle after checking its owner and settlement method.
                callback = pending.get('deadLetter')
                if rcfg.get('mode') == 'memory':
                    if not pending.get('destination'):
                        raise MinaFault('Settlement token is not a memory delivery', fault_type='AMQPPluginException')
                    self.take_acknowledgement(token)
                    dead_key = pending['destination'] + ':$deadletter'
                    self.messages.setdefault(dead_key, deque()).append({
                        **pending['message'], 'deadLetterReason': cfg.get('deadLetterReason'),
                        'deadLetterErrorDescription': cfg.get('deadLetterErrorDescription'),
                    })
                else:
                    if not callable(callback):
                        raise MinaFault('Delivery does not support AMQP rejection', fault_type='AMQPPluginException')
                    self.take_acknowledgement(token)
                    try:
                        details = {key: value for key, value in (('reason', cfg.get('deadLetterReason')), ('description', cfg.get('deadLetterErrorDescription'))) if value not in (None, '')}
                        if self.as_bool(cfg.get('useRetry')):
                            details['retry'] = {key: cfg.get(key) for key in ('maxAttempts', 'totalTimeoutSeconds', 'backoffTimeMsec')}
                        await asyncio.shield(asyncio.to_thread(callback, True, **details))
                    except Exception as exc:
                        raise MinaFault(str(exc), fault_type=getattr(exc, 'fault_type', 'AMQPPluginException')) from exc
                return {'status': 'Success', 'settlementToken': token, 'messageId': pending.get('messageId')}
            destination = str(cfg.get('queueName') or cfg.get('topicName') or cfg.get('entityName') or rcfg.get('entityName') or 'default')
            if rcfg.get('mode') == 'memory':
                key = f'amqp:{self._memory_connection(owner, resource.id)}:{destination}'
                if operation == 'send':
                    message_id = str(cfg.get('messageID') or uuid.uuid4()); body = cfg.get('body', cfg.get('message', ctx['last']))
                    self.messages.setdefault(key, deque()).append({'messageId': message_id, 'body': self._memory_payload(body), 'UserProperties': copy.deepcopy(cfg.get('userProperties') or {}), 'MessageProperties': {'deliveryMode': cfg.get('deliveryMode', 'Persistent') == 'Persistent', 'messageID': message_id, 'expiration': cfg.get('expiration', 0), 'priority': cfg.get('priority', 4), 'type': cfg.get('type'), 'contentType': cfg.get('contentType'), 'correlationID': cfg.get('correlationID')}})
                    return {'sendResult': True, 'MessageId': message_id}
                if operation in ('get', 'receive'):
                    items = self.messages.get(key); message = items.popleft() if items else None
                    if not message: return {'received': False, 'body': None, 'UserProperties': {}, 'MessageProperties': {}}
                    if str(cfg.get('acknowledgeMode') or 'Auto').strip().lower() not in ('auto', 'automatic'):
                        def release():
                            items.appendleft(message)
                        token = self.register_acknowledgement('amqp', message['messageId'], release=release)
                        self.acknowledgements[token].update(message=message, destination=key, amqpResource=resource.id, memoryOwner=owner,
                                                            workflowManaged=True, memoryOrder=next(self._memory_delivery_order), autoConfirm=after_job)
                        delivered = dict(copy.deepcopy(message), settlementToken=token, ackId=token)
                        if (scope := ctx.get('_deliveryScope')) is not None:
                            self.track_delivery(scope, delivered)
                        return {'received': True, **delivered}
                    return {'received': True, **message}
            try:
                if operation == 'send': return await asyncio.to_thread(amqp_adapter.send, rcfg, cfg)
                if operation in ('get', 'receive'):
                    message, callback = await receive_amqp_message(rcfg, cfg)
                    if not message: return {'received': False, 'body': None, 'UserProperties': {}, 'MessageProperties': {}}
                    if callback:
                        release = getattr(callback, 'release', None)
                        async def settle(action):
                            await asyncio.shield(asyncio.to_thread(action))
                        token = self.register_acknowledgement('amqp', message.get('messageId', ''),
                            lambda: settle(callback), (lambda: settle(release)) if release else None)
                        # Dead Letter uses the provider's separate reject operation.
                        # A delivery that the job does not confirm goes back to its queue, and its connection closes, for every broker.
                        self.acknowledgements[token].update(deadLetter=callback, amqpResource=resource.id,
                                                            workflowManaged=release is not None or getattr(callback, 'workflow_managed', False), autoConfirm=after_job)
                        message['settlementToken'] = token; message['ackId'] = token
                        if (scope := ctx.get('_deliveryScope')) is not None:
                            self.track_delivery(scope, message, managed=self.as_bool(cfg.get('confirmOnSuccess')))
                    return {'received': True, **message}
            except MinaFault: raise
            except Exception as exc: raise MinaFault(str(exc), fault_type=getattr(exc, 'fault_type', 'AMQPPluginException')) from exc
        if activity.type == 'excel' and cfg.get('operation') == 'write':
            from .excel_activity import write_excel
            records = cfg.get('records', ctx['last'] if isinstance(ctx['last'], list) else None)
            try: return await asyncio.to_thread(write_excel, cfg, records)
            except Exception as exc: raise MinaFault(str(exc), fault_type='EXCEL_WRITE') from exc
        if activity.type == 'excel':
            try: return await asyncio.to_thread(self.read_excel, cfg)
            except Exception as exc: raise MinaFault(str(exc), fault_type='EXCEL_READ') from exc
        if activity.type in ('ftp','sftp'):
            from .file_operations import run_io
            return await run_io(self.ftp if activity.type=='ftp' else self.sftp, cfg, ctx)
        if activity.type in ('xml','json','flat','avro'):
            ctx.setdefault('formatCursors', {})
            from .data_formats import run_format_async
            return await run_format_async(activity.type,cfg.get('operation','parse'),cfg,ctx)
        if activity.type == 'call_task':
            project = ctx.get('project')
            if not project: raise RuntimeError('Call Sub Task requires project execution context')
            dynamic_value = cfg.get('dynamicTaskId')
            task_id = str(dynamic_value).strip() if dynamic_value not in (None, '') else str(cfg.get('taskId') or '').strip()
            task = find_subtask(project.tasks, task_id, caller_id=str(ctx.get('context', {}).get('taskId') or ''))
            if not task or task.kind != 'subtask': raise MinaFault(missing_subtask(project.tasks, task_id), fault_type='TASK_NOT_FOUND')
            mapped_values = ctx.get('_resolvedActivityInputs', {}).get(activity.id, {})
            fallback = ctx['last'] if isinstance(ctx['last'], dict) else {'value': ctx['last']}
            task_properties, mapped_values, call_mappings, problems = call_properties(mapped_values, cfg.get('inputMappings'))
            for problem in problems:
                self.log(ctx.setdefault('logs', []), 'WARN', f'{activity.name}: {problem}', kind='call', activityId=activity.id)
            mapped = mapped_boundary(mapped_values, 'payload', fallback, call_mappings)
            caller_origin = getattr(ctx.get('_process'), 'library_origin', None) or {}
            protected_call = bool(task.library_origin and caller_origin.get('alias') != task.library_origin.get('alias'))
            if protected_call and not self.as_bool(cfg.get('spawn')):
                # A failed repeat must not expose a previous successful return.
                ctx.setdefault('tasks', {}).pop(task.id, None)
            execution_state, baseline = (None, None) if protected_call or self.as_bool(cfg.get('spawn')) else self.fork_call_outputs(ctx)
            metadata = ctx.get('context', {})
            from functools import partial
            child_outcome = {}  # receives the escaping Sub Task fault (not for protected library tasks)
            invocation = partial(self.run, task, mapped, ctx['resources'], ctx['properties'], project=project, execution_state=execution_state,
                                  task_properties=task_properties,
                                  branch_output=None if protected_call or self.as_bool(cfg.get('spawn')) else child_outcome,
                                  jms_sender_scope=metadata.get('debugSessionId') or metadata.get('jmsSenderScope'),
                                  environment=metadata.get('environment'), debug_session_id=metadata.get('debugSessionId'),
                                  parent_correlation_id=metadata.get('correlationId'),
                                  delivery_scope=None if self.as_bool(cfg.get('spawn')) else ctx.get('_deliveryScope'),
                                  lookup_overrides=ctx.get('_lookupOverrides'),
                                  job_variables=None if self.as_bool(cfg.get('spawn')) else ctx.setdefault('_jobVariables', {}),
                                  application_variables=ctx.get('_applicationVariables'), variable_environment=ctx.get('_variableEnvironment'),
                                  jdbc_transactions=None if self.as_bool(cfg.get('spawn')) else ctx.setdefault('jdbcTransactions', {}),
                                  held_locks=None if self.as_bool(cfg.get('spawn')) else ctx.get('_heldLocks'))
            if self.as_bool(cfg.get('spawn')):
                async def run_detached():
                    _nested_calls.set(0)  # nothing waits for a spawned task
                    result = await invocation()
                    if self.on_detached_result is not None and not task.library_origin:
                        await self.on_detached_result(project, task, metadata.get('environment'), result)
                    elif result.status != 'completed':
                        # Nobody waits for this Task. The steps of a library Task stay private.
                        logging.getLogger(__name__).warning('Background Sub Task %s failed', task.name)
                detached = asyncio.create_task(run_detached())
                self._detached_runs.add(detached)
                detached.add_done_callback(self._detached_runs.discard)
                return {'spawned': True, 'taskId': task.id}
            depth = _nested_calls.get() + 1
            check_nested_calls(depth, task)
            nested = _nested_calls.set(depth)
            try:
                result = await invocation()
            finally:
                _nested_calls.reset(nested)
            if protected_call:
                for entry in result.logs:
                    if entry.get('kind') == 'library_log':
                        # '_streamed': the exported engine already wrote this entry; the copy must not be written again.
                        public_entry = {key: entry[key] for key in ('time', 'level', 'message', 'kind', 'payload', 'payloadFormat',
                                                                    'payloadTruncated', 'fields', '_streamed') if key in entry}
                        ctx.setdefault('logs', []).append({**public_entry, 'libraryTask': task.name})
                if result.status == 'failed':
                    reason = result.task_outputs.get(task.id, {}).get('error', {}).get('message', '')
                    # Do not forward protected task internals or dynamic key values.
                    hint = (' Check Resources → Lookup Tables in the consuming project.'
                            if ('Lookup table ' in reason and 'was not found' in reason)
                            or 'Value is missing from the required lookup table' in reason else '')
                    raise MinaFault(f'Library subtask {task.name} failed.{hint}', fault_type='LibraryTaskException')
                ctx.setdefault('tasks', {})[task.id] = {'name': task.name, 'output': result.output}
                ctx['_activityMetadata'] = {'calledTaskId': task.id}
            else:
                self.add_logs(ctx.setdefault('logs', []), result.logs)
                self.publish_call_outputs(ctx, execution_state, baseline)
                ctx['_activityMetadata'] = {'calledTaskId': task.id}
            if result.status == 'failed':
                # Propagate the Sub Task's own fault, as Debug step-into does, rather than
                # its job summary log line, so parent Catch filters and error data still apply.
                fault = child_outcome.get('fault') or {}
                if not isinstance(fault, dict) or not fault.get('message'):
                    raise MinaFault(f'Sub Task {task.name} failed', fault_type='SUBTASK_ERROR')
                details = fault.get('details')
                raise MinaFault(str(fault['message']), fault_type=str(fault.get('type') or 'SUBTASK_ERROR'),
                                code=str(fault.get('code') or ''), details=details if isinstance(details, dict) else {},
                                cause=fault.get('cause'))
            return result.output
        if activity.type in ('ems', 'jms', 'kafka', 'pubsub'):
            try:
                return await self.messaging(activity.type, cfg, ctx)
            except MinaFault: raise
            except Exception as exc:
                # Error handlers catch the activity's documented fault types.
                receiving = str(cfg.get('operation') or '') in ('receive', 'subscribe', 'pull', 'get', 'queue_receiver', 'topic_subscriber', 'get_queue_message', 'receive_message', 'wait_request')
                fault_type = {'kafka': ('KafkaProducerException', 'KafkaConsumerException'),
                              'pubsub': ('GooglePublisherException', 'GooglePubSubPluginException')}.get(activity.type, ('JMSSendException', 'JMSReceiveException'))[receiving]
                raise MinaFault(str(exc) or exc.__class__.__name__, fault_type=getattr(exc, 'fault_type', fault_type), cause=exc.__class__.__name__) from exc
        if activity.type == 'java': return await self.java_worker(cfg, ctx['last'])
        if activity.type == 'python': return await self.python_worker(cfg, ctx['last'])
        raise RuntimeError(f'Unsupported activity type {activity.type}')

    @staticmethod
    async def _kill_process_tree(process):
        """Stop an External Command and every process it started.

        Killing only the direct child leaves grandchildren (for example the
        program a cmd.exe or shell wrapper started) running after a timeout or
        Stop, holding the output pipes open."""
        if os.name == 'nt':
            taskkill = os.path.join(os.environ.get('SystemRoot') or r'C:\Windows', 'System32', 'taskkill.exe')
            try:
                killer = await asyncio.create_subprocess_exec(taskkill, '/F', '/T', '/PID', str(process.pid),
                                                              stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                                                              stderr=asyncio.subprocess.DEVNULL)
                await asyncio.wait_for(asyncio.shield(killer.wait()), timeout=10)
            except (OSError, ValueError, asyncio.TimeoutError):
                logging.getLogger(__name__).warning('Could not stop the process tree of External Command %s', process.pid)
        else:
            import signal
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass

    def _jms_reply_handle(self, technology, resource, cfg, ctx):
        # Only a delivery owned by this job (including synchronous child tasks)
        # can be replied to. Never select another job's outstanding request.
        token = cfg.get('ackId') or cfg.get('requestAckId')
        candidates = []
        for handle in ctx.get('_deliveryScope') or ():
            pending = self.acknowledgements.get(handle)
            if not pending or pending.get('replyResource') != (technology, resource):
                continue
            if token and handle != token:
                continue
            if cfg.get('correlationId') and pending['correlationId'] != cfg['correlationId']:
                continue
            candidates.append(handle)
        if len(candidates) > 1:
            raise RuntimeError('Multiple JMS requests are pending. Map the request ackId or correlationId.')
        if not candidates:
            if token:
                raise RuntimeError('JMS request is no longer pending in this job')
            return None
        return self.take_acknowledgement(candidates[0])

    async def _receive_jms(self, technology, resource_id, rcfg, destination, options, ctx, client_ack, after_job=False):
        # The bridge session is single-flight. A second worker must not consume
        # the first worker's settlement event.
        self._jms_receivers_used = True
        metadata = ctx.get('context', {})
        listening = bool(ctx.get('_listenerLoop'))
        single = options.get('operation') in ('get_queue_message', 'get', 'receive') and not listening
        # A receive inside a job has a consumer only while it waits: an idle one would keep the
        # next message from other receivers. A topic subscriber stays, or it would miss messages.
        on_demand = not listening and not options.get('topic')
        one_shot = single and not on_demand
        # An Auto batch of a starter is acknowledged when it is complete, so that Stop loses nothing.
        auto_batch = not client_ack and (listening or bool(options.get('topic')))
        batch_size = max(1, min(10000, int(options.get('maxMessages') or 1))) if (client_ack and (single or listening or options.get('topic'))) or auto_batch else 1
        project_key = (getattr(ctx.get('project'), 'id', '') or 'standalone', metadata.get('debugSessionId'))
        timeout = max(.001, float(options.get('receiveTimeout') or options.get('timeoutMs') or 30000) / 1000)
        if auto_batch and batch_size > 1:
            # A subscriber inside a job takes what has arrived; only a starter waits for a full batch.
            options = {**options, 'batchRequests': True, 'batchWaitMs': int(timeout * 1000) if listening else 0}
        if on_demand:
            # Parallel jobs use up to four warm connections; further ones connect for one receive.
            connection_key = self._publisher_key('jms-receiver', [rcfg])
            for slot in range(4):
                key = (*project_key, connection_key, slot)
                gate = self._jms_receive_locks.setdefault(key, asyncio.Lock())
                if not gate.locked():
                    break
            else:
                key, one_shot = (*project_key, connection_key, str(uuid.uuid4())), True
                gate = self._jms_receive_locks.setdefault(key, asyncio.Lock())
        else:
            key = (*project_key, metadata.get('taskId'), metadata.get('activityId'),
                   self._publisher_key('jms-listener', [rcfg, destination, options.get('topic'),
                       options.get('messageSelector'), options.get('jndiDestination'), batch_size, one_shot]), ctx.get('_listenerLoop'))
            gate = self._jms_receive_locks.setdefault(key, asyncio.Lock())
        empty = {'received': False, 'body': None, 'count': 0, 'messages': [], 'ackId': None}
        if gate.locked():
            try:
                await asyncio.wait_for(gate.acquire(), timeout)
            except asyncio.TimeoutError:
                return empty
        else:
            await gate.acquire()  # free: taken at once
        transferred = False
        listener = None
        try:
            connecting = max(60, 2 * float(rcfg.get('connectionTimeoutSeconds') or 30))
            listener = self._jms_delivery_listeners.get(key)
            if on_demand:
                for attempt in range(2):
                    reused = listener is not None and listener.process.poll() is None
                    if not reused:
                        if listener is not None:
                            await asyncio.to_thread(listener.close)
                        listener = start_jms_listener(rcfg, '', {'jndiDestination': options.get('jndiDestination', rcfg.get('jndiDestination')),
                                                                 'parallelSessions': options.get('parallelSessions'),
                                                                 'reportSettlement': True, 'onDemand': True})
                        self._jms_delivery_listeners[key] = listener
                    try:
                        if not reused:  # connecting is not part of the receive timeout
                            await asyncio.wait_for(listener.next_event(), connecting)
                        listener.receive_next(str(destination), {'jndiDestination': rcfg.get('jndiDestination'), **options, 'clientBatchSize': batch_size}, timeout)
                        output = await asyncio.wait_for(listener.next_event(), timeout + 30)
                        break
                    except asyncio.TimeoutError:
                        raise JavaBridgeError('The JMS broker did not answer in time') from None
                    except JavaBridgeError:
                        # A warm connection can be lost while it was idle; nothing was received yet.
                        if attempt or not reused:
                            raise
                        self._jms_delivery_listeners.pop(key, None)
                        await asyncio.to_thread(listener.close)
                        listener = None
                if output.get('event') == 'empty':
                    if one_shot:
                        self._jms_delivery_listeners.pop(key, None)
                        await asyncio.to_thread(listener.close)
                    return empty
            elif listener is None or listener.process.poll() is not None:
                if listener is not None:
                    listener.close()
                listener = start_jms_listener(rcfg, str(destination), {**options, 'reportSettlement': True,
                                                                      'clientBatchSize': batch_size})
                listener.connect_deadline = perf_counter() + connecting
                self._jms_delivery_listeners[key] = listener
            try:
                if not on_demand:
                    output = await asyncio.wait_for(listener.next_event(), connecting if one_shot else timeout)
                listener.connect_deadline = None
                if output.get('event') == 'listening':
                    if not one_shot and self.as_bool(options.get('confirmOnSuccess')):
                        return empty
                    output = await asyncio.wait_for(listener.next_event(), timeout)
            except asyncio.TimeoutError:
                if one_shot:
                    self._jms_delivery_listeners.pop(key, None)
                    await asyncio.to_thread(listener.close)
                elif isinstance(waiting := getattr(listener, 'connect_deadline', None), float) and perf_counter() > waiting:
                    # Some providers wait for ever for a broker that accepts the connection and stays silent.
                    raise JavaBridgeError('The JMS broker did not complete the connection in time') from None
                return empty
            except JavaBridgeError:
                # The provider dropped the session. Its Java process can stay alive, and
                # waiting on it again would never receive another message.
                self._jms_delivery_listeners.pop(key, None)
                await asyncio.to_thread(listener.close)
                raise
            delivery_id = output.pop('deliveryId', None)
            if not delivery_id:
                raise JavaBridgeError('JMS bridge did not return a delivery identifier')
            body = jms_message_body(output)
            headers = output.get('headers') or {}
            reply_to = headers.get('JMSReplyTo')
            correlation = headers.get('JMSCorrelationID') or headers.get('JMSMessageID')

            async def settle(success, reply=None, *, replying=False, properties=None, message=None):
                settled = False
                try:
                    if replying:
                        answer = await settle_jms_delivery(listener, delivery_id, True, reply=reply, properties=properties,
                                                           **({'message': message} if message else {}))
                    else:
                        answer = await settle_jms_delivery(listener, delivery_id, success)
                    settled = True
                    return answer
                finally:
                    try:
                        # Recovery can immediately prefetch the same message on
                        # an idle consumer. Release it to the other workers.
                        if one_shot or (on_demand and not settled) or (not success and not options.get('topic')):
                            if self._jms_delivery_listeners.get(key) is listener:
                                self._jms_delivery_listeners.pop(key)
                            await asyncio.to_thread(listener.close)
                    finally:
                        gate.release()

            if not client_ack and len(output.get('messages') or []) > 1:
                records = [{'id': item.get('headers', {}).get('JMSMessageID') or delivery_id, 'data': jms_message_body(item),
                            'attributes': item.get('properties', {}), 'ackId': None} for item in output['messages']]
                transferred = True
                await settle(True)
                return {**output, 'body': records[0]['data'], 'replyTo': reply_to, 'correlationId': headers.get('JMSCorrelationID'),
                        'ackId': None, 'ackIds': [], 'messages': records, 'count': len(records)}
            if len(output.get('messages') or []) > 1:
                # JMS CLIENT_ACKNOWLEDGE settles every consumed message on the session.
                # Delay that single decision until every individual handle is confirmed.
                handles, records = [], []
                remaining = len(output['messages'])

                async def confirm_one():
                    nonlocal remaining
                    remaining -= 1
                    if not remaining:
                        await settle(True)

                async def release_batch():
                    for handle in handles:
                        self.take_acknowledgement(handle)
                    await settle(False)

                for item in output['messages']:
                    data = jms_message_body(item)
                    message_id = item.get('headers', {}).get('JMSMessageID') or delivery_id
                    handle = self.register_acknowledgement(technology, message_id, confirm_one, release_batch)
                    self.acknowledgements[handle].update(workflowManaged=True, autoConfirm=after_job)
                    handles.append(handle)
                    records.append({'id': message_id, 'data': data, 'attributes': item.get('properties', {}), 'ackId': handle})
                transferred = True
                return {**output, 'body': records[0]['data'], 'ackId': handles[0], 'ackIds': handles,
                        'messages': records, 'count': len(records)}
            token = None
            if client_ack or reply_to:
                token = self.register_acknowledgement(technology, delivery_id,
                    lambda: settle(True), lambda: settle(False))
                pending = self.acknowledgements[token]
                # A request in Auto mode is held only for its reply. Without a Reply activity the
                # end of the job acknowledges it; else the broker would send it again for ever.
                pending.update(workflowManaged=True, autoConfirm=after_job or not client_ack)
                if reply_to:
                    pending.update(replyResource=(technology, resource_id), replyTo=reply_to,
                                   correlationId=correlation, reply=lambda value, props, message=None: settle(True, value, replying=True, properties=props, message=message))
                transferred = True
            else:
                transferred = True  # settle owns the gate, including error paths
                await settle(True)
            return {**output, 'received': True, 'body': body, 'replyTo': reply_to,
                    'correlationId': correlation, 'ackId': token, 'ackIds': [token] if token else [],
                    'messages': [{'id': headers.get('JMSMessageID'), 'data': body,
                                  'attributes': output.get('properties', {}), 'ackId': token}], 'count': 1}
        except BaseException:
            if listener is not None and self._jms_delivery_listeners.get(key) is listener:
                self._jms_delivery_listeners.pop(key)
                await asyncio.to_thread(listener.close)
            raise
        finally:
            if not transferred:
                gate.release()

    @staticmethod
    def _memory_owner(ctx, resource=None):
        project = ctx.get('project')
        environment = ctx.get('context', {}).get('environment')
        bound = getattr(resource, '_memory_owner', None)
        if project is None and bound:
            return (bound[0], environment or bound[1])
        return (getattr(project, 'id', ''), environment or getattr(project, 'active_environment', None) or 'local')

    @staticmethod
    def _memory_connection(owner, resource_id):
        # Library resource IDs are stable across consumers. Encode components
        # separately so delimiters in a project or profile cannot collide.
        project_id, environment = owner
        if not project_id:
            return resource_id
        return f'@{project_id.encode().hex()}/{environment.encode().hex()}/{resource_id.encode().hex()}'

    def discard_memory_broker(self, project_id):
        prefix = f'@{project_id.encode().hex()}/'
        for key in tuple(self.messages):
            if key.partition(':')[2].startswith(prefix):
                self.messages.pop(key, None)
        for key in tuple(self._kafka_offsets):
            if key[0].partition(':')[2].startswith(prefix):
                self._kafka_offsets.pop(key, None)
        for handle, pending in tuple(self.acknowledgements.items()):
            if pending.get('memoryOwner', (None,))[0] == project_id:
                self.take_acknowledgement(handle)
        for identity, future in tuple(self._jms_requests.items()):
            if identity[1].startswith(prefix) and not future.done():
                future.cancel()

    @staticmethod
    def _memory_payload(value):
        if isinstance(value, memoryview):
            return value.tobytes()
        if isinstance(value, (dict, list, tuple, bytearray)):
            return copy.deepcopy(value)
        return value

    def _enqueue_message(self, key, message, *, redelivery=False):
        queue = self.messages.setdefault(key, deque())
        if redelivery:
            queue.appendleft(message)
        else:
            queue.append(message)
        for waiter in self._jms_waiters.get(key, ()):
            waiter.set()

    async def _wait_for_request(self, key, timeout):
        waiter = asyncio.Event()
        waiters = self._jms_waiters.setdefault(key, set())
        waiters.add(waiter)
        deadline = asyncio.get_running_loop().time() + timeout
        try:
            while not self.messages.get(key):
                waiter.clear()
                try:
                    await asyncio.wait_for(waiter.wait(), deadline - asyncio.get_running_loop().time())
                except asyncio.TimeoutError:
                    return
        finally:
            waiters.discard(waiter)
            if not waiters:
                self._jms_waiters.pop(key, None)

    async def _receive_batch(self, receive, ctx, manual, abandoned=None):
        if not manual:
            # The thread of a cancelled receive goes on until its poll returns. It
            # must not acknowledge messages that nobody gets any more.
            poll = asyncio.create_task(asyncio.to_thread(receive))
            try:
                await asyncio.wait({poll})
                return poll.result()
            except asyncio.CancelledError:
                if abandoned is not None: abandoned.set()
                self._pending_receives.add(poll)
                def finished(done):
                    self._pending_receives.discard(done)
                    if not done.cancelled(): done.exception()
                poll.add_done_callback(finished)
                raise
        # Cancelling an await cannot interrupt a blocking SDK poll. Keep the
        # result alive until we can release any late manual deliveries.
        poll = asyncio.create_task(asyncio.to_thread(receive))
        try:
            await asyncio.wait({poll})
            result = poll.result()
        except asyncio.CancelledError:
            async def discard():
                try:
                    late = await poll
                except Exception:
                    return  # the client was closed under the poll: nothing was received
                try:
                    await self.release_unconfirmed(late)
                except Exception:
                    logging.getLogger(__name__).exception('Cancelled receive failed during cleanup')
            cleanup = asyncio.create_task(discard())
            self._pending_receives.add(cleanup)
            cleanup.add_done_callback(self._pending_receives.discard)
            raise
        if (scope := ctx.get('_deliveryScope')) is not None:
            self.track_delivery(scope, result, managed=True)
        return result

    async def messaging(self, technology: str, cfg: dict, ctx: dict):
        if self.as_bool(cfg.get('confirmOnSuccess')):
            # Generated mappings consume only one record per workflow job.
            cfg = {**cfg, 'acknowledgeMode': 'Client', 'maxMessages': 1}
        resource = ctx['resources'].get(cfg.get('resourceId'))
        if not resource or resource.type != technology:
            raise MinaFault(f'{technology.upper()} activity requires a shared {technology.upper()} connection',
                            fault_type={'kafka': 'KafkaConnectionException', 'pubsub': 'GooglePubSubConnectionException'}.get(technology, 'JMSConnectionException'))
        rcfg = self.resolve(resource.config, ctx)
        if technology == 'jms' and rcfg.get('mode') != 'memory':
            from .java_bridge import jboss_config
            rcfg = jboss_config(rcfg)  # JBoss providers: JNDI defaults for blank settings
        execution_scope = str(ctx.get('context', {}).get('executionId') or ctx.get('context', {}).get('debugSessionId') or '')
        if technology in ('ems', 'jms'):
            execution_scope = str(ctx.get('context', {}).get('debugSessionId') or ctx.get('context', {}).get('jmsSenderScope') or execution_scope)
        if execution_scope: rcfg['_executionScope'] = execution_scope
        operation = cfg.get('operation', 'publish')
        if technology in ('jms', 'ems') and operation == 'request_reply':
            timeout_ms = cfg.get('requestTimeout') or cfg.get('receiveTimeout') or cfg.get('timeoutMs') or 30000
            cfg = {**cfg, 'receiveTimeout': max(1, int(timeout_ms))}
            if self.as_bool(cfg.get('temporaryReplyDestination')):
                cfg['replyTo'] = ''
        destination = cfg.get('destination') or cfg.get('queue') or cfg.get('topic') or cfg.get('subscription') or 'default'
        owner = self._memory_owner(ctx, resource)
        connection = self._memory_connection(owner, resource.id) if rcfg.get('mode') == 'memory' else resource.id
        broker_key = f'{technology}:{connection}:{destination}'
        # Resolved message bodies are data, even when they contain expressions.
        payload = cfg.get('data', cfg.get('message', ctx.get('last')))
        if technology == 'kafka':
            from .kafka_payload import kafka_assignment, kafka_batch_output, kafka_number
            custom_partition = self.as_bool(cfg.get('assignCustomPartition', False))
        receive_ops = {'receive', 'subscribe', 'pull', 'get', 'queue_receiver', 'topic_subscriber', 'get_queue_message', 'receive_message', 'wait_request'}
        def mapping(value, name=None):
            if isinstance(value, str) and value.strip():
                try: value = json.loads(value)
                except ValueError: pass
                if not isinstance(value, dict) and value is not None and operation not in receive_ops:
                    # Going on without them would lose the names that receivers filter on, without a word.
                    name, fault = {'kafka': ('Kafka headers', 'KafkaProducerException'), 'pubsub': ('Pub/Sub attributes', 'PublisherInvalidInputException')}.get(
                        technology, ('JMS properties', 'JMSInvalidInputException'))
                    raise MinaFault(f'{name} must be a JSON object of names and values', fault_type=fault)
            return value if isinstance(value, dict) else {}
        def client_settings(value, name):
            from .kafka_client import client_properties
            try: return client_properties(value)
            except ValueError as exc:
                raise MinaFault(f'{name} must be a JSON object: {exc}', fault_type='ValidationException') from exc
        attributes = {**mapping(cfg.get('dynamicProperties')), **mapping(cfg.get('attributes')), **mapping(cfg.get('headers'))}
        if technology in ('jms', 'ems'):
            # JMSCorrelationID and the other standard headers are message fields; a
            # provider rejects them as properties. JMSX... and JMS_... are properties.
            standard = {str(key): value for key, value in attributes.items() if re.match(r'JMS(?![X_])', str(key))}
            attributes = {str(key): value for key, value in attributes.items() if str(key) not in standard and value is not None}
            if rcfg.get('mode') != 'memory' and operation not in ('reply', 'reply_message') and not any(
                    str(cfg.get(name) or '').strip() for name in ('destination', 'queue', 'topic', 'subscription')):
                raise MinaFault('The queue or topic name is missing. Enter the destination of this activity', fault_type='JMSInvalidInputException')
            for header, field in (('JMSCorrelationID', 'correlationId'), ('JMSType', 'type')):
                if standard.get(header) not in (None, '') and cfg.get(field) in (None, ''):
                    cfg = {**cfg, field: standard[header]}
        else:
            attributes = {str(key): dumps_exact(value, default=str) if isinstance(value, (bool, dict, list)) else str(value)
                          for key, value in attributes.items() if value is not None}
        if operation in ('publish', 'send', 'send_message', 'queue_sender', 'topic_publisher', 'request_reply', 'reply'):
            inject_messaging(attributes)
        timestamp = log_timestamp()
        envelope = {'id': str(uuid.uuid4()), 'data': payload, 'attributes': attributes, 'destination': destination, 'technology': technology, 'timestamp': timestamp, 'key': cfg.get('key'), 'correlationId': cfg.get('correlationId'), 'replyTo': cfg.get('replyTo'), 'type': cfg.get('type'), 'priority': int(cfg['priority']) if cfg.get('priority') not in (None, '') else 4, 'deliveryMode': cfg.get('deliveryMode', 'Persistent'), 'expiration': int(cfg.get('expiration', 0) or 0)}
        client_ack = str(cfg.get('acknowledgeMode', '')).strip().lower() in ('client', 'manual', 'explicit client', 'explicit client dups ok') or str(cfg.get('acknowledge')).strip().lower() in ('false', '0', 'no', 'off')
        jms = technology in ('jms', 'ems')
        # The message that starts a job can wait for the job: it is acknowledged
        # when the job succeeds and redelivered when the job fails.
        after_job = (jms and str(cfg.get('acknowledgeMode', '')).strip().lower() in ('after job succeeds', 'transactional')
                     and self._settles_after_job(ctx))
        client_ack = client_ack or after_job
        is_reply = jms and operation in ('reply', 'reply_message')
        if is_reply:
            pending = self._jms_reply_handle(technology, connection, cfg, ctx)
            if pending:
                destination = pending['replyTo']
                envelope['correlationId'] = pending['correlationId']
                if pending.get('reply'):
                    special = {name: cfg[name] for name in ('messageType', 'type', 'deliveryMode', 'priority', 'expiration', 'disableMessageId', 'disableTimestamp')
                               if cfg.get(name) not in (None, '')}
                    if (str(special.get('messageType', 'Text')).lower() in ('text', 'xml text', 'object', 'object ref') and special.get('deliveryMode', 'Persistent') == 'Persistent' and 'type' not in special
                            and int(float(special.get('priority', 4))) == 4 and not int(float(special.get('expiration', 0)))
                            and not self.as_bool(special.get('disableMessageId')) and not self.as_bool(special.get('disableTimestamp'))):
                        sent = await pending['reply'](payload, attributes)
                    else:
                        sent = await pending['reply'](payload, attributes, special)
                    return {'destination': destination, 'correlationId': envelope['correlationId'], 'timestamp': timestamp,
                            'messageId': sent.get('messageId') if isinstance(sent, dict) else None, 'replied': True, 'published': True}
            elif not (cfg.get('destination') or cfg.get('queue') or cfg.get('topic')):
                raise RuntimeError('JMS Reply needs a pending request with JMSReplyTo or an explicit destination')
            broker_key = f'{technology}:{connection}:{destination}'
        if rcfg.get('mode') == 'memory' and operation not in receive_ops:
            envelope['data'] = self._memory_payload(payload)
            envelope['key'] = self._memory_payload(envelope['key'])
        if jms and rcfg.get('mode') == 'memory':
            timeout = max(.001, float((operation == 'request_reply' and cfg.get('requestTimeout')) or cfg.get('receiveTimeout') or cfg.get('timeoutMs') or 30000) / 1000)
            if operation == 'request_reply':
                correlation = str(cfg.get('correlationId') or uuid.uuid4())
                reply_to = str(cfg.get('replyTo') or f'_mina.reply.{uuid.uuid4()}')
                identity = (technology, connection, reply_to, correlation)
                if identity in self._jms_requests:
                    raise RuntimeError('A request with this reply destination and correlation ID is already pending')
                future = asyncio.get_running_loop().create_future()
                self._jms_requests[identity] = future
                envelope.update(replyTo=reply_to, correlationId=correlation)
                self._enqueue_message(broker_key, envelope)
                try:
                    reply = await asyncio.wait_for(future, timeout)
                    return {'received': True, 'count': 1, 'destination': destination, 'body': reply['data'],
                            'requestMessageId': envelope['id'], 'headers': {'JMSCorrelationID': correlation,
                            'JMSMessageID': reply['id']}, 'properties': reply['attributes']}
                except asyncio.TimeoutError:
                    return {'received': False, 'count': 0, 'body': None, 'destination': destination,
                            'requestMessageId': envelope['id']}
                finally:
                    self._jms_requests.pop(identity, None)
                    queue = self.messages.get(broker_key, [])
                    for index, queued in enumerate(queue):
                        if queued['id'] == envelope['id']:
                            del queue[index]
                            break
            if is_reply or operation in ('send', 'send_message', 'publish'):
                identity = (technology, connection, str(destination), str(envelope['correlationId'] or ''))
                future = self._jms_requests.get(identity)
                if future is not None and not future.done():
                    future.set_result(envelope)
                    return {'destination': destination, 'published': True, 'replied': True,
                            'correlationId': envelope['correlationId'], 'messageId': envelope['id']}
                if is_reply and str(destination).startswith('_mina.reply.'):
                    raise RuntimeError('The temporary JMS reply destination has expired')
            if operation == 'wait_request' or (operation in receive_ops and cfg.get('receiveTimeout')):
                await self._wait_for_request(broker_key, timeout)
        # Existing projects that explicitly selected the local broker retain
        # that behavior. New shared connections omit mode and use the real
        # configured provider.
        if rcfg.get('mode') == 'memory':
            queue = self.messages.get(broker_key)
            if operation in receive_ops:
                maximum = max(1, min(10000, int(cfg.get('maxMessages') or 1)))
                assignment = kafka_assignment(cfg, custom_partition) if technology == 'kafka' else None
                received = []
                if assignment and queue:
                    partitions, offset = assignment
                    skipped = []
                    try:
                        while offset != -1 and queue and len(received) < maximum:
                            record = queue[0]
                            if record['partition'] in partitions and record['offset'] >= offset:
                                received.append(queue.popleft())
                            else:
                                skipped.append(queue.popleft())
                    finally:
                        queue.extendleft(reversed(skipped))
                elif queue:
                    received = [queue.popleft() for _ in range(min(maximum, len(queue)))]
                # Match the external Kafka / Pub/Sub receivers: an "Auto" receipt
                # that triggers a job is settled only when the job succeeds, so a
                # failed job leaves the record for redelivery instead of losing it.
                deferred_ack = (technology in ('kafka', 'pubsub') and not client_ack and self._settles_after_job(ctx)
                                and not self.as_bool(cfg.get('enableAutoCommit' if technology == 'kafka' else 'ackOnReceive', False)))
                for index, item in enumerate(received):
                    if client_ack or deferred_ack or (jms and item.get('replyTo')):
                        def release(message=item):
                            retry = {key: value for key, value in message.items() if key != 'ackId'}
                            if jms:
                                identity = (technology, connection, message.get('replyTo'), message.get('correlationId'))
                                if str(message.get('replyTo')).startswith('_mina.reply.') and identity not in self._jms_requests:
                                    return
                                retry['redelivered'] = True
                            self._enqueue_message(broker_key, retry, redelivery=True)
                        item = received[index] = copy.deepcopy(item)
                        item['ackId'] = self.register_acknowledgement(technology, item['id'], release=release)
                        pending = self.acknowledgements[item['ackId']]
                        pending['memoryOwner'] = owner
                        pending['memoryOrder'] = next(self._memory_delivery_order)
                        if deferred_ack or after_job or (jms and not client_ack):
                            pending['autoConfirm'] = True
                        if jms:
                            pending['workflowManaged'] = True
                            if item.get('replyTo'):
                                pending.update(replyResource=(technology, connection), replyTo=item['replyTo'],
                                               correlationId=item.get('correlationId') or item['id'])
                if not jms and (scope := ctx.get('_deliveryScope')) is not None:
                    self.track_delivery(scope, {'ackIds': [m['ackId'] for m in received if m.get('ackId')]}, managed=True)
                if technology in ('ems', 'jms'):
                    first = received[0] if received else {}
                    output = {'received': bool(received), 'replyTo': first.get('replyTo'),
                              'correlationId': first.get('correlationId'), 'ackIds': [m['ackId'] for m in received if m.get('ackId')],
                              'body': first.get('data'), 'headers': {'JMSMessageID': first.get('id'), 'JMSTimestamp': first.get('timestamp'), 'JMSCorrelationID': first.get('correlationId'), 'JMSReplyTo': first.get('replyTo'), 'JMSType': first.get('type'), 'JMSPriority': first.get('priority'), 'JMSDeliveryMode': first.get('deliveryMode'), 'JMSExpiration': first.get('expiration'), 'JMSRedelivered': bool(first.get('redelivered'))}, 'properties': first.get('attributes', {}), 'ackId': first.get('ackId'), 'messages': received, 'count': len(received)}
                    if (scope := ctx.get('_deliveryScope')) is not None:
                        self.track_delivery(scope, output)
                    return output
                if technology == 'pubsub':
                    first = received[0] if received else {}
                    return {'MessageID': first.get('id'), 'PublishTime': first.get('timestamp'), 'Data': first.get('data'), 'Attributes': first.get('attributes', {}), 'AckID': first.get('ackId'), 'ackId': first.get('ackId'), 'ackIds': [m['ackId'] for m in received if m.get('ackId')], 'messages': received, 'count': len(received)}
                if technology == 'kafka':
                    return {'destination': destination, **kafka_batch_output(destination, received)}
                return {'messages': received, 'count': len(received), 'destination': destination, 'ackId': received[0].get('ackId') if received else None, 'ackIds': [item['ackId'] for item in received if item.get('ackId')]}
            if technology == 'kafka':
                partition = kafka_number(cfg.get('partitionId') if custom_partition else cfg.get('partitionId') or 0, 'partition')
                key = (broker_key, partition)
                offset = self._kafka_offsets.get(key, 0)
                self._kafka_offsets[key] = offset + 1
                envelope.update(topic=destination, partition=partition, offset=offset, headers=attributes)
            self._enqueue_message(broker_key, envelope)
            if technology == 'pubsub': return {'TopicName': destination, 'MessageID': envelope['id'], 'messageId': envelope['id'], 'published': True}
            if technology in ('ems', 'jms'): return {'messageId': envelope['id'], 'destination': destination, 'timestamp': envelope['timestamp'], 'published': True}
            if technology != 'kafka':
                envelope.update(topic=destination, partition=0, offset=len(self.messages[broker_key])-1)
            return {'messageId': envelope['id'], 'topic': destination, 'partition': envelope['partition'], 'offset': envelope['offset'], 'timestamp': envelope['timestamp'], 'published': True}
        if technology in ('ems', 'jms'):
            # Authentication requirements belong to the provider. Blank
            # credentials also support factory/JNDI defaults and anonymous QA
            # brokers; do not reject them differently from direct archives.
            if str(rcfg.get('connectionFactoryType', 'Direct')).lower() == 'jndi':
                required = {'JNDI provider URL':rcfg.get('jndiProviderUrl'), 'JNDI connection factory':rcfg.get('connectionFactory')}
                if technology == 'jms': required['JNDI context factory'] = rcfg.get('jndiContextFactory')
            else:
                required = {'JMS connection URL':rcfg.get('serverUrl')}
            missing = [name for name, value in required.items() if not str(value or '').strip()]
            if missing: raise MinaFault(f"Required connection values are missing: {', '.join(missing)}", fault_type='JMSConnectionException')
            options = {**cfg, 'topic': 'topic' in operation or operation == 'publish' or
                       str(cfg.get('messagingStyle') or '').lower() == 'topic',
                       'clientAcknowledge': client_ack, 'properties': attributes,
                       'parallelSessions': self.listener_worker_count(technology, cfg)}
            try:
                if operation == 'request_reply':
                    self._jms_receivers_used = True  # its warm sessions are closed with the application
                    output = await asyncio.to_thread(execute_jms, rcfg, 'request', str(destination), payload, options)
                    body = jms_message_body(output)
                    return {**output, 'body': body, 'count': 1 if output.get('received') else 0, 'destination': destination}
                if operation in receive_ops:
                    self._jms_receivers_used = True
                    if (options['topic'] and self.as_bool(cfg.get('durable')) and not self.as_bool(cfg.get('sharedSubscription'))
                            and not str(rcfg.get('clientId') or '').strip()):
                        raise MinaFault('A durable subscriber needs a Client ID on its connection (or a shared subscription)', fault_type='JMSInvalidInputException')
                    # A topic subscriber keeps its subscription open: messages published
                    # between two short-lived subscriptions would be lost.
                    if client_ack or operation == 'wait_request' or operation in ('topic_subscriber', 'subscribe') or (
                            operation in ('queue_receiver', 'receive_message') and (int(cfg.get('maxMessages') or 1) == 1 or ctx.get('_listenerLoop'))):
                        result = await self._receive_jms(technology, resource.id, rcfg, destination, options, ctx, client_ack, after_job)
                        if (scope := ctx.get('_deliveryScope')) is not None:
                            self.track_delivery(scope, result)
                        return result
                    output = await asyncio.to_thread(execute_jms, rcfg, 'receive', str(destination), None, options)
                    if not output.get('received'):
                        return {'received': False, 'body': None, 'headers': {}, 'properties': {}, 'ackId': None, 'messages': [], 'count': 0}
                    records = []
                    for native in output.get('messages') or [output]:
                        body = jms_message_body(native)
                        message_id = native.get('headers', {}).get('JMSMessageID') or str(uuid.uuid4())
                        records.append({'id':message_id, 'data':body, 'attributes':native.get('properties', {}), 'ackId':None})
                    headers = output.get('headers') or {}
                    return {**output, 'body': records[0]['data'], 'ackId': None,
                            'replyTo': headers.get('JMSReplyTo'), 'correlationId': headers.get('JMSCorrelationID'),
                            'ackIds': [], 'messages': records, 'count': len(records)}
                output = await self._publish_jms_isolated(rcfg, str(destination), payload, options)
                return {**output, 'destination':destination, 'timestamp':timestamp, 'published':True}
            except JavaBridgeError as exc:
                raise MinaFault(str(exc), fault_type='JMSConnectionException') from exc
        if technology == 'kafka':
            from .kafka_payload import KafkaBatch, decode_kafka_value, encode_kafka_value
            try: from confluent_kafka import Consumer, Producer, TopicPartition
            except ImportError: raise RuntimeError('External Kafka mode requires confluent-kafka')
            from .kafka_client import BrokerErrors, DeliveryPoller, KafkaSession, kafka_connection_settings, kafka_headers, require_broker, store_offsets
            common = {**kafka_connection_settings(rcfg), 'request.timeout.ms': int(rcfg.get('requestTimeoutMilliseconds', 30000) or 30000), 'reconnect.backoff.ms': int(rcfg.get('reconnectBackoffMilliseconds', 50) or 50), 'retry.backoff.ms': int(rcfg.get('retryBackoffMilliseconds', 100) or 100), 'socket.keepalive.enable': True, **client_settings(rcfg.get('clientProperties'), 'The client properties of the Kafka connection')}
            def is_avro(field):
                return str(cfg.get(field) or '').strip().lower() == 'avro schema'
            def schema_registry():
                from .schema_registry import SchemaRegistry
                return SchemaRegistry(rcfg, cfg)
            if operation in receive_ops:
                # "Auto" acknowledgement inside a workflow job commits offsets only
                # after the job completes successfully (at-least-once); a failed
                # job leaves them uncommitted so the records are redelivered.
                # An explicit enableAutoCommit=true keeps librdkafka auto-commit.
                deferred_ack = (not client_ack and self._settles_after_job(ctx)
                                and not self.as_bool(cfg.get('enableAutoCommit', False)))
                manual_ack = client_ack or deferred_ack
                listening = bool(ctx.get('_listenerLoop'))
                registry = schema_registry() if is_avro('valueDeserializer') or is_avro('keyDeserializer') else None
                def decoded(raw, part):
                    field = f'{part}Deserializer'
                    return registry.decode(raw, part) if is_avro(field) else decode_kafka_value(raw, cfg.get(field, 'String'))
                def kafka_record(message):
                    return {'id':f'{message.topic()}:{message.partition()}:{message.offset()}','data':decoded(message.value(), 'value'),'key':decoded(message.key(), 'key'),'topic':message.topic(),'partition':message.partition(),'offset':message.offset(),'timestamp':message.timestamp()[1],'headers':kafka_headers(message.headers())}
                consumer_cfg = {**common, 'group.id': cfg.get('groupId') or rcfg.get('groupId', 'mina'), 'auto.offset.reset': cfg.get('autoOffsetReset', cfg.get('offsetReset', 'earliest')), 'enable.auto.commit': self.as_bool(cfg.get('enableAutoCommit', not client_ack)), 'fetch.min.bytes': int(cfg.get('fetchMinBytes', 1) or 1), 'max.poll.records': int(cfg.get('maxPollRecords', cfg.get('maxMessages', 1)) or 1), 'session.timeout.ms': int(cfg.get('sessionTimeoutMs', 45000) or 45000), 'heartbeat.interval.ms': int(cfg.get('heartbeatIntervalMs', 3000) or 3000), **client_settings(cfg.get('additionalProperties'), 'The additional Kafka properties')}
                # This producer-only setting otherwise logs a native warning
                # for every newly opened consumer during polling workloads.
                consumer_cfg.pop('request.timeout.ms', None)
                if manual_ack:
                    consumer_cfg.update({'enable.auto.commit': False, 'enable.auto.offset.store': False})
                elif listening or kafka_assignment(cfg, custom_partition) is None:
                    # A Debug starter and a Get inside a job acknowledge on receive (see
                    # _settles_after_job); without a commit the next Get read the same record again.
                    # A Get of a chosen partition and position commits only when auto commit is on.
                    consumer_cfg['enable.auto.commit'] = True
                # The client otherwise counts a record as processed as soon as it is
                # polled, also when this receive then fails or is stopped.
                stores_offsets = 'enable.auto.offset.store' not in consumer_cfg
                consumer_cfg.setdefault('enable.auto.offset.store', False)
                abandoned = threading.Event()
                topics =[item.strip() for item in str(destination).split(';') if item.strip()]
                def topic_partitions(assignment):
                    partitions, offset = assignment
                    return [TopicPartition(topic, partition, offset) for topic in topics for partition in sorted(partitions)]
                def listen_kafka():
                    assignment = kafka_assignment(cfg, custom_partition, len(topics))
                    def open_session():
                        errors = BrokerErrors()
                        return KafkaSession(Consumer({'error_cb': errors, **consumer_cfg}), topics, topic_partitions(assignment) if assignment else None,
                                            TopicPartition, tracked=manual_ack, errors=errors, stores_offsets=stores_offsets)
                    session = self._listener_client(ctx, 'kafka', [consumer_cfg, destination, assignment and sorted(assignment[0]), assignment and assignment[1]], open_session)
                    native_messages = session.receive(max(1, min(10000, int(cfg.get('maxMessages') or 1))), max(0.0, float(cfg.get('timeout') or 1)),
                                                      max(0.0, float(cfg.get('assignmentTimeout', 10) or 0)))
                    messages = []
                    try:
                        for message in native_messages:
                            messages.append(kafka_record(message))
                    except BaseException:
                        # The good records before a bad one still get their job; the bad one is reported next.
                        for message in native_messages[len(messages):] if manual_ack else native_messages:
                            session.settle(message, False)
                        if manual_ack and not messages: raise
                        if not messages:  # report the bad record and go on after it
                            session.hand_over(native_messages[:1], native_messages[1:])
                            raise
                    if not manual_ack:
                        taken = 0 if abandoned.is_set() else len(messages)
                        session.hand_over(native_messages[:taken], native_messages[taken:])
                    if manual_ack:
                        for item, native_message in zip(messages, native_messages):
                            item['ackId'] = self.register_acknowledgement('kafka', item['id'],
                                lambda m=native_message: asyncio.to_thread(session.settle, m, True),
                                lambda m=native_message: asyncio.to_thread(session.settle, m, False))
                            if deferred_ack:
                                self.acknowledgements[item['ackId']]['autoConfirm'] = True
                    return kafka_batch_output(destination, messages)
                if listening:
                    return await self._receive_batch(listen_kafka, ctx, manual_ack, abandoned)
                def receive_kafka():
                    errors = BrokerErrors()
                    consumer = Consumer({'error_cb': errors, **consumer_cfg})
                    handed_off = False
                    try:
                        assignment = kafka_assignment(cfg, custom_partition, len(topics))
                        if assignment:
                            consumer.assign(topic_partitions(assignment))
                        else: consumer.subscribe(topics)
                        messages, native_messages = [], []
                        timeout = max(0.0, float(1 if cfg.get('timeout') in (None, '') else cfg['timeout']))
                        deadline = perf_counter() + timeout
                        first_message = None
                        def assigned():
                            try: return bool(consumer.assignment())
                            except Exception: return True
                        if not assignment:
                            # A new group member receives nothing until the group
                            # rebalance assigns partitions, which routinely takes
                            # longer than the receive timeout. Wait (bounded) for the
                            # assignment first, then apply the receive timeout.
                            assignment_wait = max(0.0, float(cfg.get('assignmentTimeout', 10) or 0))
                            assign_deadline = perf_counter() + assignment_wait
                            while not assigned() and perf_counter() < assign_deadline:
                                first_message = consumer.poll(min(.1, max(0.0, assign_deadline - perf_counter())))
                                if first_message is not None: break
                            if first_message is None:
                                deadline = perf_counter() + timeout
                        for index in range(max(1, min(10000, int(cfg.get('maxMessages') or 1)))):
                            if index == 0 and first_message is not None:
                                message = first_message
                            else:
                                message = consumer.poll(max(0.0, deadline - perf_counter()) if index == 0 else 0)
                            if message is None: break
                            error = message.error()
                            if error:
                                error_type = getattr(importlib.import_module('confluent_kafka'), 'KafkaError', None)
                                if error_type is not None and error.code() == error_type._PARTITION_EOF: break
                                if messages: break  # hand over what was read; the next receive reports the error
                                raise RuntimeError(str(error))
                            # Not "if message": a record without a value (a tombstone) has length 0.
                            try:
                                item = kafka_record(message)
                            except Exception:
                                if messages: break  # the next receive starts at this record and reports it
                                if manual_ack: raise
                                if stores_offsets: store_offsets(consumer, [message])  # never stuck on one bad record
                                raise
                            messages.append(item); native_messages.append(message)
                        if not messages and (assignment or errors.lost or errors.refused or not assigned()):
                            # Nothing arrived and no broker has answered yet: an empty topic, or no connection?
                            require_broker(consumer, errors)
                        if stores_offsets and not abandoned.is_set():
                            store_offsets(consumer, native_messages)
                        if manual_ack:
                            batch = KafkaBatch(consumer, native_messages)
                            for item, native_message in zip(messages, native_messages):
                                item['ackId'] = self.register_acknowledgement('kafka', item['id'],
                                    lambda m=native_message: asyncio.to_thread(batch.settle, m, True),
                                    lambda m=native_message: asyncio.to_thread(batch.settle, m, False))
                                if deferred_ack:
                                    self.acknowledgements[item['ackId']]['autoConfirm'] = True
                            handed_off = bool(native_messages)
                        return kafka_batch_output(destination, messages)
                    finally:
                        if not handed_off: consumer.close()
                return await self._receive_batch(receive_kafka, ctx, manual_ack, abandoned)
            partition_id = kafka_number(cfg.get('partitionId'), 'partition') if custom_partition else -1
            if is_avro('valueSerializer') or is_avro('keySerializer'):
                registry = schema_registry()
                def encode_avro():  # may call the registry over HTTP
                    return (registry.encode(payload, str(destination), 'value') if is_avro('valueSerializer') else encode_kafka_value(payload, cfg.get('valueSerializer', 'String')),
                            registry.encode(cfg.get('key'), str(destination), 'key') if is_avro('keySerializer') else encode_kafka_value(cfg.get('key'), cfg.get('keySerializer', 'String')))
                raw, key = await asyncio.to_thread(encode_avro)
            else:
                raw = encode_kafka_value(payload, cfg.get('valueSerializer', 'String'))
                key = encode_kafka_value(cfg.get('key'), cfg.get('keySerializer', 'String'))
            producer_cfg = {**common, 'acks': str(cfg.get('acks','all')), 'compression.type': cfg.get('compressionType','none'), 'retries': int(3 if cfg.get('retries') in (None, '') else cfg['retries']), 'batch.size': int(cfg.get('batchSize',16384) or 16384), 'linger.ms': int(cfg.get('lingerMs',0) or 0), 'queue.buffering.max.kbytes': max(1, int(cfg.get('bufferMemory',33554432) or 33554432) // 1024), 'message.max.bytes': int(cfg.get('maxRequestSize',1048576) or 1048576), 'enable.idempotence': self.as_bool(cfg.get('enableIdempotence',False)), 'socket.keepalive.enable': True, **client_settings(cfg.get('additionalProperties'), 'The additional Kafka properties')}
            if self.as_bool(cfg.get('requireBrokerAcknowledgement')):
                producer_cfg['acks'] = 'all'
            if cfg.get('transactionalId'):
                # Kafka only accepts a transactional producer with idempotence and acks=all.
                producer_cfg.update({'transactional.id': cfg['transactionalId'], 'enable.idempotence': True, 'acks': 'all'})

            loop = asyncio.get_running_loop()
            confirmation = loop.create_future()
            def confirm():
                if not confirmation.done(): confirmation.set_result(None)

            def publish_kafka():
                """Buffer normally; wait only when the activity requests confirmation.

                Kafka throughput collapses when every record turns into a synchronous
                broker round trip.  The persistent librdkafka producer already owns a
                background I/O thread and batching queue, so ordinary publishes return
                after enqueueing.  Transactions and explicit confirmation retain the
                previous delivery-report semantics.
                """
                worker_started = perf_counter()
                transactional = bool(cfg.get('transactionalId'))
                wait_for_delivery = transactional or self.as_bool(cfg.get('waitForDelivery', False))
                reused = True
                def create_producer():
                    nonlocal reused
                    reused = False
                    return Producer(producer_cfg)
                producer, one_shot = self._publisher('kafka', producer_cfg, create_producer)
                producer_ready = perf_counter()
                delivered = {}; completed = threading.Event()
                # Cached, non-transactional confirmations must not occupy a send
                # worker for the entire broker round trip. Four slow deliveries
                # used to prevent even buffered sends to healthy brokers.
                async_confirmation = wait_for_delivery and not transactional and not one_shot
                def delivery(error, message):
                    if error:
                        delivered['error'] = str(error)
                        # Buffered (non-waiting) publishes return before this report
                        # arrives; never let a broker rejection disappear silently.
                        self.kafka_delivery_failures += 1
                        logging.getLogger(__name__).error('Kafka delivery to topic %r failed: %s', destination, error)
                    else: delivered.update({'partition':message.partition(),'offset':message.offset(),'timestamp':message.timestamp()[1]})
                    completed.set()
                    if async_confirmation:
                        try: loop.call_soon_threadsafe(confirm)
                        except RuntimeError: pass  # the job's event loop has already ended
                def produce_record(wait: bool):
                    timeout = max(.001, float(cfg.get('publishTimeout') or float(rcfg.get('requestTimeoutMilliseconds') or 30000) / 1000))
                    deadline = perf_counter() + timeout
                    producer.poll(0)
                    while True:
                        try:
                            producer.produce(destination, raw, key=key, partition=partition_id, headers=list(attributes.items()), callback=delivery)
                            break
                        except BufferError:
                            # Apply bounded backpressure only when the local producer
                            # queue is full; do not impose a broker round trip normally.
                            if perf_counter() >= deadline:
                                raise TimeoutError(f'The Kafka producer queue stayed full for {timeout:g} seconds; the brokers are not accepting records fast enough')
                            producer.poll(.01)
                    if not wait:
                        producer.poll(0)
                        return
                    while not completed.is_set() and perf_counter() < deadline:
                        producer.poll(min(.01, max(0, deadline - perf_counter())))
                    if not completed.is_set(): raise TimeoutError(f'Kafka publish timed out after {timeout:g} seconds waiting for broker acknowledgement')
                try:
                    if transactional:
                        cache_key, operation_lock = self._publisher_operation_lock('kafka', producer_cfg)
                        with operation_lock:
                            limit = max(1.0, float(cfg.get('publishTimeout') or float(rcfg.get('requestTimeoutMilliseconds') or 30000) / 1000))
                            transaction_deadline = perf_counter() + limit
                            def remaining():  # these calls otherwise wait for twice the transaction timeout
                                return max(1.0, transaction_deadline - perf_counter())
                            try:
                                if one_shot or cache_key not in self._initialized_transactional_publishers:
                                    producer.init_transactions(remaining())
                                    if not one_shot: self._initialized_transactional_publishers.add(cache_key)
                                producer.begin_transaction()
                            except Exception:
                                self._discard_publisher(cache_key, producer)
                                raise
                            try:
                                produce_record(True)
                                producer.commit_transaction(remaining())
                            except Exception:
                                try:
                                    producer.abort_transaction(min(10.0, limit))
                                except Exception:
                                    # Fenced or otherwise fatal: this producer can never publish
                                    # again, so the next job must open a new one.
                                    self._discard_publisher(cache_key, producer)
                                raise
                    else:
                        try:
                            produce_record(wait_for_delivery and not async_confirmation)
                            if not wait_for_delivery and not one_shot:
                                with self._publisher_lock:
                                    poller = self._kafka_pollers.get(producer)
                                    if poller is None: poller = self._kafka_pollers[producer] = DeliveryPoller(producer)
                                poller.watch()
                        except Exception as exc:
                            # An idempotent producer never works again after a fatal error, for
                            # example when the broker lost its state. It refused this record
                            # before queueing it, so a new producer cannot send it twice.
                            reason = exc.args[0] if exc.args else None
                            # produce() reports it as code _FATAL (-150), poll() with the fatal flag.
                            if one_shot or not (hasattr(reason, 'fatal') and (reason.fatal() or reason.code() == -150)):
                                raise
                            self._discard_publisher(self._publisher_key('kafka', producer_cfg), producer)
                            producer, one_shot = self._publisher('kafka', producer_cfg, create_producer)
                            async_confirmation = wait_for_delivery and not one_shot
                            produce_record(wait_for_delivery and not async_confirmation)
                except BaseException:
                    if one_shot: producer.flush(3)
                    raise
                if one_shot:
                    # This producer is dropped now, with every record it still holds.
                    limit = max(3.0, float(cfg.get('publishTimeout') or float(rcfg.get('requestTimeoutMilliseconds') or 30000) / 1000))
                    if producer.flush(limit) and not completed.is_set():
                        raise TimeoutError(f'Kafka publish timed out after {limit:g} seconds waiting for broker acknowledgement')
                if delivered.get('error'): raise RuntimeError(delivered['error'])
                confirmed_now = completed.is_set() and not delivered.get('error')
                # Without waitForDelivery the record is only enqueued: report that
                # honestly (deliveryStatus "queued"); failures are logged and counted
                # in kafka_delivery_failures when the broker report arrives.
                result = {**delivered, 'queued': True, 'deliveryConfirmed': confirmed_now,
                        'deliveryStatus': 'confirmed' if confirmed_now else ('pending' if async_confirmation else 'queued'),
                        'producerReused': reused, 'publisherQueueMs': round((worker_started - publish_started) * 1000, 3),
                        'producerSetupMs': round((producer_ready - worker_started) * 1000, 3),
                        'sendAndWaitMs': round((perf_counter() - producer_ready) * 1000, 3)}
                pending = (producer, delivered, producer_ready) if async_confirmation else None
                return result, pending

            publish_started = perf_counter()
            delivered, pending = await self._publish_kafka_isolated(publish_kafka, bool(cfg.get('transactionalId')))
            if pending is not None:
                producer, report, producer_ready = pending
                timeout = max(.001, float(cfg.get('publishTimeout') or float(rcfg.get('requestTimeoutMilliseconds') or 30000) / 1000))
                with self._publisher_lock:
                    poller = self._kafka_pollers.get(producer)
                    if poller is None: poller = self._kafka_pollers[producer] = DeliveryPoller(producer)
                with poller:
                    try: await asyncio.wait_for(confirmation, timeout)
                    except asyncio.TimeoutError:
                        raise TimeoutError(f'Kafka publish timed out after {timeout:g} seconds waiting for broker acknowledgement; delivery may still occur') from None
                if report.get('error'): raise RuntimeError(report['error'])
                delivered.update(report)
                delivered['deliveryConfirmed'] = True
                delivered['deliveryStatus'] = 'confirmed'
                delivered['sendAndWaitMs'] = round((perf_counter() - producer_ready) * 1000, 3)
            return {**envelope, **delivered, 'messageId':envelope['id'], 'topic':destination, 'published':True,
                    'publishLatencyMs': round((perf_counter() - publish_started) * 1000, 3)}
        if technology == 'pubsub':
            try: from google.cloud import pubsub_v1
            except ImportError: raise RuntimeError('External Google Pub/Sub mode requires google-cloud-pubsub')
            project_id = pubsub_project_id({**rcfg, 'projectId': cfg.get('projectId') or rcfg.get('projectId')})
            if operation in receive_ops:
                # Like Kafka: "Auto" inside a workflow job acks only after the job
                # succeeds; ackOnReceive=true restores the at-most-once behavior.
                deferred_ack = (not client_ack and self._settles_after_job(ctx)
                                and not self.as_bool(cfg.get('ackOnReceive', False)))
                manual_ack = client_ack or deferred_ack
                data_format = str(cfg.get('valueDeserializer') or cfg.get('dataDeserializer') or 'String').strip().lower()

                from .text_safety import decode_received
                def pubsub_data(raw: bytes, record: dict):
                    """Decode message data without corrupting binary payloads.

                    "Byte Array" always returns base64 text (matching Kafka). The
                    default "String" decodes UTF-8 strictly; data that is not valid
                    UTF-8 (Avro, protobuf, gzip, ...) is returned as base64 with
                    dataEncoding="base64" instead of being lossily replaced.
                    """
                    raw = bytes(raw or b'')
                    if data_format == 'json':
                        try:
                            return loads_exact(decode_received(raw).removeprefix('\ufeff')) if raw else None
                        except ValueError as exc:
                            raise MinaFault(f"Pub/Sub message {record.get('id')} is not valid UTF-8 JSON: {exc}",
                                            fault_type='GooglePubSubPluginException') from exc
                    if data_format == 'byte array':
                        record['dataEncoding'] = 'base64'
                        return base64.b64encode(raw).decode('ascii')
                    try:
                        return raw.decode('utf-8')
                    except UnicodeDecodeError:
                        record['dataEncoding'] = 'base64'
                        logging.getLogger(__name__).warning(
                            'Pub/Sub message %s is not valid UTF-8; exposing it as base64 (set Byte Array to make this explicit)',
                            record.get('id'))
                        return base64.b64encode(raw).decode('ascii')

                abandoned = threading.Event()
                def receive_pubsub():
                    # TLS and authentication cost far more than a pull: a starter keeps
                    # one subscriber client, and pulls inside jobs share a cached one.
                    subscriber_config = {**{key: value for key, value in rcfg.items() if not str(key).startswith('_')},
                                         'projectId': cfg.get('projectId') or rcfg.get('projectId')}
                    def open_subscriber():
                        return create_pubsub_client(pubsub_v1.SubscriberClient, subscriber_config)
                    receiver = None
                    if ctx.get('_listenerLoop'):
                        from .google_pubsub import PubSubReceiver
                        receiver = self._listener_client(ctx, 'pubsub', [subscriber_config, destination], lambda: PubSubReceiver(open_subscriber()))
                        subscriber, owned = receiver.client, False
                    elif ctx.get('project') is not None:
                        subscriber, owned = self._publisher('pubsub-receive', subscriber_config, open_subscriber)
                    else:
                        subscriber, owned = open_subscriber(), True
                    handed_off = False
                    try:
                        path = str(destination) if str(destination).startswith('projects/') else subscriber.subscription_path(project_id, destination)
                        try:
                            received = subscriber.pull(request={'subscription': path, 'max_messages': max(1,min(1000,int(cfg.get('maxMessages') or 1)))}, timeout=float(cfg.get('receiveTimeout') or cfg.get('timeout') or 10)).received_messages
                        except Exception as exc:
                            # An empty subscription answers a pull with "deadline
                            # exceeded": no message arrived, nothing failed.
                            if type(exc).__name__ != 'DeadlineExceeded':
                                if receiver is not None: receiver.close()
                                raise
                            from .google_pubsub import require_connection
                            try:
                                require_connection(subscriber)  # an unreachable service ends the same way
                            except ConnectionError:
                                if receiver is not None: receiver.close()
                                raise
                            received = []
                        messages, native_ack_ids, unreadable, problem = [], [], [], None
                        for item in received:
                            ordering_key = getattr(item.message, 'ordering_key', None)
                            attempt = getattr(item, 'delivery_attempt', None)
                            record = {'orderingKey': ordering_key if isinstance(ordering_key, str) else '',
                                      'deliveryAttempt': attempt if isinstance(attempt, int) and attempt else None, 'id':item.message.message_id,'messageId':item.message.message_id,'attributes':dict(item.message.attributes),'publishTime':item.message.publish_time.isoformat() if item.message.publish_time else None}
                            try:
                                record['data'] = pubsub_data(item.message.data, record)
                            except MinaFault as exc:
                                unreadable.append(item.ack_id); problem = problem or exc
                                logging.getLogger(__name__).error('%s. The message goes back to the subscription', exc)
                                continue
                            messages.append(record); native_ack_ids.append(item.ack_id)
                        if unreadable:
                            # One unreadable message must not keep the readable ones of its pull from their job.
                            subscriber.modify_ack_deadline(request={'subscription': path, 'ack_ids': unreadable, 'ack_deadline_seconds': 0})
                            if not messages: raise problem
                        if manual_ack:
                            pending = {'count': len(native_ack_ids)}
                            settlement_lock = threading.Lock()
                            unsettled = set(native_ack_ids)
                            all_settled = threading.Event()
                            def pubsub_settle(native_ack_id, confirm):
                                # Each delivery settles exactly once: a release after a
                                # failed confirm must not count it again.
                                with settlement_lock:
                                    if native_ack_id not in unsettled:
                                        return
                                    unsettled.discard(native_ack_id)
                                def answer(client):
                                    request = {'subscription': path, 'ack_ids': [native_ack_id]}
                                    if confirm: client.acknowledge(request=request)
                                    else: client.modify_ack_deadline(request={**request, 'ack_deadline_seconds': 0})
                                try:
                                    try:
                                        answer(subscriber)
                                    except Exception:
                                        if receiver is None or not receiver.closed: raise
                                        # The starter stopped before its last message was settled. Without an
                                        # answer Pub/Sub holds that message back until the ack deadline.
                                        extra = open_subscriber()
                                        try: answer(extra)
                                        finally: extra.close()
                                finally:
                                    with settlement_lock:
                                        pending['count'] -= 1
                                        closed = pending['count'] == 0
                                    if closed:
                                        all_settled.set()
                                        if owned: subscriber.close()
                            if native_ack_ids and (deferred_ack or ctx.get('_deliveryScope') is not None or receiver is not None):
                                # The message is held until the job confirms it or
                                # ends: keep extending its ack deadline so Pub/Sub
                                # does not redeliver it while the job is running.
                                interval = max(1.0, float(cfg.get('ackExtensionIntervalSeconds', 20) or 20))
                                extension = int(max(10, min(600, float(cfg.get('ackDeadlineSeconds') or rcfg.get('ackDeadlineSeconds') or 60))))
                                # A late extension is a redelivery while the job still runs.
                                interval = min(interval, extension / 2)
                                limit = perf_counter() + max(interval, float(cfg.get('maxAckExtensionSeconds', 3600) or 3600))
                                def extend_leases():
                                    # The subscription's own deadline, 10 seconds or more, counts until the first extension.
                                    pause = min(interval, 3.0)
                                    while not all_settled.wait(pause) and perf_counter() < limit and not (receiver is not None and receiver.closed):
                                        pause = interval
                                        with settlement_lock:
                                            ack_ids = sorted(unsettled)
                                        if not ack_ids:
                                            return
                                        try:
                                            subscriber.modify_ack_deadline(request={'subscription': path, 'ack_ids': ack_ids,
                                                                                    'ack_deadline_seconds': extension})
                                        except Exception:
                                            logging.getLogger(__name__).warning('Could not extend the Pub/Sub ack deadline', exc_info=True)
                                threading.Thread(target=extend_leases, name='mina-pubsub-lease', daemon=True).start()
                            for record, native_ack_id in zip(messages, native_ack_ids):
                                record['ackId'] = self.register_acknowledgement('pubsub', record['id'],
                                    lambda ack=native_ack_id: asyncio.to_thread(pubsub_settle, ack, True),
                                    lambda ack=native_ack_id: asyncio.to_thread(pubsub_settle, ack, False))
                                if deferred_ack:
                                    self.acknowledgements[record['ackId']]['autoConfirm'] = True
                            handed_off = bool(native_ack_ids)
                        else:
                            if received and abandoned.is_set():  # stopped: hand the messages back at once
                                subscriber.modify_ack_deadline(request={'subscription': path, 'ack_ids': native_ack_ids, 'ack_deadline_seconds': 0})
                            elif received: subscriber.acknowledge(request={'subscription':path,'ack_ids':native_ack_ids})
                        first = messages[0] if messages else {}
                        return {'subscription':path,'MessageID':first.get('messageId'),'PublishTime':first.get('publishTime'),'Data':first.get('data'),'Attributes':first.get('attributes',{}),'OrderingKey':first.get('orderingKey', ''),'DeliveryAttempt':first.get('deliveryAttempt'),'AckID':first.get('ackId'),'ackId':first.get('ackId'),'ackIds':[m['ackId'] for m in messages if m.get('ackId')],'messages':messages,'count':len(messages)}
                    finally:
                        if owned and not handed_off: subscriber.close()
                return await self._receive_batch(receive_pubsub, ctx, manual_ack, abandoned)
            publish_timeout = max(1.0, float(cfg.get('publishTimeout', 60) or 60))
            # Execution bookkeeping changes on every job and must never be
            # part of the publisher fingerprint. Including it prevented gRPC
            # channel reuse and paid TLS/authentication startup on each send.
            publish_config = {key: value for key, value in rcfg.items() if not str(key).startswith('_')}
            # A null ordering key means "unordered", never the literal text 'None'.
            ordering_key = str(cfg.get('orderingKey') or '')
            if payload is None or (isinstance(payload, (str, bytes)) and not payload):
                if not any(mapping(cfg.get(name)) for name in ('dynamicProperties', 'attributes', 'headers')):
                    raise MinaFault('Pub/Sub Publisher requires message data or at least one attribute', fault_type='PublisherInvalidInputException')
                payload = b''
            publish_config.update({
                'projectId': cfg.get('projectId') or rcfg.get('projectId'),
                'enableMessageOrdering': bool(ordering_key),
                'batchMaxMessages': int(cfg.get('batchMaxMessages') or rcfg.get('batchMaxMessages') or 100),
                'batchMaxBytes': int(cfg.get('batchMaxBytes') or rcfg.get('batchMaxBytes') or 1048576),
                'batchDelayThresholdMilliseconds': publisher_batch_delay(cfg, rcfg),
                'flowControlMaxMessages': int(cfg.get('flowControlMaxMessages') or rcfg.get('flowControlMaxMessages') or 1000),
                'flowControlMaxBytes': int(cfg.get('flowControlMaxBytes') or rcfg.get('flowControlMaxBytes') or 10485760),
            })
            data_format = str(cfg.get('valueSerializer') or cfg.get('dataSerializer') or 'String').strip().lower()
            from .text_safety import utf8_bytes
            if data_format == 'byte array':
                # The bytes a base64 string or a list of byte values stands for, as in Kafka.
                from .kafka_payload import encode_kafka_value
                try: raw = encode_kafka_value(payload, 'Byte Array')
                except MinaFault as exc:
                    raise MinaFault('Pub/Sub Byte Array data must be base64 text or a list of byte values (0-255)', fault_type='ValidationException') from exc
            elif data_format == 'json' and payload != b'':
                raw = dumps_exact(payload, separators=(',', ':')).encode()
            else:
                raw = bytes(payload) if isinstance(payload, (bytes, bytearray, memoryview)) else (utf8_bytes(payload, 'The Pub/Sub message') if isinstance(payload, str) else dumps_exact(payload).encode())

            reserved = sorted({'self', 'topic', 'data', 'ordering_key', 'retry', 'timeout'} & set(attributes))
            if reserved:  # the Google client takes attributes as keyword arguments
                raise MinaFault(f"Google's Pub/Sub client cannot send an attribute named {', '.join(reserved)}; use another name",
                                fault_type='PublisherInvalidInputException')

            def publish_pubsub():
                """Enqueue on the persistent batched publisher by default."""
                worker_started = perf_counter()
                publisher, one_shot = self._publisher('pubsub', publish_config, lambda: create_pubsub_client(pubsub_v1.PublisherClient, publish_config))
                try:
                    path = str(destination) if str(destination).startswith('projects/') else publisher.topic_path(project_id, destination)
                    def resume_ordering(future=None):
                        # A failed ordered publish pauses its key in the shared
                        # publisher; resume it so later jobs are not rejected forever.
                        if ordering_key and (future is None or (not future.cancelled() and future.exception() is not None)):
                            try: publisher.resume_publish(path, ordering_key)
                            except Exception: logging.getLogger(__name__).warning('Could not resume Pub/Sub ordering key', exc_info=True)
                    try:
                        from google.api_core.retry import Retry
                        try:
                            publish_future = publisher.publish(
                                path, raw, ordering_key=ordering_key,
                                retry=Retry(deadline=publish_timeout),
                                timeout=publish_timeout, **attributes,
                            )
                        except Exception:
                            resume_ordering()
                            raise
                        if isinstance(publish_future, ConcurrentFuture):
                            self._pubsub_pending.add(publish_future)  # close_publishers waits for these
                            publish_future.add_done_callback(self._pubsub_pending.discard)
                        if ordering_key and hasattr(publish_future, 'add_done_callback'):
                            publish_future.add_done_callback(resume_ordering)
                        enqueue_completed = perf_counter()
                        wait_for_delivery = self.as_bool(cfg.get('waitForDelivery', False)) or one_shot
                        # Google SDK futures can notify asyncio directly; do not
                        # occupy shared executor threads for network ACK waits.
                        asynchronous = wait_for_delivery and not one_shot and isinstance(publish_future, ConcurrentFuture)
                        message_id = publish_future if asynchronous else publish_future.result(timeout=publish_timeout + 2) if wait_for_delivery else None
                        if not wait_for_delivery:
                            # Consume asynchronous errors so the Google future
                            # cannot emit an unobserved-exception warning. The
                            # activity intentionally reports queued, not acked.
                            if hasattr(publish_future, 'add_done_callback'):
                                def report_failure(future):
                                    error = None if future.cancelled() else future.exception()
                                    if error is not None:
                                        self.pubsub_delivery_failures += 1
                                        logging.getLogger(__name__).error('Pub/Sub delivery to %s failed: %s', path, error)
                                publish_future.add_done_callback(report_failure)
                    except TimeoutError as exc:
                        raise RuntimeError(f'Google Pub/Sub publish timed out after {publish_timeout:g} seconds. Verify the topic, IAM permission, endpoint, proxy, and firewall settings.') from exc
                    return path, message_id, wait_for_delivery, worker_started, enqueue_completed
                finally:
                    if one_shot:
                        try: publisher.stop()
                        except Exception: pass
                        try: publisher.transport.close()
                        except Exception: pass

            publish_started = perf_counter()
            path, provider_message_id, delivery_confirmed, worker_started, enqueue_completed = await self._publish_pubsub_isolated(publish_pubsub)
            if isinstance(provider_message_id, ConcurrentFuture):
                waiter = asyncio.wrap_future(provider_message_id)
                waiter.add_done_callback(lambda done: None if done.cancelled() else done.exception())
                try: provider_message_id = await asyncio.wait_for(asyncio.shield(waiter), publish_timeout + 2)
                except asyncio.TimeoutError as exc:
                    raise RuntimeError('Google Pub/Sub publish confirmation timed out; delivery may still occur') from exc
            message_id = provider_message_id or envelope['id']
            completed = perf_counter()
            latency = round((completed - publish_started) * 1000, 3)
            return {**envelope, 'topic': path, 'TopicName': path, 'MessageID': message_id, 'messageId': message_id,
                    'providerMessageId': provider_message_id, 'published': True, 'queued': True,
                    'deliveryConfirmed': delivery_confirmed,
                    'publishLatencyMs': latency, 'publishTiming': {
                        'queueMs': round((worker_started - publish_started) * 1000, 3),
                        'enqueueMs': round((enqueue_completed - worker_started) * 1000, 3),
                        **({'confirmationMs': round((completed - enqueue_completed) * 1000, 3)} if delivery_confirmed else {}),
                        'totalMs': latency,
                    }}
        raise RuntimeError(f'Unsupported messaging technology {technology}')

    @staticmethod
    def assign_path(target: dict, path: str, value):
        parts = [part for part in str(path).split('.') if part]
        if not parts: return
        current = target
        for part in parts[:-1]:
            child = current.get(part)
            if not isinstance(child, dict): child = {}; current[part] = child
            current = child
        current[parts[-1]] = value

    def map_input_values(self, mappings: dict, ctx: dict) -> dict:
        """The mapped Input of an activity. A failure names every field that could not be mapped."""
        try:
            return self._map_input_values(mappings, ctx)
        except Exception as error:
            failures = []
            try: self._map_input_values(mappings, ctx, failures)
            except Exception: pass  # noqa: BLE001, S110 - what was found until here is reported
            fault = input_mapping_fault(error, failures)
            if fault is None: raise
            raise fault from error

    def _map_input_values(self, mappings: dict, ctx: dict, failures: list | None = None) -> dict:
        if not mappings: return {}
        # Build the job's lookup tables once; each loop item gets a shallow copy of ctx and would
        # otherwise rebuild (and deep-copy overrides of) every table per record. The tables live
        # on a shallow view so mapping never adds keys to the caller's process data.
        if '_lookupTables' not in ctx:
            ctx = dict(ctx)
            self.lookup_scope(ctx)
        cancelled = ctx.get('_mappingCancelled')
        copies = activity_occurrence_rules(mappings)
        if copies or any(isinstance(value, dict) and '$rule' in value and
                         (value.get('enabled') is False or value.get('pending')) for value in mappings.values()):
            primary = [{**(value if isinstance(value, dict) and '$rule' in value else {}), 'target':path}
                       for path,value in mappings.items() if path != INPUT_OCCURRENCES]
            active = active_mapping_rules(primary + copies)
            mappings = {rule['target']:mappings[rule['target']] for rule in active if not rule.get('occurrenceId')}
            copies = [rule for rule in active if rule.get('occurrenceId')]
        children_by_id = {}
        roots_by_parent = {}
        for rule in copies:
            if rule.get('duplicateOf'):
                roots_by_parent.setdefault(rule.get('parentOccurrenceId'), []).append(rule)
            else:
                children_by_id.setdefault(rule['occurrenceId'], []).append(rule)
        def loop(expression):
            return isinstance(expression, dict) and expression.get('$rule') in ('for-each', 'for-each-group')

        def structure(expression):
            return loop(expression) or isinstance(expression, dict) and expression.get('$rule') == 'copy-of'

        def scope_context(context, source_path, item, group, key, position, source_parent):
            frames = context.get('_mappingFocus', ())
            inherited_group, inherited_key = frames[-1][1:3] if frames else (None, None)
            focus = (item, group if group is not None else inherited_group, key if group is not None else inherited_key, position, source_parent)
            variables = {**context.get('vars', {}), 'current': item, 'currentGroup': focus[1] or [item]}
            if focus[1] is not None:
                variables['groupKey'] = focus[2]
            scoped = {**context, '_mappingFocus': (*frames, focus), 'vars': variables}
            source_paths = context.get('_mappingSourcePaths', ())
            scoped['_mappingSourcePaths'] = (*source_paths, (source_path, item))
            if not source_path or '[' in source_path: return scoped
            parts = source_path.split('.')
            if parts[0] not in ('input', 'last', 'vars', 'properties', 'activities', 'context', 'tasks', 'attributes'):
                parts = ['activities', parts[0], 'output', *parts[1:]]
            # Copy only dictionaries on the source path; never mutate process data.
            original, current = context, scoped
            for part in parts[:-1]:
                child = original.get(part, {}) if isinstance(original, dict) else {}
                current[part] = dict(child) if isinstance(child, dict) else {}
                current, original = current[part], child
            current[parts[-1]] = item
            return scoped

        # Plans contain mapping definitions only. Scope values belong to the
        # current row and must never survive a job or a duplicate occurrence.
        plans = {}
        def parent_path(path, parents):
            # Check only actual path boundaries, from the outermost loop inward.
            if not parents:
                return None
            pos = path.find('.')
            while pos >= 0:
                if path[:pos] in parents:
                    return path[:pos]
                pos = path.find('.', pos + 1)
            return None

        def plan(entries):
            parents = {path for path, expression in entries.items() if structure(expression)}
            roots = {path for path in parents if parent_path(path, parents) is None}
            children = {path: {} for path in roots if loop(entries[path])}
            fields = []
            for path, expression in entries.items():
                parent = parent_path(path, roots)
                if parent is None:
                    fields.append((path, expression, children.get(path, {})))
                elif parent in children:
                    children[parent][path[len(parent) + 1:]] = expression
            return roots, fields

        def evaluate(entries, context, prefix='', owner=None, place=''):
            result = {}
            key = (prefix, owner)
            if key not in plans:
                plans[key] = plan(entries)
            roots, fields = plans[key]
            def render(path, expression, children, scope):
                full = prefix + path + '.'
                if loop(expression):
                    item_expression = expression.get('itemExpression')
                    nested_copy = any(rule['target'].startswith(full) and rule.get('enabled', True)
                                      and (rule.get('select') or rule.get('source')) for rule in roots_by_parent.get(scope, ()))
                    if item_expression and (children or nested_copy):
                        raise ValueError(f'{full[:-1]}: clear Item value or remove the child mappings')
                    map_children = item_expression or children or expression.get('mapChildren') or nested_copy
                    source = expression.get('select') or expression.get('source')
                    present, values = self.input_mapping_source(source, context, omit_missing=expression.get('omitMissing'), sequence=True)
                    if not present: return False, None
                    values = values if isinstance(values, list) else ([] if values in (None, '') else [values])
                    grouped_loop = expression['$rule'] == 'for-each-group'
                    bindings = tuple(mapping_loop_bindings(expression))
                    if not grouped_loop and not map_children and not expression.get('sortBy') and not bindings:
                        return True, copy.deepcopy(values)
                    frames = context.get('_mappingFocus', ())
                    paths = tuple(path for path, _ in context.get('_mappingSourcePaths', ()))
                    source_path = mapping_collection_path(source, paths[-1] if paths else '',
                        group_source=mapping_group_source(frames, paths), ancestors=paths)
                    parent_ref = mapping_source_parent(source_path) if not frames else None
                    _, source_parent = self.input_mapping_source(parent_ref, context, omit_missing=True) if parent_ref else (False, None)
                    iterations = ((item, None, None) for item in values)
                    if grouped_loop:
                        grouped = {}
                        by = str(expression.get('groupBy') or '').strip()
                        for position, item in enumerate(values, 1):
                            if cancelled and cancelled(): raise asyncio.CancelledError
                            if not by:
                                key = item
                            elif re.fullmatch(r'[\w@#\x80-\U0010ffff-]+(?:\.[\w@#\x80-\U0010ffff-]+)*', by):
                                key = get_path(item, by)
                            else:
                                key = self.mapping_value(by, scope_context(context, source_path, item, None, None, position, source_parent))
                            grouped.setdefault(mapping_group_identity(key), (key, []))[1].append(item)
                        iterations = [(items[0], items, key) for key, items in grouped.values()]
                    def sort_key(key_expression, iteration, position):
                        if cancelled and cancelled(): raise asyncio.CancelledError
                        if re.fullmatch(r'[\w@#\x80-\U0010ffff-]+(?:\.[\w@#\x80-\U0010ffff-]+)*', key_expression):
                            return get_path(iteration[0], key_expression)
                        scoped = scope_context(context, source_path, *iteration, position, source_parent)
                        return self.mapping_value(key_expression, scoped)

                    iterations = order_mapping_iterations(iterations, {**expression, 'target': full[:-1]}, sort_key)
                    result_items = []
                    for position, (item, group, key) in enumerate(iterations, 1):
                        if cancelled and cancelled(): raise asyncio.CancelledError
                        scoped = scope_context(context, source_path, item, group, key, position, source_parent)
                        for name, binding in bindings:
                            scoped['vars'][name] = self.mapping_value(binding, scoped)
                        if item_expression:
                            result_items.append(copy.deepcopy(self.mapping_value(item_expression, scoped)))
                        elif map_children:
                            result_items.append(evaluate(children, scoped, full, scope, f'{place}{path}[{position}].'))
                        else:
                            result_items.append(copy.deepcopy({'key': str(key), 'items': group} if grouped_loop else item))
                    return True, result_items
                # Detach source values once. Parent loops assemble already isolated results.
                include, value = self.evaluate_mapping(expression, context)
                return include, snapshot_value(value) if isinstance(value, (dict, list, tuple)) else value

            def guarded(path, action):
                if failures is None: return action()
                try: return action()
                except Exception as error:
                    if len(failures) >= 1000: raise
                    failures.append((place + path, error))
                    return False, None

            for path, expression, children in fields:
                include, value = guarded(path, lambda: render(path, expression, children, owner))
                if include: guarded(path, lambda: self.assign_path(result, path, value))
            for rule in roots_by_parent.get(owner, ()):
                if not rule.get('enabled', True) or not rule['target'].startswith(prefix) or not (rule.get('select') or rule.get('source')): continue
                path = rule['target'][len(prefix):]
                if not path or parent_path(path, roots) is not None: continue
                full = rule['target'] + '.'
                children = {child['target'][len(full):]: {**child, '$rule':child.get('operator') or 'direct'}
                            for child in children_by_id.get(rule['occurrenceId'], ()) if child['target'].startswith(full) and child.get('enabled', True)}
                include, values = guarded(path, lambda: render(path, {**rule, '$rule':rule.get('operator') or 'for-each'}, children, rule['occurrenceId']))
                if not include or not values: continue
                previous = get_path(result, path)
                if isinstance(previous, dict) and previous and all(str(key).isdigit() for key in previous):
                    previous = [previous[key] for key in sorted(previous, key=int)]
                if not isinstance(previous, list): previous = [] if previous is None else [previous]
                previous.extend(values if isinstance(values, list) else [values])
                self.assign_path(result, path, previous)
            return result
        return evaluate({path: value for path, value in mappings.items() if path != INPUT_OCCURRENCES}, ctx)

    def mapping_value(self, expression, ctx):
        # A single field is the common case in large loops. Keep its type and
        # bypass literal parsing and interpolation.
        if isinstance(expression, str) and expression.startswith('${') and expression.find('}') == len(expression) - 1:
            return self.resolve(expression, ctx)
        literal, parsed = parse_literal(expression)
        if parsed: return literal
        if isinstance(expression, str) and '${' in expression and not expression.startswith('__mina_constant__:'):
            text = expression.strip()
            if re.fullmatch(r'\$\{[^}]+\}', text):
                return self.resolve(text, ctx)
            if not re.fullmatch(r'[\w:-]+\(.*\)', text, re.S):
                return re.sub(r'\$\{[^}]+\}', lambda m: interpolation_text(self.resolve(m[0], ctx)), expression)
        return self.resolve(expression, ctx)

    @staticmethod
    def scoped_mapping_reference(path, ctx, missing=None, *, flatten=False):
        for source, item in reversed(ctx.get('_mappingSourcePaths', ())):
            relative = _relative_path(path, source) if source else None
            if relative is not None:
                return True, get_path(item, relative, missing, flatten=flatten)
        return False, missing

    def input_mapping_source(self, expression, ctx, *, omit_missing=False, sequence=False, exact=False):
        # ``sequence``: a repeating rule's collection. A path that crosses arrays
        # (orders.lines) yields every line of every order, as in DataCompose.
        # ``exact``: a whole ${...} value keeps its type; a missing field is null,
        # never an empty string that would be stored as real data.
        if isinstance(expression, str):
            reference = re.fullmatch(r'\$\{([^}]+)\}', expression.strip())
            if reference and (omit_missing or '[' in reference[1] or (sequence or exact) and not reference[1].startswith('connections.')):
                path = _property_path(reference[1], ctx)
                missing = object()
                scoped, value = self.scoped_mapping_reference(path, ctx, missing, flatten=sequence)
                if not scoped:
                    head = re.split(r'[.\[]', path, maxsplit=1)[0]
                    if head not in ('input', 'last', 'vars', 'properties', 'activities', 'context', 'tasks', 'attributes'):
                        path = 'activities.' + head + '.output' + path[len(head):]
                    value = (property_value(ctx.get('properties'), path[11:], missing) if path.startswith('properties.')
                             else get_path(ctx, path, missing, flatten=sequence))
                return (not omit_missing, None) if value is missing else (True, value)
        return True, self.mapping_value(expression, ctx)

    def evaluate_mapping(self, expression, ctx) -> tuple[bool, Any]:
        """Evaluate the structured mapping statements used by every activity Input tab."""
        value_of = lambda source: self.input_mapping_source(source, ctx, exact=True)[1]
        if not isinstance(expression, dict) or '$rule' not in expression:
            return True, value_of(expression)
        rule = str(expression.get('$rule', '')).lower()
        source_expression = expression.get('select') or expression.get('source')
        if rule == 'if':
            if not self.condition(expression.get('condition', ''), ctx): return False, None
            return True, value_of(source_expression)
        if rule == 'when-otherwise':
            if self.condition(expression.get('condition', ''), ctx): return True, value_of(source_expression)
            return True, value_of(expression.get('otherwise'))
        if rule == 'choose':
            branches = expression.get('whens') or []
            if not branches and isinstance(expression.get('source'), str):
                try: branches = json.loads(expression['source'])
                except (TypeError, ValueError, json.JSONDecodeError): branches = []
            for branch in branches:
                if self.condition(branch.get('condition', ''), ctx): return True, value_of(branch.get('source'))
            if 'otherwise' not in expression: return False, None
            return True, value_of(expression['otherwise'])
        if 'constant' in expression:
            present, source = True, expression['constant']
        else:
            present, source = self.input_mapping_source(source_expression, ctx, omit_missing=expression.get('omitMissing'),
                                                        sequence=rule == 'copy-of', exact=True)
        if not present: return False, None
        if 'xmlOrderAliases' in expression:
            source = translate_xml_order(source, expression['xmlOrderAliases'])
            return bool(source), source
        if rule == 'copy-of':
            values = source if isinstance(source, list) else ([] if source in (None, '') else [source])
            return True, values
        return True, source


    @staticmethod
    def split_function_args(raw: str) -> list[str]:
        return _function_arguments(raw)

    def evaluate_function_expression(self, expression: str, ctx: dict, variables: dict | None = None, depth: int = 0, *, condition_paths=False):
        if depth > 32: raise RuntimeError('Custom function recursion exceeded 32 calls')
        variables = variables or {}
        text = expression.strip()
        if text in variables: return variables[text]
        focused, value = resolve_loop_focus(text, ctx.get('_mappingFocus') or activity_group_focus(ctx))
        if focused: return value
        if condition_paths and (reference := re.fullmatch(r'\$\{([^}]+)\}', text)):
            path = _property_path(reference.group(1), ctx)
            scoped, value = self.scoped_mapping_reference(path, ctx)
            if scoped: return value
            root = re.split(r'[.\[]', path, maxsplit=1)[0]
            if path.startswith('properties.'): return property_value(ctx.get('properties'), path[11:], None)
            if root in ('input', 'last', 'vars', 'properties', 'activities', 'tasks', 'context', 'attributes'):
                return get_path(ctx, path)
            return get_path(ctx.get('activities', {}), root + '.output' + path[len(root):])
        literal, parsed = parse_literal(text)
        if parsed: return literal
        if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
            return quoted_literal(text)
        if re.fullmatch(r'[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?', text):
            # Same literal rules as DataCompose: identifiers keep leading zeros
            # and a decimal no float can hold stays an exact Decimal.
            if re.match(r'[+-]?0\d', text): return text
            from .json_exact import exact_float
            return exact_float(text) if any(char in text for char in '.eE') else int(text)
        if text.lower() in ('true()', 'true'): return True
        if text.lower() in ('false()', 'false'): return False
        if text.lower() in ('null', '()'): return None
        call = re.fullmatch(r'([\w:-]+)\((.*)\)', text, re.S)
        if not call:
            value = self.resolve(text, ctx)
            if value == '' and (reference := re.fullmatch(r'\$\{([^.\[\]{}]+(?:\.[^.\[\]{}]+)+)\}', text)):
                # A function argument whose path crosses an array (join(${input.orders.id}, "|"))
                # is the XPath sequence of values, as in DataCompose, not an empty string.
                # A missing field is null there too, so truncate(${input.absent}, 3) gives null in both.
                path = reference[1]
                root = path.split('.', 1)[0]
                if root not in ('input', 'last', 'vars', 'activities', 'tasks', 'context'):
                    if root not in (ctx.get('activities') or {}): return None if self.pending_step(root, ctx) else value
                    path = 'activities.' + root + '.output' + path[len(root):]
                sequence = get_path(ctx, path)
                if isinstance(sequence, list): return sequence
                missing = object()
                if get_path(ctx, path, missing) is missing: return None
            return value
        name = call.group(1)
        arguments = self.split_function_args(call.group(2))
        def evaluate_argument(value):
            return self.evaluate_function_expression(value, ctx, variables, depth + 1, condition_paths=condition_paths)

        operator = name.lower().replace('-', '').replace('_', '')
        if operator == 'ifthenelse':
            position = 1 if arguments and evaluate_argument(arguments[0]) else 2
            return evaluate_argument(arguments[position]) if position < len(arguments) else None
        if operator in ('default', 'coalesce'):
            for value in arguments:
                result = evaluate_argument(value)
                if result not in (None, ''):
                    return result
            return None
        args = [evaluate_argument(item) for item in arguments]
        if name in ('xpath', 'xpath1', 'xpath2'):
            from .mapper_xml import parse_xml, xpath_value, xpath_context_source
            if not 1 <= len(args) <= 2: raise ValueError('xpath expects an expression and optional XML source')
            source = args[1] if len(args)>1 else xpath_context_source(ctx.get('last'))
            return xpath_value(parse_xml(source),args[0],'2.0' if name=='xpath2' else '1.0',{},properties=ctx.get('properties'))
        if name.startswith('custom:'):
            function_name = name.split(':', 1)[1]
            project = ctx.get('project')
            definition = next((item for item in (getattr(project, 'custom_functions', []) if project else []) if item.name == function_name), None)
            if not definition: raise RuntimeError(f'Custom function {function_name!r} was not found in this project')
            if len(args) != len(definition.parameters): raise RuntimeError(f'Custom function {function_name!r} expects {len(definition.parameters)} arguments, received {len(args)}')
            bindings = dict(zip(('$' + parameter for parameter in definition.parameters), args))
            return self.evaluate_function_expression(definition.expression, ctx, bindings, depth + 1, condition_paths=condition_paths)
        try: return apply_function(name, args[0] if args else None, args[1:], lookup_tables=self.lookup_scope(ctx))
        except (TypeError, ValueError, IndexError) as exc: raise RuntimeError(str(exc)) from exc

    @staticmethod
    def pending_step(name, ctx) -> bool:
        """True for a step of the running task that has no recorded output."""
        return name not in (ctx.get('activities') or {}) and any(
            item.id == name for item in getattr(ctx.get('_process'), 'activities', None) or ())

    @staticmethod
    def follow_path(current, parts):
        """The value below `current`, or '' when there is none. Like DataCompose, a field
        whose own name holds dots (PID-5.1 of an HL7 message) is found as well."""
        for index, part in enumerate(parts):
            if isinstance(current, dict):
                if index + 1 < len(parts) and (name := '.'.join(parts[index:])) in current: return current[name]
                current = current.get(part, '')
            elif isinstance(current, list) and part.isdigit() and int(part) < len(current): current = current[int(part)]
            else: return ''
        return current

    def resolve(self, value, ctx, *, strip_quotes=True, secret_names=True):
        if isinstance(value, str) and not ctx.get('_mappingFocus'):
            frames = activity_group_focus(ctx)
            if frames:
                focused, item = resolve_loop_focus(value.strip(), frames)
                if focused: return item
        if ctx.get('_mappingFocus') and isinstance(value, str):
            focused, item = resolve_loop_focus(value.strip(), ctx.get('_mappingFocus', ()))
            if focused: return item
            if reference := re.fullmatch(r'\$\{([^}]+)\}', value.strip()):
                scoped, item = self.scoped_mapping_reference(reference[1], ctx)
                if scoped: return item
                if '[' in reference[1]:
                    return self.input_mapping_source(value, ctx)[1]
        if isinstance(value, str) and value.startswith('${attributes') and value.endswith('}'):
            path = value[2:-1]
            if path == 'attributes' or path.startswith('attributes.'):
                current = ctx.get('attributes', {})
                for part in path.split('.')[1:]: current = current.get(part, '') if isinstance(current, dict) else ''
                return current
        if isinstance(value, dict):
            def child(key, item):
                if key in ('openApiDocument','openApiReferenceDocuments') and not (isinstance(item,str) and re.fullmatch(r'\$\{[^}]+\}',item)):
                    return copy.deepcopy(item)
                name = str(key)
                if not secret_names:
                    return self.resolve(item, ctx, strip_quotes=strip_quotes, secret_names=False)
                if _EXPRESSION_CONTAINERS.search(name):
                    # Header/parameter names are user data, not setting names.
                    return self.resolve(item, ctx, strip_quotes=strip_quotes, secret_names=False)
                return self.resolve(item, ctx, strip_quotes=strip_quotes and not _SECRET_CONFIG_KEY.search(name))
            return {key: child(key, item) for key, item in value.items()}
        if isinstance(value, list): return [self.resolve(item, ctx, strip_quotes=strip_quotes, secret_names=secret_names) for item in value]
        if isinstance(value, str) and value.startswith('__mina_constant__:'):
            try: return json.loads(value.split(':', 1)[1])
            except (TypeError, ValueError, json.JSONDecodeError): return value
        if value == '${last}': return ctx['last']
        if value == '${input}': return ctx['input']
        if value == '${properties}': return ctx['properties']
        if value == '${vars}': return ctx['vars']
        if isinstance(value, str) and value.startswith(('${connections.', '${properties.')) and re.fullmatch(r'\$\{[^{}]+\}', value):
            filled = fill_properties(value, ctx.get('properties'))
            if filled is not value: return self._property_file(filled, ctx)
        if isinstance(value, str) and value.startswith('${') and value.endswith('}'):
            if '[' in value and re.search(r'\[(?:-?\d+|\*)\]', value):
                exists, selected = self.input_mapping_source(value, ctx, omit_missing=True)
                return selected if exists else ''
            path = value[2:-1].split('.')
            if path[0] in ('input', 'last', 'vars', 'activities', 'tasks', 'context'):
                return self.follow_path(ctx.get(path[0], {}), path[1:])
            # Activity IDs are normalized display names, so mappings expose a
            # direct, readable output path: ${IDoc-Parser.SAPIDoc...}.
            record = ctx.get('activities', {}).get(path[0])
            if isinstance(record, dict):
                return self.follow_path(record.get('output', ''), path[1:])
            # A step that did not run on this branch has no output yet: empty, like
            # ${activities.X.output...}, never the reference text itself.
            if self.pending_step(path[0], ctx): return ''
        if isinstance(value, str) and value.startswith(PROJECT_FILE) and ctx.get('project') is not None:
            return resolve_file(str(fill_properties(value, ctx.get('properties'))), ctx['project'])
        if isinstance(value, str) and re.fullmatch(r'[\w:-]+\(.*\)', value.strip(), re.S):
            return self.evaluate_function_expression(value, ctx)
        if isinstance(value, str) and ('${properties.' in value or '${connections.' in value):
            filled = fill_properties(value, ctx.get('properties'))
            return self._property_file(filled, ctx) if value.startswith('${') else filled
        # Secret-like settings (passwords, tokens, keys) are used verbatim: a
        # password that starts and ends with a quote must not be unquoted or
        # have its backslash escapes interpreted.
        if strip_quotes and isinstance(value, str) and len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            try: return quoted_literal(value)
            except (SyntaxError, ValueError): return value[1:-1]
        return value

    @staticmethod
    def _property_file(value, ctx):
        """An environment property can name a project file, for example another certificate for each environment."""
        if isinstance(value, str) and value.startswith(PROJECT_FILE) and ctx.get('project') is not None:
            return resolve_file(value, ctx['project'])
        return value

    def condition(self, expression, ctx):
        return evaluate_condition(expression, lambda text: self.evaluate_function_expression(text, ctx, condition_paths=True))

    def jdbc(self, cfg, ctx):
        resource = ctx['resources'].get(cfg.get('resourceId'))
        if not resource: raise RuntimeError('JDBC activity requires a valid shared JDBC resource')
        rcfg, operation = self.resolve(resource.config, ctx), cfg.get('operation', 'query')
        if rcfg.get('driver', 'sqlite') != 'sqlite':
            raise RuntimeError(f"Driver {rcfg.get('driver')} requires its optional Python database adapter")
        conn = sqlite3.connect(self.resolve(rcfg.get('url', 'integration.db'), ctx)); conn.row_factory = sqlite3.Row
        try:
            parameters = {name: self.resolve(expression, ctx) for name, expression in cfg.get('parameters', {}).items()}
            sql = self.resolve(cfg.get('sql', ''), ctx)
            if operation == 'truncate':
                if sql.strip().lower().startswith('truncate '): sql = 'DELETE FROM ' + sql.strip().split()[-1]
            if operation == 'call': raise RuntimeError('Stored procedures are not supported by SQLite; select a server JDBC driver')
            cursor = conn.execute(sql, parameters)
            if operation in ('query', 'dynamic') and cursor.description:
                return {'rows': [dict(row) for row in cursor.fetchall()], 'rowCount': cursor.rowcount}
            conn.commit(); return {'rowCount': cursor.rowcount, 'lastInsertId': cursor.lastrowid}
        finally: conn.close()

    @staticmethod
    def read_excel(cfg: dict) -> dict:
        from .excel_activity import read_excel
        return read_excel(cfg)

    def ftp(self, cfg, ctx, *, cancel=None):
        from .transfer import transfer
        return transfer('ftp', cfg.get('operation'), cfg, ctx.get('last'),cancel=cancel)

    def sftp(self, cfg, ctx, *, cancel=None):
        from .transfer import transfer
        return transfer('sftp', cfg.get('operation'), cfg, ctx.get('last'),cancel=cancel)


    async def java_worker(self, cfg, payload):
        from .java_activity import java_invoke
        return await java_invoke(cfg, payload)

    async def python_worker(self, cfg, payload):
        import inspect
        def stopped(exc, fault_type):
            # Only the step fails. Left alone, sys.exit() would end the whole application.
            code = '' if exc.code is None else str(exc.code)
            return RuntimeFault(f'The Python code called sys.exit({code}). Return a value or raise an exception instead.',
                                fault_type=fault_type, cause='SystemExit')
        def invoke():
            try: function, module_name, function_name = load()
            except MinaFault: raise
            except SystemExit as exc: raise stopped(exc, 'PYTHON_IMPORT') from exc
            except Exception as exc: raise RuntimeFault(str(exc), fault_type='PYTHON_IMPORT', cause=type(exc).__name__) from exc
            def own(value):
                # The code may change its arguments. Other steps and parallel items still use the originals.
                try: return snapshot_value(value)
                except Exception: return value  # an object that cannot be copied
            parameters = own(cfg.get('parameters'))
            try:
                if isinstance(parameters, list): result = function(*parameters)
                elif isinstance(parameters, dict): result = function(**parameters)
                else: result = function(own(cfg.get('payload', payload)))
                if inspect.iscoroutine(result): result = asyncio.run(result)  # an "async def" function
                if inspect.isgenerator(result) or inspect.isasyncgen(result):
                    raise TypeError(f'{function_name} uses "yield", so it returns no value that a flow can use; return a list instead')
            except MinaFault: raise
            except SystemExit as exc: raise stopped(exc, 'PYTHON_INVOCATION') from exc
            except Exception as exc: raise MinaFault(str(exc) or type(exc).__name__, fault_type='PYTHON_INVOCATION', cause=type(exc).__name__) from exc
            return {'result': result, 'module': module_name, 'function': function_name}
        def load():
            function_name = str(cfg.get('function') or '').strip()
            if not function_name: raise RuntimeFault('Python Invoke requires a function name', fault_type='PYTHON_IMPORT')
            path_text = str(cfg.get('artifactPath') or '').strip()
            source, artifact = str(cfg.get('sourceCode') or ''), Path(path_text).expanduser()
            module_name = str(cfg.get('moduleName') or (artifact.stem if path_text else '') or 'mina_inline')
            # Honour the selected Source mode; inline source left behind after
            # switching to a file/package must not shadow the artifact.
            if source and (str(cfg.get('mode') or '') != 'Python file / package' or not path_text):
                namespace = {'__name__': module_name}; exec(compile(source, f'<{module_name}>', 'exec'), namespace); function = namespace.get(function_name)
            elif artifact.suffix.lower() == '.py' and artifact.exists():
                spec = importlib.util.spec_from_file_location(module_name, artifact)
                if not spec or not spec.loader: raise RuntimeError(f'Cannot load Python module {artifact}')
                module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module); function = getattr(module, function_name, None)
            elif path_text and artifact.exists():
                sys.path.insert(0, str(artifact));
                try: module = __import__(module_name, fromlist=[function_name]); function = getattr(module, function_name, None)
                finally: sys.path.pop(0)
            else: raise RuntimeError('Python Invoke requires an existing .py/package artifact or inline source')
            if not callable(function): raise RuntimeError(f'Python function {module_name}.{function_name} was not found')
            return function, module_name, function_name
        timeout = float(cfg.get('timeout') or 60)
        from .thread_stop import StoppableCall
        # The timeout belongs to the function: while all worker threads are busy the call waits for one,
        # and counting that time failed functions that need only a moment.
        loop, begun = asyncio.get_running_loop(), asyncio.Event()
        call = StoppableCall(invoke, on_start=lambda: loop.call_soon_threadsafe(begun.set))
        work, start = asyncio.ensure_future(asyncio.to_thread(call)), asyncio.ensure_future(begun.wait())
        try:
            await asyncio.wait({work, start}, return_when=asyncio.FIRST_COMPLETED)
            return await asyncio.wait_for(work, timeout=timeout)
        except asyncio.CancelledError:
            call.stop()  # the job was stopped: do not leave its code running
            work.cancel()
            raise
        except asyncio.TimeoutError as exc:
            call.stop()
            raise RuntimeFault(f'Python function exceeded its {timeout:g} second timeout', fault_type='PYTHON_INVOCATION') from exc
        finally: start.cancel()
