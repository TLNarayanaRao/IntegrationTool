from __future__ import annotations
import ast, asyncio, copy, hashlib, importlib.util, json, logging, math, os, re, shlex, sqlite3, sys, threading, traceback, uuid
from datetime import datetime, timezone
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from weakref import WeakValueDictionary
from time import perf_counter
from concurrent.futures import ThreadPoolExecutor, Future as ConcurrentFuture
from .models import Activity, GroupDefinition, ProcessDefinition, Project, RunResult, Transition, find_subtask, transport_placeholder_message
from .group_execution import MULTI_ROUTE_GROUPS, ROUTED_GROUPS, iteration_items, partition_routes, scope_fault_action, scope_variables
from .flow_intake import next_cron_time
from .mapper import INPUT_OCCURRENCES, activity_group_focus, activity_occurrence_rules, _function_arguments, _relative_path, apply_function, evaluate_condition, get_path, has_linked_xsd, mapping_collection_path, mapping_group_identity, mapping_group_source, mapping_loop_bindings, mapping_source_parent, order_mapping_iterations, resolve_loop_focus, execute_async as execute_mapping_async
from .script_transform import ScriptTransformError
from .transform_engine import execute_activity_async as execute_transform_activity
from .sap import sap_adapter
from .snowflake import snowflake_adapter
from .jdbc import jdbc_adapter
from .amqp import amqp_adapter, receive_message as receive_amqp_message
from .java_bridge import JavaBridgeError, execute_jms, close_jms_senders, start_jms_listener, settle_jms_delivery
from .mapping_literals import mapped_boundary, merge_mapped_input, parse_literal
from .runtime_lookups import snapshot as lookup_snapshot
from .mapper import LookupIndex, active_mapping_rules
from .xml_names import translate_xml_order
from .retry_policy import ActivityCircuits, CircuitPlan, RetryPlan, outbound_activity, payload_text, resolve_advanced_settings
from .http_transport import request as http_request, merged as merge_http_config
from .message_state import operate as mediation_operation
from .observability import inject_messaging, instrument, messaging_carrier, trace_fields
from .google_pubsub import create_client as create_pubsub_client, project_id as pubsub_project_id, publisher_batch_delay
from .time_utils import log_timestamp
from .data_formats import DataFormats
from .faults import MinaFault, configured_fault
from .flow_graph import parallel_plan, execute_parallel
from .variable_state import SharedVariables, access_task_variable, declared_task_variables, initial_task_variables, shadowed_task_variables

class RuntimeErrorWithLogs(Exception): pass
_NO_EVENT_OUTPUT = object()

class WorkflowRuntime(DataFormats):
    def __init__(self):
        self.activity_circuits = ActivityCircuits()
        self.messages: dict[str, list[dict]] = {}
        self.acknowledgements: dict[str, dict] = {}
        self.shared_variables = SharedVariables()
        self.group_locks: dict[str, asyncio.Lock] = {}
        self.background_groups: WeakValueDictionary[tuple, asyncio.Semaphore] = WeakValueDictionary()
        self._publisher_lock = threading.Lock()
        self._publishers: dict[str, object] = {}
        self._publisher_operation_locks: dict[str, threading.Lock] = {}
        self._initialized_transactional_publishers: set[str] = set()
        self._kafka_executor = None
        self._pubsub_executor = None
        self._jms_executor = None
        self._jms_receivers_used = False
        self._jms_delivery_listeners = {}
        self._jms_receive_locks = WeakValueDictionary()
        self._jms_requests = {}
        self._jms_waiters = {}
        self._jms_scope_id = uuid.uuid4().hex
        self._active_activity: dict[str, dict] = {}
        self._active_execution: dict[str, dict] = {}
        self.on_detached_result = None
        self._detached_runs: set[asyncio.Task] = set()

    def active_activities(self, project_id: str) -> list[dict]:
        return [dict(activity) for activity in self._active_activity.values() if activity['projectId'] == project_id]

    def execution_snapshot(self, project_id: str, task_id: str | None = None) -> dict | None:
        executions = [value for value in self._active_execution.values()
                      if value['projectId'] == project_id and (task_id is None or value['taskId'] == task_id)]
        if not executions: return None
        logs = [dict(entry) for execution in executions for entry in list(execution['logs'])[-1000:]]
        logs.sort(key=lambda entry: str(entry.get('time') or ''))
        return {'status':'running', 'logs':logs[-1000:],
                'activityOutputs':dict(executions[0]['activities']), 'taskOutputs':dict(executions[0]['tasks'])}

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
            close_jms_senders(self.jms_application_scope(project_id), force=True)
        self.close_jms_delivery_listeners(project_id)

    def close_jms_delivery_listeners(self, project_id, debug_session_id=None):
        for key in [key for key in tuple(self._jms_delivery_listeners) if key[0] == project_id and
                    (debug_session_id is None or key[1] == debug_session_id)]:
            if listener := self._jms_delivery_listeners.pop(key, None):
                listener.close()

    @staticmethod
    def _publisher_key(kind: str, config: dict) -> str:
        fingerprint = hashlib.sha256(json.dumps(config, sort_keys=True, default=str).encode()).hexdigest()
        return f'{kind}:{fingerprint}'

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

    def _publisher_operation_lock(self, kind: str, config: dict) -> tuple[str, threading.Lock]:
        key = self._publisher_key(kind, config)
        with self._publisher_lock:
            # Fixed stripes also serialize one-shot dynamic producers without
            # retaining every configuration fingerprint for the runtime lifetime.
            stripe = str(int(key.rsplit(':', 1)[1], 16) % 64)
            return key, self._publisher_operation_locks.setdefault(stripe, threading.Lock())

    def close_publishers(self):
        for listener in self._jms_delivery_listeners.values():
            listener.close()
        self._jms_delivery_listeners.clear()
        # Capability-pruned exports without JMS must not import its native bridge.
        if self._jms_executor is not None or self._jms_receivers_used:
            try: close_jms_senders(force=True)
            except Exception: pass  # Still release the independently owned clients.
        with self._publisher_lock:
            executor, self._kafka_executor = self._kafka_executor, None
            pubsub_executor, self._pubsub_executor = self._pubsub_executor, None
            jms_executor, self._jms_executor = self._jms_executor, None
        if executor is not None:
            executor.shutdown(wait=True, cancel_futures=True)
        if pubsub_executor is not None:
            pubsub_executor.shutdown(wait=True, cancel_futures=True)
        if jms_executor is not None:
            jms_executor.shutdown(wait=True, cancel_futures=True)
        with self._publisher_lock:
            clients = list(self._publishers.items())
            self._publishers.clear()
            self._publisher_operation_locks.clear()
            self._initialized_transactional_publishers.clear()
        for key, client in clients:
            try:
                if key.startswith('kafka:'): client.flush(3)
                else:
                    try: client.stop()
                    finally: client.transport.close()
            except Exception: pass

    async def _publish_kafka_isolated(self, publish):
        # Receivers/JCo/JDBC may occupy the default asyncio executor for seconds.
        # Keep short Kafka enqueue operations off that shared blocking-I/O queue.
        with self._publisher_lock:
            if self._kafka_executor is None:
                self._kafka_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix='mina-kafka')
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
                self._jms_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix='mina-jms-send')
            future = self._jms_executor.submit(publish)
        return await asyncio.wrap_future(future)

    def register_acknowledgement(self, technology: str, message_id: str, callback=None, release=None) -> str:
        ack_id = f'{technology}:{message_id}:{uuid.uuid4()}'
        self.acknowledgements[ack_id] = {'technology': technology, 'messageId': message_id, 'callback': callback,
                                        'release': release, 'created': log_timestamp()}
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

    async def release_delivery_scope(self, scope):
        await self.release_unconfirmed({'ackIds': tuple(scope)})

    async def release_unconfirmed(self, delivery):
        handles = self.acknowledgement_handles(delivery)
        for handle in handles:
            pending = self.take_acknowledgement(handle)
            if pending and pending.get('release'):
                try:
                    result = pending['release']()
                    if asyncio.iscoroutine(result):
                        await result
                except Exception:
                    logging.getLogger(__name__).exception('Could not release an unconfirmed delivery')

    async def confirm_messages(self, handles) -> dict:
        handles = handles if isinstance(handles, list) else [handles]
        confirmed, technologies = [], []
        for handle in [item for item in handles if item]:
            pending = self.take_acknowledgement(handle)
            if not pending: raise RuntimeError(f'Acknowledgement handle {handle!r} was not found or was already confirmed')
            callback = pending.get('callback')
            if callback:
                result = callback()
                if asyncio.iscoroutine(result): await result
            confirmed.append(str(handle)); technologies.append(pending['technology'])
        return {'confirmed': True, 'count': len(confirmed), 'ackIds': confirmed, 'technologies': sorted(set(technologies))}

    def compile_groups(self, process: ProcessDefinition) -> dict[str, dict]:
        """Compile persisted group containers into executable graph boundaries."""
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
                raise MinaFault(f'Group {group.name} requires a boolean condition', fault_type='GROUP_VALIDATION')
            if group.type in ('iterate', 'for_each', 'parallel_for_each') and config.get('source') in (None, '') and config.get('collection') in (None, '') and not (group.type == 'for_each' and config.get('start') is not None and config.get('end') is not None):
                raise MinaFault(f'Group {group.name} requires a collection expression', fault_type='GROUP_VALIDATION')
            if group.type == 'repeat' and not str(config.get('condition') or '').strip() and config.get('count') is None and config.get('iterations') is None:
                raise MinaFault(f'Group {group.name} requires a Repeat Until True condition', fault_type='GROUP_VALIDATION')
            if group.type == 'repeat_on_error' and not (str(config.get('stopCondition') or '').strip() or config.get('resetOnRetry') is True):
                raise MinaFault(f'Group {group.name} requires a Repeat-on-Error stop condition', fault_type='GROUP_VALIDATION')
            if group.type in ('scope', 'none', 'transaction_jdbc'):
                try: scope_variables(config)
                except ValueError as exc: raise MinaFault(f'{group.name}: {exc}', fault_type='GROUP_VALIDATION') from exc
                handlers = config.get('faultHandlers', [])
                if not isinstance(handlers, list) or any(not isinstance(handler, dict) or handler.get('action') not in ('continue', 'propagate')
                    or not isinstance(handler.get('types', []), list) or any(not isinstance(value, str) for value in handler.get('types', []))
                    for handler in handlers):
                    raise MinaFault(f'{group.name} has invalid scope fault handlers', fault_type='GROUP_VALIDATION')
            members = descendants(group.id)
            if not members: raise MinaFault(f'Group {group.name} is empty', fault_type='GROUP_VALIDATION')
            internal_incoming = {edge.target for edge in process.transitions if edge.source in members and edge.target in members}
            entry_edges = [edge for edge in process.transitions if edge.source not in members and edge.target in members]
            external_entries = {edge.target for edge in entry_edges}
            entries = external_entries or (members - internal_incoming)
            exit_edges = [edge for edge in process.transitions if edge.source in members and edge.target not in members]
            for source_id in members:
                fanout = [edge for edge in process.transitions if edge.source == source_id and edge.target in members and edge.type == 'success']
                if len(fanout) > 1 and group.type not in ROUTED_GROUPS | {'pick_first'}:
                    targets = {edge.target for edge in fanout}
                    if not any(candidate.type in MULTI_ROUTE_GROUPS | {'pick_first'} and candidate.id != group.id
                               and targets <= descendants(candidate.id) <= members for candidate in process.groups):
                        raise MinaFault(f'Group {group.name} contains an unscoped parallel fan-out; use a routing group', fault_type='GROUP_UNSUPPORTED')
            exit_sources = {edge.source for edge in exit_edges}
            terminal = {activity.id for activity in process.activities if activity.id in members and not any(edge.source == activity.id and edge.target in members for edge in process.transitions)}
            exits = exit_sources or terminal
            if group.type in ('scope', 'none', 'transaction_jdbc') and any(handler['action'] == 'continue' for handler in config.get('faultHandlers', [])):
                if len(exit_edges) != 1 or exit_edges[0].type != 'success':
                    raise MinaFault(f'{group.name}: a continuing fault handler needs one unconditional exit transition', fault_type='GROUP_VALIDATION')
            if len(entries) != 1 and group.type not in MULTI_ROUTE_GROUPS | {'pick_first'}:
                raise MinaFault(f'Group {group.name} must have exactly one entry activity; found {len(entries)}', fault_type='GROUP_VALIDATION')
            if len(exits) != 1 and group.type not in MULTI_ROUTE_GROUPS | {'pick_first'}:
                raise MinaFault(f'Group {group.name} must have exactly one exit activity; found {len(exits)}', fault_type='GROUP_VALIDATION')
            plans[group.id] = {'group': group, 'members': members, 'entries': entries, 'entry': next(iter(entries)) if entries else None, 'exits': exits, 'exit': next(iter(exits)) if exits else None, 'exitEdges': exit_edges}
            if group.type in ROUTED_GROUPS:
                if any(activity.type == 'http_response' and activity.id in members for activity in process.activities):
                    raise MinaFault(f'{group.name}: send the HTTP response after the routes join', fault_type='GROUP_VALIDATION')
                if group.type == 'async' and group.parent_group_id:
                    raise MinaFault(f'{group.name}: a background group must be top-level', fault_type='GROUP_VALIDATION')
                parent_id = group.parent_group_id
                while parent_id:
                    parent = groups[parent_id]
                    if parent.type in ('transaction_jdbc', 'critical_section'):
                        raise MinaFault(f'{group.name}: routed groups cannot run inside a transaction or critical section', fault_type='GROUP_VALIDATION')
                    parent_id = parent.parent_group_id
                destinations = {edge.target for edge in exit_edges}
                if len(destinations) != 1 or any(edge.type != 'success' for edge in exit_edges):
                    raise MinaFault(f'{group.name}: routes need one common unconditional continuation outside the group', fault_type='GROUP_VALIDATION')
                route_entries = list(dict.fromkeys(edge.target for edge in entry_edges))
                if group.type in MULTI_ROUTE_GROUPS and (len(route_entries) < 2 or len({edge.source for edge in entry_edges}) != 1 or any(edge.type != 'success' for edge in entry_edges)):
                    raise MinaFault(f'{group.name}: connect at least two routes from one preceding activity using unconditional transitions', fault_type='GROUP_VALIDATION')
                try:
                    routes = partition_routes(route_entries or list(entries), members, process.transitions)
                    for _, route in routes:
                        if any((nested := descendants(child)) & route and not nested <= route for child in children[group.id]):
                            raise ValueError('Nested groups must stay within a single route')
                except ValueError as exc:
                    raise MinaFault(f'{group.name}: {exc}', fault_type='GROUP_VALIDATION') from exc
                if any(exit_sources.isdisjoint(route) for _, route in routes):
                    raise MinaFault(f'{group.name}: every route must connect to the continuation', fault_type='GROUP_VALIDATION')
                plans[group.id].update(routes=routes, continuation=destinations.pop())
        return plans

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

    async def _begin_group(self, plan: dict, ctx: dict) -> tuple[dict, bool]:
        # Keep condition expressions intact for the condition evaluator. Exact
        # value fields are resolved individually below.
        group, cfg = plan['group'], dict(plan['group'].config)
        state = {'id': group.id, 'iteration': 0, 'config': cfg, 'previousGroup': ctx['context'].get('group')}
        kind = group.type
        local_values = [(variable['name'], self.resolve(variable.get('value'), ctx)) for variable in scope_variables(cfg)] if kind in ('scope', 'none', 'transaction_jdbc') else []
        should_run = True
        if kind in ('if', 'while'):
            expression = str(cfg.get('condition') or '')
            if not expression: raise MinaFault(f'{group.name} requires a condition', fault_type='GROUP_VALIDATION')
            if kind == 'while':
                self._set_group_variable(state, ctx, str(cfg.get('indexVariable') or 'index'), 1)
                self._set_group_variable(state, ctx, 'currentIndex', 1)
                self._publish_group_context(state, group, ctx)
            try:
                should_run = self.condition(expression, ctx)
            except Exception:
                if kind == 'while':
                    await self._finish_group(state, plan, ctx, False)
                raise
        elif kind in ('for_each', 'iterate'):
            source_value = cfg.get('collection', cfg.get('source'))
            if kind == 'for_each' and source_value in (None, ''):
                start, end, increment = (int(self.resolve(1 if cfg.get(key) is None else cfg[key], ctx)) for key in ('start', 'end', 'increment'))
                if increment == 0: raise MinaFault(f'{group.name} increment cannot be zero', fault_type='GROUP_VALIDATION')
                source = range(start, end + (1 if increment > 0 else -1), increment)
            else:
                source = self.resolve(source_value if source_value is not None else [], ctx)
            try: items = iteration_items(source, self.resolve(cfg.get('batchSize', 1), ctx),
                                         require_array=cfg.get('requireArray') is True)
            except (TypeError, ValueError, OverflowError) as exc: raise MinaFault(f'{group.name}: {exc}', fault_type='GROUP_VALIDATION') from exc
            if self.as_bool(cfg.get('preservePayload', False)): state['entryPayload'] = copy.deepcopy(ctx['last'])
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
                if accumulator in declared_task_variables(ctx.get('_process')) or accumulator in shadowed_task_variables(ctx):
                    self._set_group_variable(state, ctx, accumulator, state['accumulatedOutput'])
                else:
                    ctx['vars'][accumulator] = state['accumulatedOutput']
        elif kind == 'repeat':
            state['count'] = max(0, int(self.resolve(cfg.get('count', cfg.get('iterations', 1)), ctx) or 0)); should_run = True if cfg.get('condition') else state['count'] > 0
            self._set_group_variable(state, ctx, str(cfg.get('indexVariable') or 'index'), 1)
            self._set_group_variable(state, ctx, 'currentIndex', 1)
        elif kind == 'repeat_on_error':
            if cfg.get('resetOnRetry') is True:
                state['retryInput'], state['retryVars'] = copy.deepcopy((ctx['last'], ctx['vars']))
            state['retriesRemaining'] = max(0, int(self.resolve(cfg.get('retryCount', cfg.get('retries', 3)), ctx) or 0))
            self._set_group_variable(state, ctx, str(cfg.get('indexVariable') or 'index'), 1)
            self._set_group_variable(state, ctx, 'currentIndex', 1)
        elif kind == 'critical_section':
            lock_name = str(self.resolve(cfg.get('lockName'), ctx) or f'{ctx.get("_process").id}:{group.id}')
            lock = self.group_locks.setdefault(lock_name, asyncio.Lock())
            await lock.acquire(); state['lock'] = lock; state['lockName'] = lock_name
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
            state['connection'] = await asyncio.to_thread(jdbc_adapter.connect, connection_config)
            ctx.setdefault('jdbcTransactions', {})[resource_id] = state['connection']
        for name, value in local_values:
            self._set_group_variable(state, ctx, name, value)
        self._publish_group_context(state, group, ctx, state.get('items', [None])[0] if state.get('items') else None)
        self.log(ctx['logs'], 'DEBUG', f'Group entered: {group.name}', kind='group', groupId=group.id, groupType=group.type, iteration=0)
        return state, should_run

    async def _finish_group(self, state: dict, plan: dict, ctx: dict, success: bool) -> None:
        if plan['group'].type == 'transaction_jdbc':
            connection = state.get('connection')
            if connection:
                try: await asyncio.to_thread(connection.commit if success else connection.rollback)
                finally: await asyncio.to_thread(connection.close)
            ctx.setdefault('jdbcTransactions', {}).pop(state.get('resourceId'), None)
        if plan['group'].type == 'critical_section' and state.get('lock') and state['lock'].locked(): state['lock'].release()
        self._restore_group_variables(state, ctx)
        ctx.get('_iterationFocus', {}).pop(plan['group'].id, None)
        if state.get('previousGroup') is None: ctx['context'].pop('group', None)
        else: ctx['context']['group'] = state['previousGroup']
        self.log(ctx['logs'], 'DEBUG', f'Group {"completed" if success else "failed"}: {plan["group"].name}', kind='group', groupId=plan['group'].id, groupType=plan['group'].type, iteration=state.get('iteration', 0))

    async def enter_group_boundaries(self, activity_id: str, ctx: dict, plans: dict[str, dict]) -> str | list[Transition] | None:
        active = {state['id'] for state in ctx.setdefault('groupStack', [])}
        candidates = [plan for plan in plans.values() if activity_id in plan.get('entries', {plan.get('entry')}) and plan['group'].id not in active]
        candidates.sort(key=lambda plan: len(self._group_ancestors(plan['group'], plans)))
        for plan in candidates:
            if plan['group'].parent_group_id and plan['group'].parent_group_id not in {state['id'] for state in ctx['groupStack']}: continue
            if plan['group'].type in ROUTED_GROUPS:
                await self._execute_group_routes(plan, ctx, plans)
                source = next((plans[state['id']]['exit'] for state in reversed(ctx['groupStack'])
                    if plans[state['id']]['exit'] in plan['exits']), plan['exit'])
                return await self.leave_group_boundaries(source, plan['continuation'], ctx, plans)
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
                    return eligible
                return target
        return activity_id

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
            route_processes.append((entry, process.model_copy(update={
                'activities': [activity for activity in process.activities if activity.id in members],
                'transitions': [edge for edge in process.transitions if edge.source in members and edge.target in members],
                'groups': nested,
            })))
        snapshot = copy.deepcopy({key: ctx[key] for key in ('input', 'last', 'vars', 'context', 'activities', 'tasks')})
        snapshot['_shadowedTaskVariables'] = shadowed_task_variables(ctx)
        resources, properties, project = ctx['resources'], ctx['properties'], ctx.get('project')
        logs = None if kind == 'async' else ctx['logs']
        timeout = float(self.resolve(cfg.get('routeTimeoutSeconds', 0), ctx))
        if not math.isfinite(timeout) or timeout < 0:
            raise MinaFault(f'{group.name}: route timeout must be finite and nonnegative', fault_type='GROUP_VALIDATION')

        async def run_route(entry, body, payload, index, item=False):
            branch = {**snapshot, '_lookupOverrides': ctx.get('_lookupOverrides'), 'vars': {**snapshot['vars']}, '_jobVariables': ctx.get('_jobVariables'),
                      '_applicationVariables': ctx.get('_applicationVariables'), '_variableEnvironment': ctx.get('_variableEnvironment')}
            branch['_iterationFocus'] = dict(ctx.get('_iterationFocus', {}))
            if item:
                elements = {'currentElement': payload, 'currentIndex': index + 1,
                            str(cfg.get('currentElementName') or 'currentElement'): payload,
                            str(cfg.get('indexVariable') or 'index'): index + 1}
                branch['vars'].update(elements)
                branch['_shadowedTaskVariables'] = snapshot['_shadowedTaskVariables'].union(elements)
                branch['_iterationFocus'][group.id] = (payload, None, None, index + 1, None)
            branch['context'] = {**snapshot['context'], 'group': {'id': group.id, 'name': group.name, 'type': kind, 'iteration': index + 1}}
            output = {}
            execution = self.run(body, copy.deepcopy(payload), resources=resources, properties=properties,
                entry_activity_id=entry, project=project, branch_context=branch,
                execution_state=copy.deepcopy({key: snapshot[key] for key in ('activities', 'tasks')}), branch_output=output,
                capture_branch_variables=kind in MULTI_ROUTE_GROUPS,
                delivery_scope=None if kind == 'async' else ctx.get('_deliveryScope'))
            try:
                result = await asyncio.wait_for(execution, timeout=timeout) if timeout else await execution
            except TimeoutError:
                return {'route': index + 1, 'error': 'Route timed out'}, None
            if logs is not None:
                logs.extend(result.logs)
            if result.status == 'completed':
                route = {'route': index + 1, 'output': output['last']}
                if 'vars' in output:
                    route['variables'] = output['vars']
                return route, result
            fault = result.task_outputs.get(process.id, {}).get('error') or {'message': 'Route failed'}
            return {'route': index + 1, 'error': fault}, result

        concurrency = int(self.resolve(cfg.get('maxConcurrency', 4), ctx))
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
                        logging.getLogger(__name__).warning('Background group %s failed: %s', group.id, route['error'])
                except Exception:
                    logging.getLogger(__name__).exception('Background group %s failed', group.id)
            detached = asyncio.create_task(background())
            self._detached_runs.add(detached)
            def finished(task):
                limiter.release()
                self._detached_runs.discard(task)
            detached.add_done_callback(finished)
            self.log(ctx['logs'], 'INFO', f'Background group scheduled: {group.name}', kind='group', groupId=group.id)
            return

        if kind == 'parallel_for_each':
            source = self.resolve(cfg.get('collection', cfg.get('source')), ctx)
            items = iteration_items(source, self.resolve(cfg.get('batchSize', 1), ctx))
            limit = int(self.resolve(cfg.get('maxIterations', 10000), ctx))
            if limit < 1 or len(items) > limit:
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

            async def worker():
                for index, (entry, body, payload) in remaining:
                    results[index], _ = await run_route(entry, body, payload, index, item=kind == 'parallel_for_each')
            async with asyncio.TaskGroup() as tasks:
                for _ in range(min(concurrency, len(work))):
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

    async def leave_group_for_transitions(self, source_id, edges, ctx, plans, success=True):
        if len(edges) > 1:
            for state in ctx.get('groupStack', ()):
                members = plans[state['id']]['members']
                if len({edge.target in members for edge in edges}) > 1:
                    group = plans[state['id']]['group']
                    raise MinaFault(f'{group.name}: parallel transitions cannot both stay inside and exit the group',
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
                    repeat = self.condition(str(cfg.get('condition') or ''), ctx)
                elif group.type == 'repeat': repeat = (not self.condition(str(cfg.get('condition')), ctx)) if cfg.get('condition') else state['iteration'] + 1 < state['count']
                elif group.type in ('for_each', 'iterate'):
                    repeat = state['iteration'] + 1 < len(state['items'])
                if repeat:
                    state['iteration'] += 1
                    if group.type in ('for_each', 'iterate'):
                        current_element = state['items'][state['iteration']]
                        self._set_group_variable(state, ctx, state.get('currentElementName') or str(cfg.get('itemVariable') or 'currentElement'), current_element)
                        self._set_group_variable(state, ctx, 'currentElement', current_element)
                    if group.type in ('for_each', 'iterate', 'repeat'):
                        self._set_group_variable(state, ctx, str(cfg.get('indexVariable') or 'index'), state['iteration'] + 1)
                        self._set_group_variable(state, ctx, 'currentIndex', state['iteration'] + 1)
                    maximum = max(1, int(self.resolve(cfg.get('maxIterations', 10000), ctx) or 10000))
                    if state['iteration'] >= maximum: raise MinaFault(f'{group.name} exceeded maxIterations={maximum}', fault_type='GROUP_ITERATION_LIMIT')
                    for activity in plan['members']:
                        self.forget_activity_output(activity, ctx)
                    self._publish_group_context(state, group, ctx, state['items'][state['iteration']] if group.type in ('for_each', 'iterate') else None)
                    self.log(ctx['logs'], 'DEBUG', f'Group iteration: {group.name} #{state["iteration"] + 1}', kind='group', groupId=group.id, groupType=group.type, iteration=state['iteration'])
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
                if not condition or not self.condition(str(condition), ctx):
                    return await self._retry_group(state, plan, ctx, fault)
            handler = scope_fault_action(cfg, fault) if kind in ('scope', 'none', 'transaction_jdbc') else None
            if handler and handler['action'] == 'continue':
                ctx['last'] = self.resolve(handler['value'], ctx) if handler.get('value') not in (None, '') else fault
                await self._finish_group(state, plan, ctx, True); stack.pop()
                self.log(ctx['logs'], 'WARN', f'Group handled {fault["type"]}: {plan["group"].name}', kind='group', groupId=state['id'])
                return await self.leave_group_boundaries(plan['exit'], plan['exitEdges'][0].target, ctx, plans)
            stack.pop()
            await self._finish_group(state, plan, ctx, False)
        return None

    async def _retry_group(self, state: dict, plan: dict, ctx: dict, fault: dict) -> str:
        state['retriesRemaining'] -= 1
        state['iteration'] += 1
        if 'retryVars' in state:
            ctx['last'], values = copy.deepcopy((state['retryInput'], state['retryVars']))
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
        delay = float(self.resolve(state['config'].get('retryIntervalSeconds', state['config'].get('retryDelaySeconds', 0)), ctx) or 0)
        self.log(ctx['logs'], 'WARN', f'Group retry: {group.name}; {state["retriesRemaining"]} retries remain', kind='group', groupId=state['id'], iteration=state['iteration'])
        if delay: await asyncio.sleep(delay)
        return plan['entry']

    @instrument('mina.task', lambda self, process, *_args, **_kwargs: None if process.library_origin else {'mina.task.id': process.id},
                lambda self, process, initial, *_args, **kwargs: messaging_carrier(kwargs.get('event_output')))
    async def run(self, process: ProcessDefinition, initial: dict, resources=None, properties=None, entry_activity_id=None, project: Project | None=None, execution_state: dict | None=None, event_output: Any = _NO_EVENT_OUTPUT, transport: dict | None = None, jms_sender_scope: str | None = None, stop_activity_id=None, branch_context=None, branch_output=None, *, environment=None, debug_session_id=None, capture_branch_variables=False, execution_capture=None, delivery_scope=None, job_variables=None, application_variables=None, variable_environment=None, lookup_overrides=None) -> RunResult:
        run_id, logs = str(uuid.uuid4()), []
        protected = bool(getattr(process, 'library_origin', None))
        started = datetime.now(timezone.utc)
        if execution_capture is not None:
            execution_capture.update(run_id=run_id, started_at=log_timestamp(started), logs=logs)
        correlation_id = str(initial.get('correlationId') or initial.get('correlation_id') or run_id) if isinstance(initial, dict) else run_id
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
        execution_state = execution_state or {'activities': {}, 'tasks': {}}
        activity_outputs = execution_state.setdefault('activities', {})
        task_outputs = execution_state.setdefault('tasks', {})
        task_state = (self.begin_task_outputs(process, initial, activity_outputs, task_outputs)
                      if branch_context is None else task_outputs.setdefault(process.id, {'name': process.name, 'activities': {}}))
        context = {
            'input': initial, 'vars': {}, 'last': initial, 'resources': resources or {},
            'properties': properties or {}, 'project': project, 'runtime': self, 'logs': logs,
            'activities': activity_outputs, 'tasks': task_outputs,
            'context': {'taskId': process.id, 'activityId': '', 'environment': environment or getattr(project, 'active_environment', ''), 'correlationId': correlation_id, 'runId': run_id, 'executionId': run_id,
                        'jmsSenderScope': jms_sender_scope or self.jms_application_scope(project.id if project else process.id)},
            'transport': transport or {},
            '_process': process, 'groupStack': [], 'jdbcTransactions': {}, '_deliveryScope': delivery_scope,
            '_jobVariables': {} if job_variables is None else job_variables,
            '_applicationVariables': application_variables, '_variableEnvironment': variable_environment,
        }
        if debug_session_id:
            context['context']['debugSessionId'] = debug_session_id
        if branch_context is not None:
            context['input'] = copy.deepcopy(branch_context['input'])
            context['vars'] = copy.deepcopy(branch_context['vars'])
            context['context'].update(branch_context['context'])
            context['_shadowedTaskVariables'] = shadowed_task_variables(branch_context)
            context['_iterationFocus'] = dict(branch_context.get('_iterationFocus', {}))
        if project and not protected:
            self._active_execution[run_id] = {'projectId':project.id,'taskId':process.id,'logs':logs,'activities':activity_outputs,'tasks':task_outputs}
        self.log(logs, 'INFO', f'Job started: {process.name}', kind='lifecycle', correlationId=correlation_id, runId=run_id, startedAt=log_timestamp(started))
        def finish(status: str, output: dict) -> RunResult:
            self._active_execution.pop(run_id, None)
            if branch_output is not None:
                branch_output['last'] = context['last']
                if capture_branch_variables:
                    branch_output['vars'] = context['vars']
            ended = datetime.now(timezone.utc); duration = round((ended - started).total_seconds() * 1000, 3)
            self.log(logs, 'INFO' if status == 'completed' else 'ERROR', f'Job {status}: {process.name} in {duration:.3f} ms', kind='lifecycle', correlationId=correlation_id, runId=run_id, endedAt=log_timestamp(ended), durationMs=duration)
            for entry in logs:
                entry.setdefault('correlationId', correlation_id); entry.setdefault('runId', run_id)
            return RunResult(run_id=run_id, correlation_id=correlation_id, started_at=log_timestamp(started), ended_at=log_timestamp(ended), duration_ms=duration, status=status, output=output, logs=logs, activity_outputs=activity_outputs, task_outputs=task_outputs)
        activity_by_id = {a.id: a for a in process.activities}
        outgoing_by_source = {}
        for transition in process.transitions:
            outgoing_by_source.setdefault(transition.source, []).append(transition)
        if event_output is not _NO_EVENT_OUTPUT:
            entry = activity_by_id.get(entry_activity_id)
            self.track_delivery(delivery_scope, event_output, managed=bool(entry and entry.config.get('confirmOnSuccess')))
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
            self.log(logs, 'ERROR', str(exc)); return finish('failed', {})
        incoming = {t.target for t in process.transitions}
        starts = [activity_by_id[entry_activity_id]] if entry_activity_id in activity_by_id else ([a for a in process.activities if a.type == 'start'] or [a for a in process.activities if a.id not in incoming and a.type != 'catch'])
        if len(starts) != 1:
            if owns_deliveries:
                await self.release_delivery_scope(delivery_scope)
            self.log(logs, 'ERROR', 'Process must have exactly one Start activity')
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

            async def run_branch(target, stop, value):
                branch_value = {}
                result = await self.run(process, value, resources=resources, properties=properties,
                    entry_activity_id=target, project=project, execution_state=execution_state,
                    transport=transport, jms_sender_scope=context['context']['jmsSenderScope'],
                    stop_activity_id=stop, branch_context=context, branch_output=branch_value)
                logs.extend(result.logs)
                if result.status != 'completed':
                    raise RuntimeErrorWithLogs(f'Parallel branch {target} failed from {source.name}')
                return branch_value['last']

            for edge in edges:
                self.log(logs, 'DEBUG', f'Transition selected: {source.name} -> {activity_by_id[edge.target].name} ({edge.type})',
                    kind='trace', taskId=process.id, runtimeActivityId=source.id, targetActivityId=edge.target,
                    transitionId=edge.id, transitionType=edge.type, transitionLabel=edge.label, parallel=True)
            values = await execute_parallel(plan, run_branch, context['last'], stop_activity_id)
            if values:
                context['last'] = values[-1]
            join = plan['join']
            if join is not None:
                self.log(logs, 'DEBUG', f'Parallel branches joined before {activity_by_id[join].name}',
                    kind='parallel', taskId=process.id, targetActivityId=join)
            return join

        try:
            step_count = 0
            while True:
                if current.id == stop_activity_id: break
                step_count += 1
                if step_count > max(100000, len(process.activities) * 10000):
                    raise MinaFault('Execution step limit exceeded; check group loop conditions', fault_type='GROUP_ITERATION_LIMIT')
                boundary_error = None
                try: entered = await self.enter_group_boundaries(current.id, context, group_plans)
                except Exception as exc: entered, boundary_error = current.id, exc
                if entered is None: break
                if isinstance(entered, list):
                    join = await follow_parallel(entered)
                    if join is None:
                        break
                    current = activity_by_id[join]
                    continue
                if entered != current.id:
                    record_route(entered, 'group boundary')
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
                        'activityId': current.id, 'activityName': current.name, 'startedAt': log_timestamp(),
                    }
                try:
                    if boundary_error:
                        raise boundary_error
                    if triggered_event_pending:
                        context['last'] = event_output
                        activity_input = event_output
                        triggered_event_pending = False
                        self.log(logs, 'INFO', f'Event delivered: {process.name} / {current.name}', kind='event', taskId=process.id, runtimeActivityId=current.id, activityName=current.name, activityType=current.type, operation=operation)
                    else:
                        context['last'] = await self.execute_with_policy(current, context)
                    if current is starts[0] and current.config.get('confirmOnSuccess'):
                        self.track_delivery(delivery_scope, context['last'], managed=True)
                    self.record_activity_output(current, context['last'], context, activity_input)
                except Exception as exc:
                    self.forget_activity_output(current.id, context)
                    error = exc
                finally: self._active_activity.pop(run_id, None)
                activity_duration = (perf_counter() - activity_started) * 1000
                timing_scope = {'timingScope': 'event_handoff'} if event_handoff else {}
                if idoc_intake:
                    activity_duration += context['transport'].get('sapIntakeMs', 0.0)
                    timing_scope['timingScope'] = 'idoc_intake'
                activity_duration = round(activity_duration, 3)
                if error:
                    self.log(logs, 'ERROR', f'Activity failed: {process.name} / {current.name} in {activity_duration:.3f} ms: {error}', kind='activity', taskId=process.id, runtimeActivityId=current.id, activityName=current.name, activityType=current.type, operation=operation, durationMs=activity_duration, **timing_scope)
                else:
                    publish_timing = context['last'].get('publishTiming') if current.type in ('ems', 'jms', 'pubsub') and isinstance(context['last'], dict) else None
                    self.log(logs, 'INFO', f'Activity completed: {process.name} / {current.name} in {activity_duration:.3f} ms', kind='activity', taskId=process.id, runtimeActivityId=current.id, activityName=current.name, activityType=current.type, operation=operation, durationMs=activity_duration, **timing_scope, **({'publishTiming': publish_timing} if publish_timing else {}))
                outgoing = outgoing_by_source.get(current.id, [])
                if current.type in ('end', 'http_response') and not error: break
                if error:
                    chosen = next((t for t in outgoing if t.type == 'error'), None)
                    fault = self.fault_payload(error, current.id)
                    self.record_execution_fault(context, fault)
                    if not chosen:
                        retry_target = await self.recover_group_fault(context, group_plans, fault)
                        if retry_target:
                            record_route(retry_target, 'group recovery')
                            current = activity_by_id[retry_target]
                            continue
                        caught = self.route_catch(process.activities, context, fault)
                        if not caught: raise error
                        record_route(caught.id, 'catch')
                        current = caught
                        continue
                else:
                    chosen_edges = self.select_group_transitions(self.eligible_success_transitions(outgoing, context), context, group_plans)
                if error:
                    chosen_edges = [chosen] if chosen else []
                target_id = await self.leave_group_for_transitions(current.id, chosen_edges, context, group_plans, success=not error)
                if target_id is None:
                    if context.get('groupStack'): raise RuntimeErrorWithLogs(f'{current.name} has no matching outgoing transition')
                    break
                if not chosen_edges or target_id != chosen_edges[0].target:
                    record_route(target_id, 'group redirect')
                    current = activity_by_id[target_id]
                    continue
                if len(chosen_edges) == 1:
                    edge = chosen_edges[0]
                    self.log(logs, 'DEBUG', f'Transition selected: {current.name} -> {activity_by_id[edge.target].name} ({edge.type})', kind='trace', taskId=process.id, runtimeActivityId=current.id, targetActivityId=edge.target, transitionId=edge.id, transitionType=edge.type, transitionLabel=edge.label, parallel=False)
                    current = activity_by_id[target_id]
                else:
                    join = await follow_parallel(chosen_edges)
                    if join is None:
                        break
                    current = activity_by_id[join]
            final_output = context['last'] if isinstance(context['last'], dict) else {'result': context['last']}
            task_state['output'] = final_output
            return finish('completed', final_output)
        except asyncio.CancelledError:
            self._active_execution.pop(run_id, None)
            # Cancellation must unwind JDBC transaction groups and critical
            # sections just like a failed execution. Without this path a
            # Debug Stop could leave a connection or lock alive on Windows.
            while context.get('groupStack'):
                state = context['groupStack'].pop()
                try: await self._finish_group(state, group_plans[state['id']], context, False)
                except Exception: pass
            raise
        except Exception as exc:
            while context.get('groupStack'):
                state = context['groupStack'].pop()
                try: await self._finish_group(state, group_plans[state['id']], context, False)
                except Exception: pass
            self.log(logs, 'ERROR', str(exc), current.id)
            if execution_capture is not None and getattr(exc, 'fault_type', '') in ('HTTP_CLIENT_ERROR', 'HTTP_SERVER_ERROR'):
                status = getattr(exc, 'status', None)
                if isinstance(status, int) and 400 <= status <= 599:
                    execution_capture['httpStatus'] = status
            task_state['error'] = {'message': str(exc), 'activityId': current.id}
            return finish('failed', {})
        finally:
            if owns_deliveries and delivery_scope:
                await self.release_delivery_scope(delivery_scope)

    def eligible_success_transitions(self, outgoing, context: dict):
        """Return every success edge eligible after an activity completes.

        Conditional and Otherwise edges form one branch family. Plain Success
        also runs whenever the activity succeeds.
        """
        def matches(edge):
            if edge.bw_xpath is not None:
                from .mapper_xml import bw_transition_condition
                return bw_transition_condition(edge.condition, edge.bw_xpath, lambda path: get_path(context, path),
                                               context.get('properties', {}))
            return self.condition(edge.condition, context)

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
        state = {'name': task.name, 'input': copy.deepcopy(initial), 'activities': {}}
        tasks[task.id] = state
        return state

    @staticmethod
    def clear_task_outputs(task_id, activities, tasks):
        for activity_id, record in tasks.get(task_id, {}).get('activities', {}).items():
            if activities.get(activity_id) is record:
                activities.pop(activity_id)

    @staticmethod
    def fork_call_outputs(ctx):
        baseline = dict(ctx.get('tasks', {}))
        return {'activities': dict(ctx.get('activities', {})), 'tasks': dict(baseline)}, baseline

    @staticmethod
    def publish_call_outputs(ctx, call_state, baseline):
        activities = ctx.setdefault('activities', {})
        tasks = ctx.setdefault('tasks', {})
        caller_id = ctx.get('context', {}).get('taskId')
        caller_records = tasks.get(caller_id, {}).get('activities', {})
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
        record = {'activityId': activity.id, 'name': activity.name, 'type': activity.type, 'output': copy.deepcopy(result)}
        input_value = ctx.get('_resolvedActivityInputs', {}).pop(activity.id, input_value)
        if input_value is not _NO_EVENT_OUTPUT:
            record['input'] = copy.deepcopy(input_value)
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
    def fault_payload(error: Exception, activity_id: str) -> dict:
        stack_trace = ''.join(traceback.format_exception(type(error), error, error.__traceback__))
        return {'type': getattr(error, 'fault_type', error.__class__.__name__), 'code': str(getattr(error, 'code', '') or ''), 'message': str(error), 'stackTrace': stack_trace, 'activityId': activity_id, 'details': getattr(error, 'details', {}) or {}, 'cause': getattr(error, 'cause', None)}

    def route_catch(self, activities, ctx, fault):
        used = ctx['context'].setdefault('handledCatchIds', [])
        for activity in activities:
            if activity.type != 'catch' or activity.id in used:
                continue
            config = activity.config
            if (self.as_bool(config.get('catchAll', True))
                    or (config.get('errorType') and config['errorType'] == fault['type'])
                    or (config.get('errorCode') and str(config['errorCode']) == fault['code'])):
                used.append(activity.id)
                self.log(ctx['logs'], 'WARN', f'{activity.name} caught {fault["type"]}: {fault["message"]}',
                         activity.id, kind='exception', fault=fault)
                return activity
        return None

    def log(self, logs, level, message, activity_id=None, **details):
        logs.append({'time': log_timestamp(), 'level': level, 'message': message, 'activityId': activity_id, **trace_fields(), **details})

    @staticmethod
    def _next_cron_time(expression: str, now: datetime) -> datetime:
        try:
            return next_cron_time(expression, now)
        except (ValueError, OverflowError) as error:
            raise MinaFault(str(error), fault_type='SCHEDULER') from error

    @instrument('mina.activity', lambda self, activity, ctx: None if getattr(ctx.get('_process'), 'library_origin', None) else {
        'mina.activity.id': activity.id, 'mina.activity.type': activity.type,
        'mina.task.id': ctx.get('context', {}).get('taskId', ''),
        'mina.mode': 'debug' if ctx.get('context', {}).get('debugSessionId') else 'run',
    })
    async def execute_with_policy(self, activity: Activity, ctx: dict):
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
                    self.log(ctx.setdefault('logs', []), 'WARN', f'{activity.name} failed; retry {attempt + 1} of {retry.count} in {retry_delay:g} seconds: {exc}', activity.id)
                    if retry_delay: await asyncio.sleep(retry_delay)
                    if not retry.elapsed_limit or perf_counter() - started < retry.elapsed_limit:
                        continue
                fault = {'type': getattr(exc, 'fault_type', exc.__class__.__name__), 'description': str(exc), 'activityId': activity.id}
                if self.as_bool(policy.get('includeInput', True)): fault['input'] = ctx.get('last')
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
        if value is None:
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
        origin = getattr(ctx.get('_process'), 'library_origin', None) or {}
        tables = {}
        for name, layers in getattr(project, 'lookup_tables', {}).items():
            tables[name] = LookupIndex(layers['*'])
            tables[name].update(layers.get(environment, {}))
            tables[name].update(copy.deepcopy(ctx.get('_lookupOverrides', {}).get(name, {})))
        for name, layers in getattr(project, 'library_lookup_tables', {}).items():
            tables[name] = LookupIndex(layers['*'])
            tables[name].update(layers.get(environment, {}))
            alias, _, short = name.partition(':')
            if alias == origin.get('alias'):
                tables[short] = tables[name]
        # A job owns its snapshot. Concurrent jobs, profiles and projects never share mutable state.
        ctx['_lookupTables'] = tables
        return tables

    def resolve_activity_config(self, activity: Activity, ctx: dict):
        # Resolve environment, input, variable, and previous-output expressions in every activity field.
        literal_keys = {'script', 'libraries', 'outputs', 'sourceSchema', 'mappings', 'inputMappings', 'targetSchema', 'targetSchemaText', 'sourceSchemaText', 'schemaText', 'interfaceSchemaText', 'lookupTables', 'testCases', 'templateHistory', 'customFunctions', 'contractBaseline', 'xmlSource', 'xmlStylesheet', 'xmlNamespaces', 'xmlVariables', 'sourceTypeOverrides', 'sourceCoercions'}
        resolve_settings = self._resolve_sap_settings if activity.type == 'sap' else self.resolve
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
                asset = next((item for item in schemas if cfg['targetSchemaId'] in (item.id, item.name)), None)
                if not asset or not asset.content:
                    raise MinaFault('Selected DataCompose target schema was not found', fault_type='ValidationException')
                cfg.update(targetSchema={}, targetSchemaText=inherit_schema_selection(asset.content, cfg.get('targetSchemaText')),
                           xmlTargetSchemaPath=asset.source_path or asset.name)
            if cfg.get('generatedXmlBinding') and cfg.get('sourceSchemaId'):
                source = next((item for item in schemas if cfg['sourceSchemaId'] in (item.id, item.name)), None)
                if source and source.content:
                    cfg['sourceSchemaText'] = inherit_schema_selection(source.content, cfg.get('sourceSchemaText'))
        mapped_input = {}
        execution_scope = str(ctx.get('context', {}).get('executionId') or ctx.get('context', {}).get('debugSessionId') or '')
        if execution_scope: cfg['_executionScope'] = execution_scope
        mapped_input = self.map_input_values(activity.config.get('inputMappings', {}), local)
        merge_mapped_input(cfg, mapped_input, activity.config.get('inputMappings') or {})
        if activity.type in ('start', 'end', 'json'): cfg['_mappedInput'] = mapped_input
        for key, value in ctx.get('_debugInputOverrides', {}).get(activity.id, {}).items():
            self.assign_path(cfg, key, value)
            self.assign_path(mapped_input, key, copy.deepcopy(value))
        if activity.config.get('inputMappings') or ctx.get('_debugInputOverrides', {}).get(activity.id):
            ctx.setdefault('_resolvedActivityInputs', {})[activity.id] = mapped_input
        if activity.type in ('ftp','sftp','http','http_listener','http_response','rest','soap','sap') and cfg.get('resourceId'):
            shared = ctx['resources'].get(cfg['resourceId'])
            if not shared: raise RuntimeError(f'{activity.name} requires a valid shared connection')
            shared_settings = (self.resolve_sap_connection(shared.config, ctx) if activity.type == 'sap'
                               else resolve_settings(shared.config, ctx))
            cfg = merge_http_config(shared_settings, cfg) if activity.type in ('http','rest','soap','http_listener') else {**shared_settings, **cfg}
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
            run_once = self.as_bool(cfg.get('runOnceOnLocalStart', True)) and (environment == 'local' or is_debug)
            mode = str(cfg.get('scheduleMode') or 'dateTime').strip().lower()
            if run_once:
                scheduled = now
                trigger_mode = 'local-run-once'
            elif mode == 'cron':
                scheduled = self._next_cron_time(str(cfg.get('cronExpression') or ''), now)
                trigger_mode = 'cron'
            else:
                raw = str(cfg.get('scheduledDateTime') or '').strip()
                if not raw: raise MinaFault('Scheduler requires a date/time or local Run once option', fault_type='SCHEDULER')
                try:
                    scheduled = datetime.fromisoformat(raw.replace('Z', '+00:00'))
                    if scheduled.tzinfo is None: scheduled = scheduled.astimezone()
                    scheduled = scheduled.astimezone(timezone.utc)
                except ValueError as error: raise MinaFault(f'Invalid scheduler date/time: {raw}', fault_type='SCHEDULER') from error
                trigger_mode = 'dateTime'
            delay = max(0.0, (scheduled - now).total_seconds())
            self.log(ctx['logs'], 'INFO', f'Scheduler armed for {scheduled.isoformat()}', activity.id, kind='scheduler', triggerMode=trigger_mode, waitSeconds=round(delay, 3))
            if delay: await asyncio.sleep(delay)
            fired = datetime.now(timezone.utc)
            return {'scheduledTime': scheduled.isoformat(), 'actualTime': fired.isoformat(), 'sequence': 1, 'triggerMode': trigger_mode, 'payload': ctx['last']}
        if activity.type == 'basic':
            operation = str(cfg.get('operation') or 'empty')
            if operation in {'watermark_read', 'watermark_save'}:
                from .watermark_state import execute
                return await asyncio.to_thread(execute, operation, cfg)
            if operation in {'compress_payload', 'decompress_payload', 'transcode_payload_text', 'pack_zip_payload', 'unpack_zip_payload'}:
                from .payload_codecs import execute
                return await asyncio.to_thread(execute, operation, cfg, cfg.get('payload', ctx['last']))
            if operation in {'edi_parse', 'edi_render', 'edi_ack_create', 'edi_ack_read', 'as2_send', 'as2_receive', 'as2_receipt', 'as2_lookup', 'as2_mdn_receive', 'as2_mdn_deliver'}:
                from .trading_partner import execute
                partner = ctx['resources'].get(cfg.get('resourceId'))
                profile = self.resolve(partner.config, ctx) if partner and partner.type == 'trading_partner' else None
                return await asyncio.to_thread(execute, operation, cfg, cfg.get('payload', ctx['last']),
                                               partner.id if profile is not None else '', profile)
            if operation in {'s3_list', 's3_get', 's3_put', 's3_event', 'sqs_send', 'sqs_receive', 'sqs_ack', 'cdc_receive', 'cdc_ack'}:
                from .platform_connectors import execute
                return await asyncio.to_thread(execute, operation, cfg, cfg.get('payload', ctx['last']))
            if operation in {'asyncapi_validate', 'cloudevent_encode', 'cloudevent_decode'}:
                from .event_contracts import execute
                return await asyncio.to_thread(execute, operation, cfg, cfg.get('payload', ctx['last']))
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
                if self.as_bool(cfg.get('includeProcessState', True)):
                    checkpoint['state'] = {'last': ctx.get('last'), 'vars': dict(ctx.get('vars', {})), 'context': dict(ctx.get('context', {}))}
                ctx.setdefault('checkpoints', []).append(checkpoint)
                self.log(ctx['logs'], 'INFO', f"Checkpoint created: {checkpoint['name']}", activity.id, kind='checkpoint', checkpointId=checkpoint_id)
                return {key: value for key, value in checkpoint.items() if key != 'state'}
            if operation == 'sleep':
                duration = float(cfg.get('duration') or 0); unit = str(cfg.get('unit') or 'milliseconds').lower()
                seconds = duration * (60 if unit == 'minutes' else 1 if unit == 'seconds' else .001)
                await asyncio.sleep(max(0, seconds)); return {'sleptMilliseconds': round(seconds * 1000), 'payload': ctx['last']}
            if operation == 'get_context': return dict(ctx.get('context', {}))
            if operation == 'set_context':
                values = cfg.get('values') or {}
                if not isinstance(values, dict): raise RuntimeError('Set Process Context requires an object')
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
                arguments = shlex.split(command, posix=os.name != 'nt')
                if os.name == 'nt': arguments = [item[1:-1] if len(item) > 1 and item[0] == item[-1] and item[0] in ('"', "'") else item for item in arguments]
                if not arguments: raise MinaFault('External Command is empty', fault_type='InvalidInputException')
                environment = cfg.get('environment') or {}
                if isinstance(environment, str):
                    environment = dict(item.split('=', 1) for item in environment.split(',') if '=' in item)
                process_env = ({str(key): str(value) for key, value in environment.items()} if cfg.get('replaceEnvironment') else {**os.environ, **{str(key): str(value) for key, value in environment.items()}})
                try:
                    process = await asyncio.create_subprocess_exec(*arguments, cwd=cfg.get('workingDirectory') or None, env=process_env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                    stdout, stderr = await asyncio.wait_for(process.communicate(str(cfg.get('input') or '').encode()), timeout=float(cfg.get('timeoutSeconds') or 300))
                except asyncio.CancelledError:
                    if 'process' in locals() and process.returncode is None:
                        process.terminate()
                        try: await asyncio.wait_for(process.wait(), timeout=1)
                        except asyncio.TimeoutError:
                            process.kill(); await process.wait()
                    raise
                except asyncio.TimeoutError as exc:
                    process.kill(); await process.wait(); raise MinaFault('External command exceeded its timeout', fault_type='CommandExecutionError') from exc
                except (OSError, ValueError) as exc: raise MinaFault(str(exc), fault_type='CommandExecutionError') from exc
                output, error = stdout.decode(cfg.get('encoding') or 'utf-8', errors='replace'), stderr.decode(cfg.get('encoding') or 'utf-8', errors='replace')
                output_file = str(cfg.get('outputFile') or cfg.get('outputFilename') or '').strip()
                if output_file:
                    try: Path(output_file).write_text(output + error, encoding=cfg.get('encoding') or 'utf-8')
                    except OSError as exc: raise MinaFault(str(exc), fault_type='FileIOError') from exc
                split = str(cfg.get('outputLineSplitting') or 'None')
                if split == 'AtOperatingSystemLineEnd': output, error = output.splitlines(), error.splitlines()
                elif split == 'AtSpecifiedToken':
                    token = str(cfg.get('splitToken') or '')
                    if not token: raise MinaFault('A split token is required', fault_type='InvalidInputException')
                    output, error = output.split(token), error.split(token)
                return {'returnCode': process.returncode, 'output': output if cfg.get('provideCommandOutput', True) else None, 'error': error if cfg.get('provideCommandOutput', True) else None, 'outputFile': output_file or None}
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
            level = str(cfg.get('level') or 'INFO').upper()
            if level not in ('DEBUG', 'INFO', 'WARN', 'ERROR'): level = 'INFO'
            message = cfg.get('message')
            if message in (None, ''): message = f'{activity.name} payload'
            if not isinstance(message, str): message = self.payload_text(message)
            payload = cfg.get('payload', ctx['last'])
            # Treat an untouched empty payload editor as "current activity
            # payload". This keeps a Log activity useful after an inbound
            # listener/parser without requiring a redundant mapping, while
            # still honoring an explicit payload mapping.
            if payload in (None, '') and 'payload' not in activity.config.get('inputMappings', {}):
                payload = ctx['last']
            # Existing projects commonly mapped a parser branch such as
            # `${activities.<id>.output.SAPIDoc.ARTMAS05}`. That branch is the
            # JSON view of the IDoc, while the parser also publishes IDocXML
            # as the canonical XML view. Preserve the old mapping and log the
            # requested IDoc in the configured output format.
            payload_mapping = activity.config.get('inputMappings', {}).get('payload')
            if isinstance(payload_mapping, str) and '.output.' in payload_mapping and isinstance(payload, dict):
                match = re.search(r'\$\{activities\.([^\.}]+)\.output(?:\.|\})', payload_mapping)
                source_record = ctx.get('activities', {}).get(match.group(1)) if match else None
                source_output = source_record.get('output') if isinstance(source_record, dict) else None
                if isinstance(source_output, dict) and str(source_output.get('format', '')).upper() == 'XML' and source_output.get('IDocXML'):
                    payload = source_output['IDocXML']
            include_payload = self.as_bool(cfg.get('includePayload', False)) or 'payload' in activity.config.get('inputMappings', {})
            event = {'level': level, 'message': message, 'activityId': activity.id, 'activityName': activity.name}
            if include_payload:
                event['payload'] = payload
                event['payloadFormat'] = 'XML' if isinstance(payload, str) and payload.lstrip().startswith('<') else 'JSON' if isinstance(payload, (dict, list)) else 'TEXT'
            self.log(ctx.setdefault('logs', []), level, message, activity.id, activityName=activity.name,
                     **({'kind': 'library_log'} if getattr(ctx.get('_process'), 'library_origin', None) and cfg.get('message') not in (None, '') else {}),
                     **({'payload': payload, 'payloadFormat': event['payloadFormat']} if include_payload else {}))
            ctx['_activityMetadata'] = {'logEvent': event}
            return ctx['last']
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
                sap_adapter.acknowledge_idoc(sap_listener_key, sap_delivery_id, True)
                transport['completed'] = True
                transport['earlyConfirmed'] = True
                return {'confirmed': True, 'count': 1, 'ackIds': [str(sap_delivery_id)], 'technologies': ['SAP'], 'early': True}
            previous = ctx['last'] if isinstance(ctx['last'], dict) else {}
            handles = cfg.get('ackIds') or cfg.get('ackId')
            if not handles and not ({'ackId', 'ackIds'} & (activity.config.get('inputMappings') or {}).keys()):
                handles = previous.get('ackIds') or previous.get('ackId') or previous.get('AckID')
            if not handles:
                if self.as_bool(cfg.get('failIfMissing', True)):
                    raise RuntimeError('Confirm Message requires an acknowledgement handle from a client/manual receiver')
                return {'confirmed': False, 'count': 0, 'ackIds': [], 'technologies': []}
            return await self.confirm_messages(handles)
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
            if not resource or resource.type != 'sap': raise RuntimeError('SAP activity requires an SAP ECC shared connection')
            sap_cfg = cfg
            # SAP's TID manager is a separate shared resource in the reference
            # plug-in. Resolve it here so the listener uses the configured
            # durable store instead of silently falling back to a process-local
            # file. Keep the fallback for older projects that never selected a
            # TID resource.
            operation = cfg.get('operation', 'invoke_rfc_bapi')
            if operation == 'idoc_listener':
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
            selected_idoc = next((item for item in sap_cfg.get('idocCatalog', []) if item.get('idocType') == sap_cfg.get('idocType')), None) or sap_cfg.get('selectedIdoc')
            if selected_idoc:
                sap_cfg = {**sap_cfg, 'selectedIdoc': selected_idoc, 'idocType': sap_cfg.get('idocType') or selected_idoc.get('idocType'), 'extensionType': sap_cfg.get('extensionType') or selected_idoc.get('extensionType',''), 'release': sap_cfg.get('release') or selected_idoc.get('release',''), 'idocSchema': selected_idoc.get('schema')}
            payload = cfg.get('payload', ctx['last'])
            if operation in ('idoc_listener', 'rfc_bapi_listener'):
                source = str(sap_cfg.get('messagingSource') or 'NoMessaging').strip().lower().replace(' ', '')
                if operation == 'idoc_listener' and source not in ('', 'nomessaging', 'direct', 'sapjcorfc/idoc_inbound_asynchronous'):
                    technology = {'ems':'ems', 'jms':'jms', 'kafka':'kafka'}.get(source)
                    if not technology:
                        raise RuntimeError(f'Unsupported SAP IDoc messaging source {sap_cfg.get("messagingSource")!r}')
                    broker_cfg = {
                        **sap_cfg,
                        'resourceId': sap_cfg.get('messagingResourceId'),
                        'operation': 'queue_receiver' if technology == 'ems' else 'receive_message' if technology == 'jms' else 'receive',
                        'destination': sap_cfg.get('messagingDestination') or sap_cfg.get('destination') or sap_cfg.get('topic'),
                        'topic': sap_cfg.get('messagingDestination') or sap_cfg.get('topic'),
                        'maxMessages': 1,
                    }
                    received = await self.messaging(technology, broker_cfg, ctx)
                    messages = received.get('messages') if isinstance(received, dict) else []
                    first = messages[0] if isinstance(messages, list) and messages else {}
                    broker_payload = received.get('body') if technology in ('ems', 'jms') else first.get('data')
                    properties = received.get('properties', {}) if isinstance(received, dict) else {}
                    sap_idoc = properties.get('SAPIDoc', {}) if isinstance(properties, dict) else {}
                    return {**received, 'payload': broker_payload, 'SAPIDoc': sap_adapter._normalize_idoc_arrays(sap_idoc, sap_cfg), 'messagingSource': technology.upper()}
                if operation == 'idoc_listener' and ctx.get('captureSapIntakeTiming'):
                    sap_cfg['_captureReceiveTiming'] = True
                return await sap_adapter.receive_idoc(sap_cfg)
            if operation == 'reply_rfc_bapi' and sap_adapter._mode(sap_cfg) != 'mock':
                delivery = ctx.get('transport') or {}
                delivery_id, listener_key = delivery.get('deliveryId'), delivery.get('listenerKey')
                if not delivery_id or not listener_key:
                    raise RuntimeError('Reply from RFC/BAPI must run in the flow started by an RFC/BAPI Listener request')
                response = payload if isinstance(payload, dict) else {'RESULT': payload}
                sap_adapter.acknowledge_idoc(listener_key, delivery_id, True, response)
                delivery['completed'] = True
                return {'replied': True, 'functionName': delivery.get('functionName'), 'response': response}
            return await asyncio.to_thread(sap_adapter.execute, operation, sap_cfg, payload)
        if activity.type == 'http' or activity.type == 'rest' and cfg.get('operation') == 'invoke':
            cfg['_httpScope'] = getattr(ctx.get('project'), 'id', None) or str(id(self))
            response = await asyncio.to_thread(http_request, cfg)
            if cfg.get('operation') in ('sse_read', 'websocket_exchange', 'write_precondition'):
                return response
            return response['body'] if activity.type == 'http' and cfg.get('responseMode', 'payload') == 'payload' and not (cfg.get('RestInputRequest') is not None or cfg.get('requestModel') == 'tree') else response
        if activity.type == 'soap' and cfg.get('operation') == 'request_reply':
            envelope = cfg.get('envelope') or ctx['last']
            if not isinstance(envelope, (str, bytes)): envelope = self.render_xml(envelope, cfg.get('rootElement', 'Request'))
            request_cfg = {**cfg, 'method': 'POST', 'body': envelope, 'bodyType': 'text', 'headers': {'Content-Type': cfg.get('contentType', 'text/xml; charset=utf-8'), **cfg.get('headers', {})}}
            if cfg.get('soapAction'): request_cfg['headers']['SOAPAction'] = cfg['soapAction']
            request_cfg['_httpScope'] = getattr(ctx.get('project'), 'id', None) or str(id(self))
            return await asyncio.to_thread(http_request, request_cfg)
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
            try: return await asyncio.to_thread(jdbc_adapter.execute, self.resolve(resource.config, ctx), cfg, transaction, transaction is None)
            except Exception as exc: raise MinaFault(str(exc), fault_type=getattr(exc, 'fault_type', 'JDBCSQLException')) from exc
        if activity.type == 'snowflake':
            resource = ctx['resources'].get(cfg.get('resourceId'))
            if not resource or resource.type != 'snowflake': raise MinaFault('Snowflake activity requires a valid Snowflake JDBC shared connection', fault_type='SNOWFLAKE_CONNECTION')
            try: return await asyncio.to_thread(snowflake_adapter.execute, self.resolve(resource.config, ctx), cfg, ctx.get('last'))
            except Exception as exc: raise MinaFault(str(exc), fault_type='SNOWFLAKE_DATABASE_JDBC', code=str(getattr(exc, 'code', '') or '500009')) from exc
        if activity.type == 'amqp':
            if cfg.get('confirmOnSuccess'):
                cfg = {**cfg, 'acknowledgeMode': 'Client'}
            resource = ctx['resources'].get(cfg.get('resourceId'))
            if not resource or resource.type != 'amqp': raise MinaFault('AMQP activity requires a valid AMQP shared connection', fault_type='AMQPConnectionException')
            rcfg, operation = self.resolve(resource.config, ctx), str(cfg.get('operation') or 'get')
            if operation == 'dead_letter':
                token = str(cfg.get('settlementToken') or '')
                pending = self.acknowledgements.get(token)
                if not pending or pending.get('technology') != 'amqp' or pending.get('amqpResource') != resource.id:
                    raise MinaFault('Settlement token was not found or expired for this AMQP connection', fault_type='AMQPPluginException')
                # Only consume the handle after checking its owner and settlement method.
                callback = pending.get('deadLetter')
                if rcfg.get('mode') == 'memory':
                    if not pending.get('destination'):
                        raise MinaFault('Settlement token is not a memory delivery', fault_type='AMQPPluginException')
                    self.take_acknowledgement(token)
                    dead_key = pending['destination'] + ':$deadletter'
                    self.messages.setdefault(dead_key, []).append({
                        **pending['message'], 'deadLetterReason': cfg.get('deadLetterReason'),
                        'deadLetterErrorDescription': cfg.get('deadLetterErrorDescription'),
                    })
                else:
                    if not callable(callback):
                        raise MinaFault('Delivery does not support AMQP rejection', fault_type='AMQPPluginException')
                    self.take_acknowledgement(token)
                    try:
                        await asyncio.shield(asyncio.to_thread(callback, True))
                    except Exception as exc:
                        raise MinaFault(str(exc), fault_type=getattr(exc, 'fault_type', 'AMQPPluginException')) from exc
                return {'status': 'Success', 'settlementToken': token, 'messageId': pending.get('messageId')}
            destination = str(cfg.get('queueName') or cfg.get('topicName') or cfg.get('entityName') or rcfg.get('entityName') or 'default')
            if rcfg.get('mode') == 'memory':
                key = f'amqp:{destination}'
                if operation == 'send':
                    message_id = str(cfg.get('messageID') or uuid.uuid4()); body = cfg.get('body', cfg.get('message', ctx['last']))
                    self.messages.setdefault(key, []).append({'messageId': message_id, 'body': body, 'UserProperties': cfg.get('userProperties') or {}, 'MessageProperties': {'deliveryMode': cfg.get('deliveryMode', 'Persistent') == 'Persistent', 'messageID': message_id, 'expiration': cfg.get('expiration', 0), 'priority': cfg.get('priority', 4), 'type': cfg.get('type'), 'contentType': cfg.get('contentType'), 'correlationID': cfg.get('correlationID')}})
                    return {'sendResult': True, 'MessageId': message_id}
                if operation in ('get', 'receive'):
                    items = self.messages.setdefault(key, []); message = items.pop(0) if items else None
                    if not message: return {'received': False, 'body': None, 'UserProperties': {}, 'MessageProperties': {}}
                    if str(cfg.get('acknowledgeMode') or 'Auto') != 'Auto':
                        def release():
                            items.insert(0, {name: value for name, value in message.items() if name not in ('ackId', 'settlementToken')})
                        token = self.register_acknowledgement('amqp', message['messageId'], release=release)
                        self.acknowledgements[token].update(message=message, destination=key, amqpResource=resource.id)
                        message['settlementToken'] = token; message['ackId'] = token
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
                        self.acknowledgements[token].update(deadLetter=callback, amqpResource=resource.id, workflowManaged=getattr(callback, 'workflow_managed', False))
                        message['settlementToken'] = token; message['ackId'] = token
                        if (scope := ctx.get('_deliveryScope')) is not None:
                            self.track_delivery(scope, message, managed=self.as_bool(cfg.get('confirmOnSuccess')))
                    return {'received': True, **message}
            except MinaFault: raise
            except Exception as exc: raise MinaFault(str(exc), fault_type=getattr(exc, 'fault_type', 'AMQPPluginException')) from exc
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
            dynamic_value = self.resolve(cfg.get('dynamicTaskId'), ctx) if cfg.get('dynamicTaskId') not in (None, '') else None
            task_id = str(dynamic_value).strip() if dynamic_value not in (None, '') else str(cfg.get('taskId') or '').strip()
            task = find_subtask(project.tasks, task_id, caller_id=str(ctx.get('context', {}).get('taskId') or ''))
            if not task or task.kind != 'subtask': raise RuntimeError(f'Sub Task {task_id!r} was not found')
            mapped_values = ctx.get('_resolvedActivityInputs', {}).get(activity.id, {})
            fallback = ctx['last'] if isinstance(ctx['last'], dict) else {'value': ctx['last']}
            mapped = mapped_boundary(mapped_values, 'payload', fallback, cfg.get('inputMappings'))
            caller_origin = getattr(ctx.get('_process'), 'library_origin', None) or {}
            protected_call = bool(task.library_origin and caller_origin.get('alias') != task.library_origin.get('alias'))
            execution_state, baseline = (None, None) if protected_call or cfg.get('spawn') else self.fork_call_outputs(ctx)
            metadata = ctx.get('context', {})
            invocation = self.run(task, mapped, ctx['resources'], ctx['properties'], project=project, execution_state=execution_state,
                                  jms_sender_scope=metadata.get('debugSessionId') or metadata.get('jmsSenderScope'),
                                  environment=metadata.get('environment'), debug_session_id=metadata.get('debugSessionId'),
                                  delivery_scope=None if cfg.get('spawn') else ctx.get('_deliveryScope'),
                                  lookup_overrides=ctx.get('_lookupOverrides'),
                                  job_variables=None if cfg.get('spawn') else ctx.setdefault('_jobVariables', {}),
                                  application_variables=ctx.get('_applicationVariables'), variable_environment=ctx.get('_variableEnvironment'))
            if cfg.get('spawn'):
                async def run_detached():
                    result = await invocation
                    if self.on_detached_result is not None and not task.library_origin:
                        await self.on_detached_result(project, task, metadata.get('environment'), result)
                detached = asyncio.create_task(run_detached())
                self._detached_runs.add(detached)
                detached.add_done_callback(self._detached_runs.discard)
                return {'spawned': True, 'taskId': task.id}
            result = await invocation
            if protected_call:
                for entry in result.logs:
                    if entry.get('kind') == 'library_log':
                        public_entry = {key: entry[key] for key in ('time', 'level', 'message', 'kind', 'payload', 'payloadFormat') if key in entry}
                        ctx.setdefault('logs', []).append({**public_entry, 'libraryTask': task.name})
                if result.status == 'failed':
                    raise MinaFault(f'Library subtask {task.name} failed.', fault_type='LibraryTaskException')
                ctx.setdefault('tasks', {})[task.id] = {'name': task.name, 'output': result.output}
                ctx['_activityMetadata'] = {'calledTaskId': task.id}
            else:
                ctx.setdefault('logs', []).extend(result.logs)
                self.publish_call_outputs(ctx, execution_state, baseline)
                ctx['_activityMetadata'] = {'calledTaskId': task.id}
            if result.status == 'failed': raise RuntimeError(result.logs[-1]['message'] if result.logs else f'Sub Task {task.name} failed')
            return result.output
        if activity.type in ('ems', 'jms', 'kafka', 'pubsub'):
            return await self.messaging(activity.type, cfg, ctx)
        if activity.type == 'java': return await self.java_worker(cfg, ctx['last'])
        if activity.type == 'python': return await self.python_worker(cfg, ctx['last'])
        raise RuntimeError(f'Unsupported activity type {activity.type}')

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

    async def _receive_jms(self, technology, resource_id, rcfg, destination, options, ctx, client_ack):
        # The bridge session is single-flight. A second worker must not consume
        # the first worker's settlement event.
        self._jms_receivers_used = True
        metadata = ctx.get('context', {})
        one_shot = options.get('operation') in ('get_queue_message', 'get', 'receive')
        batch_size = max(1, min(10000, int(options.get('maxMessages') or 1))) if client_ack and one_shot else 1
        key = (getattr(ctx.get('project'), 'id', '') or 'standalone', metadata.get('debugSessionId'),
               metadata.get('taskId'), metadata.get('activityId'),
               self._publisher_key('jms-listener', [rcfg, destination, options.get('topic'),
                   options.get('messageSelector'), options.get('jndiDestination'), batch_size, one_shot]))
        gate = self._jms_receive_locks.setdefault(key, asyncio.Lock())
        timeout = max(.001, float(options.get('receiveTimeout') or options.get('timeoutMs') or 30000) / 1000)
        empty = {'received': False, 'body': None, 'count': 0, 'messages': [], 'ackId': None}
        try:
            await asyncio.wait_for(gate.acquire(), timeout)
        except asyncio.TimeoutError:
            return empty
        transferred = False
        listener = None
        try:
            listener = self._jms_delivery_listeners.get(key)
            if listener is None or listener.process.poll() is not None:
                if listener is not None:
                    listener.close()
                listener = start_jms_listener(rcfg, str(destination), {**options, 'reportSettlement': True,
                                                                      'clientBatchSize': batch_size})
                self._jms_delivery_listeners[key] = listener
            try:
                output = await asyncio.wait_for(listener.next_event(), timeout)
                if output.get('event') == 'listening':
                    if options.get('confirmOnSuccess'):
                        return empty
                    output = await asyncio.wait_for(listener.next_event(), timeout)
            except asyncio.TimeoutError:
                if one_shot:
                    self._jms_delivery_listeners.pop(key, None)
                    await asyncio.to_thread(listener.close)
                return empty
            delivery_id = output.pop('deliveryId', None)
            if not delivery_id:
                raise JavaBridgeError('JMS bridge did not return a delivery identifier')
            body = output.get('body')
            try: body = json.loads(body) if isinstance(body, str) else body
            except ValueError: pass
            headers = output.get('headers') or {}
            reply_to = headers.get('JMSReplyTo')
            correlation = headers.get('JMSCorrelationID') or headers.get('JMSMessageID')

            async def settle(success, reply=None, *, replying=False, properties=None):
                try:
                    if replying:
                        await settle_jms_delivery(listener, delivery_id, True, reply=reply, properties=properties)
                    else:
                        await settle_jms_delivery(listener, delivery_id, success)
                finally:
                    try:
                        # Recovery can immediately prefetch the same message on
                        # an idle consumer. Release it to the other workers.
                        if one_shot or (not success and not options.get('topic')):
                            if self._jms_delivery_listeners.get(key) is listener:
                                self._jms_delivery_listeners.pop(key)
                            await asyncio.to_thread(listener.close)
                    finally:
                        gate.release()

            if client_ack and len(output.get('messages') or []) > 1:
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
                    data = item.get('body')
                    if isinstance(data, str):
                        try: data = json.loads(data)
                        except ValueError: pass
                    message_id = item.get('headers', {}).get('JMSMessageID') or delivery_id
                    handle = self.register_acknowledgement(technology, message_id, confirm_one, release_batch)
                    self.acknowledgements[handle]['workflowManaged'] = True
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
                pending['workflowManaged'] = True
                if reply_to:
                    pending.update(replyResource=(technology, resource_id), replyTo=reply_to,
                                   correlationId=correlation, reply=lambda value, props: settle(True, value, replying=True, properties=props))
                transferred = True
            else:
                await settle_jms_delivery(listener, delivery_id, True)
            return {**output, 'received': True, 'body': body, 'replyTo': reply_to,
                    'correlationId': correlation, 'ackId': token, 'ackIds': [token] if token else [],
                    'messages': [{'id': headers.get('JMSMessageID'), 'data': body,
                                  'attributes': output.get('properties', {}), 'ackId': token}], 'count': 1}
        except BaseException:
            if listener is not None:
                self._jms_delivery_listeners.pop(key, None)
                listener.close()
            raise
        finally:
            if not transferred:
                gate.release()

    def _enqueue_message(self, key, message, *, redelivery=False):
        queue = self.messages.setdefault(key, [])
        if redelivery:
            queue.insert(0, message)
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

    async def messaging(self, technology: str, cfg: dict, ctx: dict):
        if cfg.get('confirmOnSuccess'):
            # Generated mappings consume only one record per workflow job.
            cfg = {**cfg, 'acknowledgeMode': 'Client', 'maxMessages': 1}
        resource = ctx['resources'].get(cfg.get('resourceId'))
        if not resource or resource.type != technology:
            raise RuntimeError(f'{technology.upper()} activity requires a shared {technology.upper()} connection')
        rcfg = self.resolve(resource.config, ctx)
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
        broker_key = f'{technology}:{resource.id}:{destination}'
        payload = self.resolve(cfg.get('data', cfg.get('message', '${last}')), ctx)
        def mapping(value):
            if isinstance(value, dict): return value
            if isinstance(value, str) and value.strip():
                try: return json.loads(value)
                except ValueError: return {}
            return {}
        attributes = {str(key): str(value) for key, value in {**mapping(cfg.get('dynamicProperties')), **mapping(cfg.get('attributes')), **mapping(cfg.get('headers'))}.items()}
        if operation in ('publish', 'send', 'send_message', 'queue_sender', 'topic_publisher', 'request_reply', 'reply'):
            inject_messaging(attributes)
        timestamp = log_timestamp()
        envelope = {'id': str(uuid.uuid4()), 'data': payload, 'attributes': attributes, 'destination': destination, 'technology': technology, 'timestamp': timestamp, 'key': cfg.get('key'), 'correlationId': cfg.get('correlationId'), 'replyTo': cfg.get('replyTo'), 'type': cfg.get('type'), 'priority': int(cfg.get('priority', 4) or 4), 'deliveryMode': cfg.get('deliveryMode', 'Persistent'), 'expiration': int(cfg.get('expiration', 0) or 0)}
        receive_ops = {'receive', 'subscribe', 'pull', 'get', 'queue_receiver', 'topic_subscriber', 'get_queue_message', 'receive_message', 'wait_request'}
        client_ack = str(cfg.get('acknowledgeMode', '')).strip().lower() in ('client', 'manual', 'explicit client', 'explicit client dups ok') or cfg.get('acknowledge') is False
        jms = technology in ('jms', 'ems')
        is_reply = jms and operation in ('reply', 'reply_message')
        if is_reply:
            pending = self._jms_reply_handle(technology, resource.id, cfg, ctx)
            if pending:
                destination = pending['replyTo']
                envelope['correlationId'] = pending['correlationId']
                if pending.get('reply'):
                    await pending['reply'](payload, attributes)
                    return {'destination': destination, 'correlationId': envelope['correlationId'],
                            'replied': True, 'published': True}
            elif not (cfg.get('destination') or cfg.get('queue') or cfg.get('topic')):
                raise RuntimeError('JMS Reply needs a pending request with JMSReplyTo or an explicit destination')
            broker_key = f'{technology}:{resource.id}:{destination}'
        if jms and rcfg.get('mode') == 'memory':
            timeout = max(.001, float(cfg.get('receiveTimeout') or cfg.get('timeoutMs') or 30000) / 1000)
            if operation == 'request_reply':
                correlation = str(cfg.get('correlationId') or uuid.uuid4())
                reply_to = str(cfg.get('replyTo') or f'_mina.reply.{uuid.uuid4()}')
                identity = (technology, resource.id, reply_to, correlation)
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
                            queue.pop(index)
                            break
            if is_reply or operation in ('send', 'send_message', 'publish'):
                identity = (technology, resource.id, str(destination), str(envelope['correlationId'] or ''))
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
            queue = self.messages.setdefault(broker_key, [])
            if operation in receive_ops:
                maximum = int(cfg.get('maxMessages', 1))
                received, queue[:] = queue[:maximum], queue[maximum:]
                for item in received:
                    if client_ack or (jms and item.get('replyTo')):
                        def release(message=item):
                            retry = {key: value for key, value in message.items() if key != 'ackId'}
                            if jms:
                                identity = (technology, resource.id, message.get('replyTo'), message.get('correlationId'))
                                if str(message.get('replyTo')).startswith('_mina.reply.') and identity not in self._jms_requests:
                                    return
                                retry['redelivered'] = True
                            self._enqueue_message(broker_key, retry, redelivery=True)
                        item['ackId'] = self.register_acknowledgement(technology, item['id'], release=release)
                        if jms:
                            pending = self.acknowledgements[item['ackId']]
                            pending['workflowManaged'] = True
                            if item.get('replyTo'):
                                pending.update(replyResource=(technology, resource.id), replyTo=item['replyTo'],
                                               correlationId=item.get('correlationId') or item['id'])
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
                    return {'MessageID': first.get('id'), 'PublishTime': first.get('timestamp'), 'Data': first.get('data'), 'Attributes': first.get('attributes', {}), 'AckID': first.get('ackId'), 'ackId': first.get('ackId'), 'messages': received, 'count': len(received)}
                return {'messages': received, 'count': len(received), 'destination': destination, 'ackId': received[0].get('ackId') if received else None, 'ackIds': [item['ackId'] for item in received if item.get('ackId')]}
            self._enqueue_message(broker_key, envelope)
            if technology == 'pubsub': return {'TopicName': destination, 'MessageID': envelope['id'], 'messageId': envelope['id'], 'published': True}
            if technology in ('ems', 'jms'): return {'messageId': envelope['id'], 'destination': destination, 'timestamp': envelope['timestamp'], 'published': True}
            envelope.update({'topic': destination, 'partition': int(cfg.get('partitionId', 0) or 0), 'offset': len(queue)-1})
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
                       'clientAcknowledge': client_ack, 'properties': attributes}
            try:
                if operation == 'request_reply':
                    output = await asyncio.to_thread(execute_jms, rcfg, 'request', str(destination), payload, options)
                    body = output.get('body')
                    try: body = json.loads(body) if isinstance(body, str) else body
                    except ValueError: pass
                    return {**output, 'body': body, 'count': 1 if output.get('received') else 0, 'destination': destination}
                if operation in receive_ops:
                    self._jms_receivers_used = True
                    if client_ack or operation == 'wait_request' or (operation in ('queue_receiver', 'receive_message') and int(cfg.get('maxMessages') or 1) == 1):
                        result = await self._receive_jms(technology, resource.id, rcfg, destination, options, ctx, client_ack)
                        if (scope := ctx.get('_deliveryScope')) is not None:
                            self.track_delivery(scope, result)
                        return result
                    output = await asyncio.to_thread(execute_jms, rcfg, 'receive', str(destination), None, options)
                    if not output.get('received'):
                        return {'received': False, 'body': None, 'headers': {}, 'properties': {}, 'ackId': None, 'messages': [], 'count': 0}
                    records = []
                    for native in output.get('messages') or [output]:
                        body = native.get('body')
                        try: body = json.loads(body) if isinstance(body, str) else body
                        except ValueError: pass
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
            from .kafka_payload import decode_kafka_value, encode_kafka_value
            try: from confluent_kafka import Consumer, Producer, TopicPartition
            except ImportError: raise RuntimeError('External Kafka mode requires confluent-kafka')
            common = {'bootstrap.servers': rcfg['bootstrapServers'], 'client.id': rcfg.get('clientId') or 'mina', 'request.timeout.ms': int(rcfg.get('requestTimeoutMilliseconds', 30000) or 30000), 'reconnect.backoff.ms': int(rcfg.get('reconnectBackoffMilliseconds', 50) or 50), 'retry.backoff.ms': int(rcfg.get('retryBackoffMilliseconds', 100) or 100), **mapping(rcfg.get('clientProperties'))}
            if rcfg.get('securityProtocol'): common['security.protocol'] = rcfg['securityProtocol']
            sasl_mechanism = rcfg.get('saslMechanism') or ('PLAIN' if str(rcfg.get('authenticationType') or '').strip().lower() == 'api key / secret' else '')
            if sasl_mechanism: common['sasl.mechanism'] = sasl_mechanism
            if rcfg.get('username'): common['sasl.username'] = rcfg['username']
            if rcfg.get('password'): common['sasl.password'] = rcfg['password']
            if rcfg.get('sslCaLocation'): common['ssl.ca.location'] = rcfg['sslCaLocation']
            if rcfg.get('sslCertificateLocation'): common['ssl.certificate.location'] = rcfg['sslCertificateLocation']
            if rcfg.get('sslKeyLocation'): common['ssl.key.location'] = rcfg['sslKeyLocation']
            if rcfg.get('sslKeyPassword'): common['ssl.key.password'] = rcfg['sslKeyPassword']
            if rcfg.get('principalName'): common['sasl.kerberos.principal'] = rcfg['principalName']
            if operation in receive_ops:
                consumer_cfg = {**common, 'group.id': cfg.get('groupId') or rcfg.get('groupId', 'mina'), 'auto.offset.reset': cfg.get('autoOffsetReset', cfg.get('offsetReset', 'earliest')), 'enable.auto.commit': bool(cfg.get('enableAutoCommit', not client_ack)), 'fetch.min.bytes': int(cfg.get('fetchMinBytes', 1) or 1), 'max.poll.records': int(cfg.get('maxPollRecords', cfg.get('maxMessages', 1)) or 1), 'session.timeout.ms': int(cfg.get('sessionTimeoutMs', 45000) or 45000), 'heartbeat.interval.ms': int(cfg.get('heartbeatIntervalMs', 3000) or 3000), **mapping(cfg.get('additionalProperties'))}
                # This producer-only setting otherwise logs a native warning
                # for every newly opened consumer during polling workloads.
                consumer_cfg.pop('request.timeout.ms', None)
                if client_ack or cfg.get('confirmOnSuccess'):
                    consumer_cfg.update({'enable.auto.commit': False, 'enable.auto.offset.store': False})
                def receive_kafka():
                    consumer = Consumer(consumer_cfg); topics = [item.strip() for item in str(destination).split(';') if item.strip()]
                    handed_off = False
                    try:
                        if self.as_bool(cfg.get('assignCustomPartition', False)):
                            partitions = []
                            for token in re.split(r'[,;]', str(cfg.get('partitionIds') or cfg.get('partitionId') or '0')):
                                token = token.strip()
                                if not token: continue
                                if '-' in token:
                                    start, end = token.split('-', 1); partitions.extend(range(int(start), int(end) + 1))
                                else: partitions.append(int(token))
                            offset = int(cfg.get('customOffset')) if str(cfg.get('seekPosition', '')).lower() == 'custom' and cfg.get('customOffset') not in (None, '') else -2 if str(cfg.get('seekPosition', '')).lower() == 'beginning' else -1
                            consumer.assign([TopicPartition(topic, partition, offset) for topic in topics for partition in partitions])
                        else: consumer.subscribe(topics)
                        messages, native_messages = [], []
                        timeout = max(0.0, float(cfg.get('timeout', 1)))
                        deadline = perf_counter() + timeout
                        for index in range(max(1, min(10000, int(cfg.get('maxMessages', 1))))):
                            message = consumer.poll(max(0.0, deadline - perf_counter()) if index == 0 else 0)
                            if message is None: break
                            error = message.error()
                            if error:
                                error_type = getattr(importlib.import_module('confluent_kafka'), 'KafkaError', None)
                                if error_type is not None and error.code() == error_type._PARTITION_EOF: break
                                raise RuntimeError(str(error))
                            if message:
                                data = decode_kafka_value(message.value(), cfg.get('valueDeserializer', 'String'))
                                key = decode_kafka_value(message.key(), cfg.get('keyDeserializer', 'String')) if message.key() else None
                                item = {'id':f'{message.topic()}:{message.partition()}:{message.offset()}','data':data,'key':key,'topic':message.topic(),'partition':message.partition(),'offset':message.offset(),'timestamp':message.timestamp()[1],'headers':dict(message.headers() or [])}
                                messages.append(item); native_messages.append(message)
                        if client_ack:
                            pending = {'count': len(native_messages)}
                            def kafka_settle(native_message, confirm):
                                try:
                                    if confirm:
                                        partitions = consumer.commit(message=native_message, asynchronous=False)
                                        if any(partition.error for partition in partitions or ()):
                                            raise RuntimeError('Kafka offset commit was rejected by the broker')
                                finally:
                                    pending['count'] -= 1
                                    if pending['count'] <= 0: consumer.close()
                            for item, native_message in zip(messages, native_messages):
                                item['ackId'] = self.register_acknowledgement('kafka', item['id'],
                                    lambda m=native_message: asyncio.to_thread(kafka_settle, m, True),
                                    lambda m=native_message: asyncio.to_thread(kafka_settle, m, False))
                            handed_off = bool(native_messages)
                        return {'topic': destination, 'messages': messages, 'count': len(messages), 'ackId': messages[0].get('ackId') if messages else None, 'ackIds':[item['ackId'] for item in messages if item.get('ackId')]}
                    finally:
                        if not handed_off: consumer.close()
                return await asyncio.to_thread(receive_kafka)
            raw = encode_kafka_value(payload, cfg.get('valueSerializer', 'String'))
            key = encode_kafka_value(cfg.get('key'), cfg.get('keySerializer', 'String'))
            producer_cfg = {**common, 'acks': str(cfg.get('acks','all')), 'compression.type': cfg.get('compressionType','none'), 'retries': int(cfg.get('retries',3) or 0), 'batch.size': int(cfg.get('batchSize',16384) or 16384), 'linger.ms': int(cfg.get('lingerMs',0) or 0), 'queue.buffering.max.kbytes': max(1, int(cfg.get('bufferMemory',33554432) or 33554432) // 1024), 'message.max.bytes': int(cfg.get('maxRequestSize',1048576) or 1048576), 'enable.idempotence': bool(cfg.get('enableIdempotence',False)), 'socket.keepalive.enable': True, **mapping(cfg.get('additionalProperties'))}
            if cfg.get('requireBrokerAcknowledgement'):
                producer_cfg['acks'] = 'all'
            if cfg.get('transactionalId'): producer_cfg['transactional.id'] = cfg['transactionalId']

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
                    if error: delivered['error'] = str(error)
                    else: delivered.update({'partition':message.partition(),'offset':message.offset(),'timestamp':message.timestamp()[1]})
                    completed.set()
                def produce_record(wait: bool):
                    producer.poll(0)
                    try:
                        producer.produce(destination, raw, key=key, partition=int(cfg['partitionId']) if cfg.get('assignCustomPartition') else -1, headers=list(attributes.items()), callback=delivery)
                    except BufferError:
                        # Apply bounded backpressure only when the local producer
                        # queue is full; do not impose a broker round trip normally.
                        producer.poll(.01)
                        producer.produce(destination, raw, key=key, partition=int(cfg['partitionId']) if cfg.get('assignCustomPartition') else -1, headers=list(attributes.items()), callback=delivery)
                    if not wait:
                        producer.poll(0)
                        return
                    timeout = max(.001, float(cfg.get('publishTimeout') or rcfg.get('requestTimeoutMilliseconds', 30000) / 1000))
                    deadline = perf_counter() + timeout
                    while not completed.is_set() and perf_counter() < deadline:
                        producer.poll(min(.01, max(0, deadline - perf_counter())))
                    if not completed.is_set(): raise TimeoutError(f'Kafka publish timed out after {timeout:g} seconds waiting for broker acknowledgement')
                try:
                    if transactional:
                        cache_key, operation_lock = self._publisher_operation_lock('kafka', producer_cfg)
                        with operation_lock:
                            if one_shot or cache_key not in self._initialized_transactional_publishers:
                                producer.init_transactions()
                                if not one_shot: self._initialized_transactional_publishers.add(cache_key)
                            producer.begin_transaction()
                            try:
                                produce_record(True)
                                producer.commit_transaction()
                            except Exception:
                                producer.abort_transaction()
                                raise
                    else:
                        produce_record(wait_for_delivery and not async_confirmation)
                finally:
                    if one_shot: producer.flush(3)
                if delivered.get('error'): raise RuntimeError(delivered['error'])
                result = {**delivered, 'queued': True, 'deliveryConfirmed': completed.is_set() and not delivered.get('error'),
                        'producerReused': reused, 'publisherQueueMs': round((worker_started - publish_started) * 1000, 3),
                        'producerSetupMs': round((producer_ready - worker_started) * 1000, 3),
                        'sendAndWaitMs': round((perf_counter() - producer_ready) * 1000, 3)}
                pending = (producer, completed, delivered, producer_ready) if async_confirmation else None
                return result, pending

            publish_started = perf_counter()
            delivered, pending = await self._publish_kafka_isolated(publish_kafka)
            if pending is not None:
                producer, completed, report, producer_ready = pending
                timeout = max(.001, float(cfg.get('publishTimeout') or float(rcfg.get('requestTimeoutMilliseconds') or 30000) / 1000))
                deadline = perf_counter() + timeout
                while not completed.is_set():
                    if perf_counter() >= deadline:
                        raise TimeoutError(f'Kafka publish timed out after {timeout:g} seconds waiting for broker acknowledgement; delivery may still occur')
                    # A native bounded poll wakes as soon as an ACK arrives.
                    # Timer sleeps here impose the Windows timer quantum on
                    # every confirmed record in a serial generated worker.
                    # Limit each executor wait to 1 ms, rather than occupying
                    # a send worker for the whole broker timeout; unrelated
                    # buffered publishes must continue during slow ACKs.
                    await self._publish_kafka_isolated(
                        lambda: producer.poll(min(.001, max(0, deadline - perf_counter()))))
                if report.get('error'): raise RuntimeError(report['error'])
                delivered.update(report)
                delivered['deliveryConfirmed'] = True
                delivered['sendAndWaitMs'] = round((perf_counter() - producer_ready) * 1000, 3)
            return {**envelope, **delivered, 'messageId':envelope['id'], 'topic':destination, 'published':True,
                    'publishLatencyMs': round((perf_counter() - publish_started) * 1000, 3)}
        if technology == 'pubsub':
            try: from google.cloud import pubsub_v1
            except ImportError: raise RuntimeError('External Google Pub/Sub mode requires google-cloud-pubsub')
            project_id = pubsub_project_id({**rcfg, 'projectId': cfg.get('projectId') or rcfg.get('projectId')})
            if operation in receive_ops:
                def receive_pubsub():
                    subscriber = create_pubsub_client(pubsub_v1.SubscriberClient, {**rcfg, 'projectId': cfg.get('projectId') or rcfg.get('projectId')})
                    handed_off = False
                    try:
                        path = str(destination) if str(destination).startswith('projects/') else subscriber.subscription_path(project_id, destination)
                        response = subscriber.pull(request={'subscription': path, 'max_messages': max(1,min(1000,int(cfg.get('maxMessages', 1))))}, timeout=float(cfg.get('receiveTimeout', cfg.get('timeout', 10))))
                        messages, native_ack_ids = [], []
                        for item in response.received_messages:
                            record = {'id':item.message.message_id,'messageId':item.message.message_id,'data':item.message.data.decode(errors='replace'),'attributes':dict(item.message.attributes),'publishTime':item.message.publish_time.isoformat() if item.message.publish_time else None}
                            messages.append(record); native_ack_ids.append(item.ack_id)
                        if client_ack:
                            pending = {'count': len(native_ack_ids)}
                            settlement_lock = threading.Lock()
                            def pubsub_settle(native_ack_id, confirm):
                                try:
                                    request = {'subscription': path, 'ack_ids': [native_ack_id]}
                                    if confirm: subscriber.acknowledge(request=request)
                                    else: subscriber.modify_ack_deadline(request={**request, 'ack_deadline_seconds': 0})
                                finally:
                                    with settlement_lock:
                                        pending['count'] -= 1
                                        closed = pending['count'] == 0
                                    if closed: subscriber.close()
                            for record, native_ack_id in zip(messages, native_ack_ids):
                                record['ackId'] = self.register_acknowledgement('pubsub', record['id'],
                                    lambda ack=native_ack_id: asyncio.to_thread(pubsub_settle, ack, True),
                                    lambda ack=native_ack_id: asyncio.to_thread(pubsub_settle, ack, False))
                            if (scope := ctx.get('_deliveryScope')) is not None:
                                self.track_delivery(scope, {'ackIds': [record['ackId'] for record in messages]}, managed=True)
                            handed_off = bool(native_ack_ids)
                        else:
                            if response.received_messages: subscriber.acknowledge(request={'subscription':path,'ack_ids':[item.ack_id for item in response.received_messages]})
                        first = messages[0] if messages else {}
                        return {'subscription':path,'MessageID':first.get('messageId'),'PublishTime':first.get('publishTime'),'Data':first.get('data'),'Attributes':first.get('attributes',{}),'AckID':first.get('ackId'),'ackId':first.get('ackId'),'messages':messages,'count':len(messages)}
                    finally:
                        if not handed_off: subscriber.close()
                return await asyncio.to_thread(receive_pubsub)
            publish_timeout = max(1.0, float(cfg.get('publishTimeout', 60) or 60))
            # Execution bookkeeping changes on every job and must never be
            # part of the publisher fingerprint. Including it prevented gRPC
            # channel reuse and paid TLS/authentication startup on each send.
            publish_config = {key: value for key, value in rcfg.items() if not str(key).startswith('_')}
            publish_config.update({
                'projectId': cfg.get('projectId') or rcfg.get('projectId'),
                'enableMessageOrdering': bool(cfg.get('orderingKey')),
                'batchMaxMessages': int(cfg.get('batchMaxMessages') or rcfg.get('batchMaxMessages') or 100),
                'batchMaxBytes': int(cfg.get('batchMaxBytes') or rcfg.get('batchMaxBytes') or 1048576),
                'batchDelayThresholdMilliseconds': publisher_batch_delay(cfg, rcfg),
                'flowControlMaxMessages': int(cfg.get('flowControlMaxMessages') or rcfg.get('flowControlMaxMessages') or 1000),
                'flowControlMaxBytes': int(cfg.get('flowControlMaxBytes') or rcfg.get('flowControlMaxBytes') or 10485760),
            })
            raw = payload if isinstance(payload, bytes) else (payload.encode() if isinstance(payload, str) else json.dumps(payload).encode())

            def publish_pubsub():
                """Enqueue on the persistent batched publisher by default."""
                worker_started = perf_counter()
                publisher, one_shot = self._publisher('pubsub', publish_config, lambda: create_pubsub_client(pubsub_v1.PublisherClient, publish_config))
                try:
                    path = str(destination) if str(destination).startswith('projects/') else publisher.topic_path(project_id, destination)
                    try:
                        from google.api_core.retry import Retry
                        publish_future = publisher.publish(
                            path, raw, ordering_key=str(cfg.get('orderingKey', '')),
                            retry=Retry(deadline=publish_timeout),
                            timeout=publish_timeout, **attributes,
                        )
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
                                publish_future.add_done_callback(lambda future: future.exception())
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
        if not mappings: return {}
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
        def plan(entries, prefix, owner):
            parents = [path for path, expression in entries.items() if structure(expression)]
            roots = [path for path in parents if not any(path.startswith(parent + '.') for parent in parents if parent != path)]
            fields = []
            for path, expression in entries.items():
                if any(path.startswith(parent + '.') for parent in roots): continue
                children = {key[len(path) + 1:]: value for key, value in entries.items() if key.startswith(path + '.')} if loop(expression) else {}
                fields.append((path, expression, children))
            return roots, fields

        def evaluate(entries, context, prefix='', owner=None):
            result = {}
            key = (prefix, owner)
            if key not in plans:
                plans[key] = plan(entries, prefix, owner)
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
                    present, values = self.input_mapping_source(source, context, omit_missing=expression.get('omitMissing'))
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
                            elif re.fullmatch(r'[\w@#-]+(?:\.[\w@#-]+)*', by):
                                key = get_path(item, by)
                            else:
                                key = self.mapping_value(by, scope_context(context, source_path, item, None, None, position, source_parent))
                            grouped.setdefault(mapping_group_identity(key), (key, []))[1].append(item)
                        iterations = [(items[0], items, key) for key, items in grouped.values()]
                    def sort_key(key_expression, iteration, position):
                        if cancelled and cancelled(): raise asyncio.CancelledError
                        if re.fullmatch(r'[\w@#-]+(?:\.[\w@#-]+)*', key_expression):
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
                            result_items.append(evaluate(children, scoped, full, scope))
                        else:
                            result_items.append(copy.deepcopy({'key': str(key), 'items': group} if grouped_loop else item))
                    return True, result_items
                # Detach source values once. Parent loops assemble already isolated results.
                include, value = self.evaluate_mapping(expression, context)
                return include, copy.deepcopy(value) if isinstance(value, (dict, list, tuple)) else value

            for path, expression, children in fields:
                include, value = render(path, expression, children, owner)
                if include: self.assign_path(result, path, value)
            for rule in roots_by_parent.get(owner, ()):
                if not rule.get('enabled', True) or not rule['target'].startswith(prefix) or not (rule.get('select') or rule.get('source')): continue
                path = rule['target'][len(prefix):]
                if not path or any(path.startswith(parent + '.') for parent in roots): continue
                full = rule['target'] + '.'
                children = {child['target'][len(full):]: {**child, '$rule':child.get('operator') or 'direct'}
                            for child in children_by_id.get(rule['occurrenceId'], ()) if child['target'].startswith(full) and child.get('enabled', True)}
                include, values = render(path, {**rule, '$rule':rule.get('operator') or 'for-each'}, children, rule['occurrenceId'])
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
                return re.sub(r'\$\{[^}]+\}', lambda m: str(self.resolve(m[0], ctx)), expression)
        return self.resolve(expression, ctx)

    @staticmethod
    def scoped_mapping_reference(path, ctx, missing=None):
        for source, item in reversed(ctx.get('_mappingSourcePaths', ())):
            relative = _relative_path(path, source) if source else None
            if relative is not None:
                return True, get_path(item, relative, missing)
        return False, missing

    def input_mapping_source(self, expression, ctx, *, omit_missing=False):
        if isinstance(expression, str):
            reference = re.fullmatch(r'\$\{([^}]+)\}', expression.strip())
            if reference and (omit_missing or '[' in reference[1]):
                path = reference[1]
                missing = object()
                scoped, value = self.scoped_mapping_reference(path, ctx, missing)
                if not scoped:
                    head = re.split(r'[.\[]', path, maxsplit=1)[0]
                    if head not in ('input', 'last', 'vars', 'properties', 'activities', 'context', 'tasks', 'attributes'):
                        path = 'activities.' + head + '.output' + path[len(head):]
                    value = get_path(ctx, path, missing)
                return (not omit_missing, None) if value is missing else (True, value)
        return True, self.mapping_value(expression, ctx)

    def evaluate_mapping(self, expression, ctx) -> tuple[bool, Any]:
        """Evaluate the structured mapping statements used by every activity Input tab."""
        if not isinstance(expression, dict) or '$rule' not in expression:
            return True, self.mapping_value(expression, ctx)
        rule = str(expression.get('$rule', '')).lower()
        source_expression = expression.get('select') or expression.get('source')
        if rule == 'if':
            if not self.condition(expression.get('condition', ''), ctx): return False, None
            return True, self.mapping_value(source_expression, ctx)
        if rule == 'when-otherwise':
            if self.condition(expression.get('condition', ''), ctx): return True, self.mapping_value(source_expression, ctx)
            return True, self.mapping_value(expression.get('otherwise'), ctx)
        if rule == 'choose':
            branches = expression.get('whens') or []
            if not branches and isinstance(expression.get('source'), str):
                try: branches = json.loads(expression['source'])
                except (TypeError, ValueError, json.JSONDecodeError): branches = []
            for branch in branches:
                if self.condition(branch.get('condition', ''), ctx): return True, self.mapping_value(branch.get('source'), ctx)
            if 'otherwise' not in expression: return False, None
            return True, self.mapping_value(expression['otherwise'], ctx)
        if 'constant' in expression:
            present, source = True, expression['constant']
        else:
            present, source = self.input_mapping_source(source_expression, ctx, omit_missing=expression.get('omitMissing'))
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
            path = reference.group(1)
            scoped, value = self.scoped_mapping_reference(path, ctx)
            if scoped: return value
            root = re.split(r'[.\[]', path, maxsplit=1)[0]
            if root in ('input', 'last', 'vars', 'properties', 'activities', 'tasks', 'context', 'attributes'):
                return get_path(ctx, path)
            return get_path(ctx.get('activities', {}), root + '.output' + path[len(root):])
        literal, parsed = parse_literal(text)
        if parsed: return literal
        if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
            return ast.literal_eval(text)
        if re.fullmatch(r'[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?', text): return float(text) if any(char in text for char in '.eE') else int(text)
        if text.lower() in ('true()', 'true'): return True
        if text.lower() in ('false()', 'false'): return False
        if text.lower() in ('null', '()'): return None
        call = re.fullmatch(r'([\w:-]+)\((.*)\)', text, re.S)
        if not call: return self.resolve(text, ctx)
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

    def resolve(self, value, ctx):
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
        if isinstance(value, dict): return {key: copy.deepcopy(item) if key in ('openApiDocument','openApiReferenceDocuments') and not (isinstance(item,str) and re.fullmatch(r'\$\{[^}]+\}',item)) else self.resolve(item, ctx) for key, item in value.items()}
        if isinstance(value, list): return [self.resolve(item, ctx) for item in value]
        if isinstance(value, str) and value.startswith('__mina_constant__:'):
            try: return json.loads(value.split(':', 1)[1])
            except (TypeError, ValueError, json.JSONDecodeError): return value
        if value == '${last}': return ctx['last']
        if value == '${input}': return ctx['input']
        if value == '${properties}': return ctx['properties']
        if value == '${vars}': return ctx['vars']
        if isinstance(value, str) and value.startswith('${connections.') and value.endswith('}'):
            key = value[2:-1]
            if key in ctx.get('properties', {}):
                return ctx['properties'][key]
        if isinstance(value, str) and value.startswith('${properties.') and value.endswith('}'):
            return ctx['properties'].get(value[13:-1], '')
        if isinstance(value, str) and value.startswith('${') and value.endswith('}'):
            if '[' in value and re.search(r'\[\d+\]', value):
                exists, selected = self.input_mapping_source(value, ctx, omit_missing=True)
                return selected if exists else ''
            path = value[2:-1].split('.')
            if path[0] in ('input', 'last', 'vars', 'activities', 'tasks', 'context'):
                current = ctx.get(path[0], {})
                for part in path[1:]:
                    if isinstance(current, dict): current = current.get(part, '')
                    elif isinstance(current, list) and part.isdigit() and int(part) < len(current): current = current[int(part)]
                    else: return ''
                return current
            # Activity IDs are normalized display names, so mappings expose a
            # direct, readable output path: ${IDoc-Parser.SAPIDoc...}.
            record = ctx.get('activities', {}).get(path[0])
            if isinstance(record, dict):
                current = record.get('output', '')
                for part in path[1:]:
                    if isinstance(current, dict): current = current.get(part, '')
                    elif isinstance(current, list) and part.isdigit() and int(part) < len(current): current = current[int(part)]
                    else: return ''
                return current
        if isinstance(value, str) and re.fullmatch(r'[\w:-]+\(.*\)', value.strip(), re.S):
            return self.evaluate_function_expression(value, ctx)
        if isinstance(value, str) and '${properties.' in value:
            return re.sub(r'\$\{properties\.([^}]+)\}', lambda match: str(ctx['properties'].get(match.group(1), '')), value)
        if isinstance(value, str) and len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            try: return ast.literal_eval(value)
            except (SyntaxError, ValueError): return value[1:-1]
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
        def invoke():
            function_name = str(cfg.get('function') or '').strip()
            if not function_name: raise RuntimeError('Python Invoke requires a function name')
            source, artifact = str(cfg.get('sourceCode') or ''), Path(str(cfg.get('artifactPath') or '')).expanduser()
            module_name = str(cfg.get('moduleName') or artifact.stem or 'mina_inline')
            if source:
                namespace = {'__name__': module_name}; exec(compile(source, f'<{module_name}>', 'exec'), namespace); function = namespace.get(function_name)
            elif artifact.suffix.lower() == '.py' and artifact.exists():
                spec = importlib.util.spec_from_file_location(module_name, artifact)
                if not spec or not spec.loader: raise RuntimeError(f'Cannot load Python module {artifact}')
                module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module); function = getattr(module, function_name, None)
            elif artifact.exists():
                sys.path.insert(0, str(artifact));
                try: module = __import__(module_name, fromlist=[function_name]); function = getattr(module, function_name, None)
                finally: sys.path.pop(0)
            else: raise RuntimeError('Python Invoke requires an existing .py/package artifact or inline source')
            if not callable(function): raise RuntimeError(f'Python function {module_name}.{function_name} was not found')
            parameters = cfg.get('parameters')
            if isinstance(parameters, list): result = function(*parameters)
            elif isinstance(parameters, dict): result = function(**parameters)
            else: result = function(cfg.get('payload', payload))
            return {'result': result, 'module': module_name, 'function': function_name}
        return await asyncio.wait_for(asyncio.to_thread(invoke), timeout=float(cfg.get('timeout') or 60))
