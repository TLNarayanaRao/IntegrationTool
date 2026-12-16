"""Small, dependency-light execution primitives for generated async tasks."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import copy
from contextlib import nullcontext
from datetime import datetime, timezone
from dataclasses import dataclass, field
from typing import Any
from .native.mapping_literals import mapped_boundary, parse_literal
from .observability import instrument
from .retry_policy import ActivityCircuits, CircuitPlan, RetryPlan, outbound_activity, payload_text, resolve_advanced_settings, retry_boolean
from .flow_intake import next_cron_time, timer_enabled
from time import perf_counter
from traceback import format_exception
from uuid import uuid4


REFERENCE = re.compile(r'^\$\{([^}]+)\}$')
_GROUP_LOCKS: dict[str, asyncio.Lock] = {}
_ACTIVITY_CIRCUITS = ActivityCircuits()
_BACKGROUND_CALLS: dict[asyncio.AbstractEventLoop, set[asyncio.Task]] = {}


def group_lock(name: str) -> asyncio.Lock:
    return _GROUP_LOCKS.setdefault(name, asyncio.Lock())


async def release_broker_deliveries(ctx):
    for settle in ctx.transport.pop('brokerDeliveries', {}).values():
        try:
            await settle(False)
        except Exception:
            logging.exception('Could not release an unconfirmed broker delivery')


async def settle_background_calls(*, cancel=False):
    loop = asyncio.get_running_loop()
    while pending := tuple(_BACKGROUND_CALLS.get(loop, ())):
        if cancel:
            for task in pending:
                task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)


def start_background_call(awaitable):
    loop = asyncio.get_running_loop()
    pending = _BACKGROUND_CALLS.setdefault(loop, set())
    task = loop.create_task(awaitable)
    pending.add(task)

    def forget(completed):
        pending.discard(completed)
        if not pending:
            _BACKGROUND_CALLS.pop(loop, None)

    task.add_done_callback(forget)


@dataclass(frozen=True)
class Reference:
    path: str


@dataclass(frozen=True)
class Template:
    parts: tuple[str | Reference, ...]


@dataclass
class Context:
    input: Any
    properties: dict[str, Any]
    resources: dict[str, Any]
    last: Any = None
    variables: dict[str, Any] = field(default_factory=dict)
    job_variables: dict[str, Any] = field(default_factory=dict)
    outputs: dict[str, Any] = field(default_factory=dict)
    output_owners: dict[str, str] = field(default_factory=dict)
    transactions: dict[str, Any] = field(default_factory=dict)
    transport: dict[str, Any] = field(default_factory=dict)
    attributes: dict[str, Any] = field(default_factory=dict)
    environment_name: str = 'local'
    error: Exception | None = None
    fault: dict | None = None
    task_variable_names: frozenset[str] = field(default_factory=frozenset)
    iteration_focus: dict = field(default_factory=dict)
    format_cursors: dict[str, Any] = field(default_factory=dict)
    file_batch_cursors: dict[str, Any] = field(default_factory=dict)
    task_id: str = ''
    activity_id: str = ''
    timing_run_id: str = ''

    def __post_init__(self) -> None:
        self.last = self.input

    def record(self, activity_id: str, result: Any) -> None:
        self.activity_id = activity_id
        self.last = result
        self.outputs[activity_id] = {'output': result}
        self.output_owners[activity_id] = self.task_id

    def forget_output(self, activity_id: str) -> None:
        if self.output_owners.get(activity_id) == self.task_id:
            self.outputs.pop(activity_id, None)
            self.output_owners.pop(activity_id, None)

    def begin_task_outputs(self, activity_ids: tuple[str, ...]) -> None:
        if self.output_owners:
            for activity_id in activity_ids:
                self.forget_output(activity_id)

    def publish_call_outputs(self, child: 'Context', baseline: dict) -> None:
        changes = {key: record for key, record in child.outputs.items() if record is not baseline.get(key)
                   and child.output_owners[key] != self.task_id and self.output_owners.get(key) != self.task_id}
        touched = {child.task_id, *(child.output_owners[key] for key in changes)} - {self.task_id}
        for key, owner in tuple(self.output_owners.items()):
            if owner in touched:
                self.outputs.pop(key, None)
                self.output_owners.pop(key)
        self.outputs.update(changes)
        self.output_owners.update({key: child.output_owners[key] for key in changes})

    def record_fault(self, activity_id: str, error: Exception) -> None:
        self.forget_output(activity_id)
        self.activity_id = activity_id
        self.error = error
        fault = {'type': getattr(error, 'fault_type', type(error).__name__),
                 'code': str(getattr(error, 'code', '') or ''), 'message': str(error),
                 'activityId': activity_id, 'details': getattr(error, 'details', {}) or {},
                 'stackTrace': ''.join(format_exception(type(error), error, error.__traceback__)),
                 'cause': getattr(error, 'cause', None)}
        self.last = self.fault = fault
        if 'error' not in self.task_variable_names:
            self.variables['error'] = fault

    def fork(self) -> 'Context':
        """Give a parallel branch its own flow values and shared output index."""
        child = Context(copy.deepcopy(self.input), self.properties, self.resources)
        child.last = copy.deepcopy(self.last)
        child.variables = copy.deepcopy(self.variables)
        child.job_variables = self.job_variables
        child.outputs = self.outputs
        child.output_owners = self.output_owners
        child.timing_run_id = self.timing_run_id
        child.transactions = self.transactions
        child.transport = self.transport
        child.attributes = dict(self.attributes)
        child.environment_name = self.environment_name
        child.task_id = self.task_id
        child.activity_id = self.activity_id
        child.error = self.error
        child.fault = self.fault
        child.task_variable_names = self.task_variable_names
        child.iteration_focus = dict(self.iteration_focus)
        return child


def lookup(path: str, ctx: Context) -> Any:
    # Environment properties are stored as flat keys so that property names
    # such as ``connections.sap.applicationServer`` remain valid Python
    # deployment configuration.  Studio permits both the explicit
    # ``${properties.<key>}`` form and the concise ``${<key>}`` form.  Check
    # the complete path before treating dots as object-navigation separators.
    if path in ctx.properties:
        return ctx.properties[path]
    head, _, rest = path.partition('.')
    if '[' in head:
        head = head.split('[', 1)[0]
        rest = path[len(head):]
    if head == 'properties' and rest in ctx.properties:
        return ctx.properties[rest]
    values = {'input': ctx.input, 'last': ctx.last, 'properties': ctx.properties,
              'vars': ctx.variables, 'activities': ctx.outputs, 'attributes': ctx.attributes,
              'context': {'error': ctx.fault}}
    value = values.get(head)
    if head not in values:
        if head in ctx.outputs: value = ctx.outputs[head].get('output')
        else: raise KeyError(f'Unknown expression root: {head}')
    if '[' in rest and re.search(r'\[\d+\]', rest):
        from .native.mapper import get_path

        missing = object()
        resolved = get_path(value, rest, missing)
        if resolved is missing:
            raise KeyError(f'Invalid indexed expression path: {path}')
        return resolved
    for part in rest.split('.') if rest else []:
        try:
            if isinstance(value, dict): value = value[part]
            elif isinstance(value, (list, tuple)): value = value[int(part)]
            else: value = getattr(value, part)
        except (KeyError, IndexError, AttributeError, ValueError) as error:
            if head == 'properties':
                raise KeyError(f'Missing property {rest!r} in environment {ctx.environment_name!r}') from error
            raise
    return value


def resolve(value: Any, ctx: Context) -> Any:
    if isinstance(value, Reference): return lookup(value.path, ctx)
    if isinstance(value, Template): return ''.join(str(resolve(part, ctx)) for part in value.parts)
    if isinstance(value, str):
        if value.startswith('__mina_constant__:'):
            return json.loads(value.split(':', 1)[1])
        match = REFERENCE.fullmatch(value)
        if match: return lookup(match.group(1), ctx)
        return re.sub(r'\$\{([^}]+)\}', lambda item: str(lookup(item.group(1), ctx)), value)
    if isinstance(value, dict): return {key: copy.deepcopy(child) if key in ('openApiDocument','openApiReferenceDocuments') and not isinstance(child,Reference) and not (isinstance(child,str) and REFERENCE.fullmatch(child)) else resolve(child, ctx) for key, child in value.items()}
    if isinstance(value, list): return [resolve(child, ctx) for child in value]
    return value


def mapping_expression(value: Any) -> Any:
    """Keep field references symbolic until the mapper enters its loop scope."""
    if isinstance(value, Reference): return '${' + value.path + '}'
    if isinstance(value, Template): return ''.join(str(mapping_expression(part)) for part in value.parts)
    if isinstance(value, dict): return {key: mapping_expression(child) for key, child in value.items()}
    if isinstance(value, list): return [mapping_expression(child) for child in value]
    return value


def mapping_document(ctx: Context) -> dict:
    return {**(ctx.last if isinstance(ctx.last, dict) else {}), 'input': ctx.input,
            'last': ctx.last, 'properties': ctx.properties, 'vars': ctx.variables, 'activities': ctx.outputs,
            'attributes': ctx.attributes, '_iterationFocus': ctx.iteration_focus, 'context': {'error': ctx.fault,
                'taskId': ctx.task_id, 'activityId': ctx.activity_id, 'environment': ctx.environment_name}}


def assign_path(target: dict, path: str, value: Any) -> None:
    parts = path.split('.')
    cursor = target
    for part in parts[:-1]:
        cursor = cursor.setdefault(part, {})
    cursor[parts[-1]] = value


def resolve_sap_connection(raw: dict, ctx: Context) -> dict:
    """Resolve only active SNC fields; never suppress missing active mappings."""
    connection_type = str(resolve(raw.get('connectionType', 'dedicated'), ctx) or 'dedicated').strip().lower()
    snc_mode = resolve(raw.get('sncMode', ''), ctx)
    snc_enabled = connection_type in {'snc', 'sncwithlogongroup'} or str(snc_mode).strip().lower() not in {'', '0', 'false', 'none', 'off'}
    snc_fields = {'sncPartnerName', 'sncLibraryPath', 'sncMyName', 'sncQop',
                  'snc_partnername', 'snc_lib', 'snc_myname', 'snc_qop'}
    active = {key: value for key, value in raw.items() if snc_enabled or key not in snc_fields}
    active['connectionType'] = connection_type
    if 'sncMode' in active: active['sncMode'] = snc_mode if snc_enabled else ''
    return resolve(active, ctx)


def mapped(config: dict, ctx: Context) -> dict:
    entries = config.get('inputMappings') or {}
    occurrences = entries.get('$occurrences')
    has_active_copy = isinstance(occurrences, list) and any(
        isinstance(rule, dict) and rule.get('duplicateOf') and rule.get('enabled', True)
        and (rule.get('select') or rule.get('source')) for rule in occurrences)
    group_focus = bool(ctx.iteration_focus)
    if has_active_copy or any(group_focus and isinstance(value, str) and re.match(r'^\.{1,2}(?:[/\[]|$)', value.strip()) or
           isinstance(value, dict) and '$rule' in value or
           isinstance(value, (str, Template)) and re.match(r'[\w:-]+\(', str(mapping_expression(value)).strip())
           for value in entries.values()):
        from .native.mapper import INPUT_OCCURRENCES, activity_occurrence_rules, execute as execute_mapping, is_loop_focus_expression
        rules = []
        for path, value in entries.items():
            if path == INPUT_OCCURRENCES: continue
            if isinstance(value, dict) and '$rule' in value:
                rule = mapping_expression(value)
                rule = {**rule, 'operator': rule['$rule']}
            elif isinstance(value, (Reference, Template)) or isinstance(value, str) and (
                    value.startswith('${') or is_loop_focus_expression(value) or re.match(r'[\w:-]+\(', value.strip()) or
                    len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'")):
                rule = {'source': mapping_expression(value)}
                if has_active_copy and isinstance(value, Template): rule['inputTemplate'] = True
            else:
                literal, parsed = parse_literal(value)
                rule = {'constant': literal if parsed else resolve(value, ctx)}
            rules.append({**rule, 'target': path})
        if has_active_copy: rules.extend(mapping_expression(rule) for rule in activity_occurrence_rules(entries))
        return execute_mapping(mapping_document(ctx), rules, {'validateOutput': False, 'nullPolicy': 'keep', 'inputMappingSemantics': True,
            'lookupTables': config.get('lookupTables') or {}, 'customFunctions': config.get('customFunctions') or ctx.attributes.get('customFunctions', [])})
    result = {}
    for path, expression in entries.items():
        if path == '$occurrences': continue
        literal, parsed = parse_literal(expression)
        value = literal if parsed else resolve(expression, ctx)
        assign_path(result, path, value)
    return result


def condition(expression: Any, ctx: Context, bw_xpath=None) -> bool:
    if bw_xpath is not None:
        from .native.mapper_xml import bw_transition_condition
        return bw_transition_condition(expression, bw_xpath, lambda path: lookup(path, ctx), ctx.properties)
    from .native.mapper import execute as execute_mapping
    # Use the same scope-aware expression engine as field mappings. Values are
    # resolved before comparison, never interpolated into executable Python.
    result = execute_mapping(mapping_document(ctx), [dict(target='passed', operator='if', condition=expression, constant=True)], {'validateOutput': False, 'customFunctions': ctx.attributes.get('customFunctions', [])})
    return bool(result.get('passed'))


def choose_transition(edges: list[dict], source: str, ctx: Context, error: Exception | None = None) -> str | None:
    outgoing = [edge for edge in edges if edge['source'] == source]
    if error is not None:
        return next((edge['target'] for edge in outgoing if edge.get('type') == 'error'), None)
    conditional = [edge for edge in outgoing if edge.get('type') == 'success_condition']
    for edge in conditional:
        if condition(edge.get('condition'), ctx):
            return edge['target']
    otherwise = next((edge['target'] for edge in outgoing if edge.get('type') == 'success_no_match'), None)
    success = next((edge['target'] for edge in outgoing if edge.get('type') in ('success', None)), None)
    return (otherwise or success) if conditional else (success or otherwise)


@instrument('mina.activity', lambda kind, raw, ctx, activity_id, name: {
    'mina.activity.id': activity_id, 'mina.activity.type': kind, 'mina.mode': 'direct',
})
async def execute_with_policy(kind: str, raw: dict, ctx: Context, activity_id: str, name: str) -> Any:
    if not os.environ.get('MINA_DEPLOYMENT_ID'):
        return await _execute_with_policy(kind, raw, ctx, activity_id, name)
    started = perf_counter()
    failed = True
    try:
        result = await _execute_with_policy(kind, raw, ctx, activity_id, name)
        failed = False
        return result
    finally:
        emit_activity_timing(kind, raw.get('operation'), ctx, activity_id, name, started, failed)


def emit_activity_timing(kind, operation, ctx, activity_id, name, started, failed=False, event=False):
    if os.environ.get('MINA_DEPLOYMENT_ID'):
        if not ctx.timing_run_id:
            ctx.timing_run_id = uuid4().hex
        logging.getLogger('mina.python.timing').log(logging.ERROR if failed else logging.INFO, '%s', json.dumps({
            'kind': 'event' if event else 'activity', 'activityId': activity_id,
            'activityName': name, 'activityType': kind, 'taskId': ctx.task_id, 'operation': operation or kind,
            'time': datetime.now(timezone.utc).isoformat(), 'level': 'ERROR' if failed else 'INFO',
            'correlationId': ctx.timing_run_id,
            'durationMs': round((perf_counter() - started) * 1000, 3),
        }, separators=(',', ':')))


async def _execute_with_policy(kind: str, raw: dict, ctx: Context, activity_id: str, name: str) -> Any:
    policy = resolve(raw.get('errorPolicy') or {}, ctx)
    operation = raw.get('operation', '')
    outbound = outbound_activity(kind, operation)
    advanced = resolve_advanced_settings(raw.get('advanced') or {}, ctx.properties, outbound, policy,
                                         lambda value: resolve(value, ctx), inherit_enabled=kind != 'basic')
    log_payload = retry_boolean(advanced.get('logPayload'))
    retry = RetryPlan(outbound, advanced, policy)
    circuit = CircuitPlan(kind, operation, advanced)
    if circuit.enabled:
        key = (ctx.environment_name, ctx.task_id, activity_id, kind, operation)

        def circuit_event(state):
            logging.log(logging.INFO if state == 'closed' else logging.WARNING, '%s circuit %s', name, state)
    started = perf_counter()
    if log_payload and logging.getLogger().isEnabledFor(logging.INFO):
        logging.info('%s input payload: %s', name, payload_text(ctx.last))
    for attempt in range(retry.count + 1):
        ticket = None
        try:
            if raw.get('outputName') in raw.get('_protectedTaskVariables', ()):
                raise ValueError('Use Assign to update a declared Task Variable')
            with _ACTIVITY_CIRCUITS.attempt(key, circuit, circuit_event) if circuit.enabled else nullcontext() as ticket:
                result = await execute(kind, raw, ctx, activity_id, name)
            if raw.get('outputName'): ctx.variables[str(raw['outputName'])] = result
            if log_payload and logging.getLogger().isEnabledFor(logging.INFO):
                logging.info('%s output payload: %s', name, payload_text(result))
            return result
        except Exception as error:
            delay = None if ticket and ticket.stops_retry else retry.delay(attempt, error, perf_counter() - started)
            if delay is not None:
                logging.warning('%s failed; retry %s of %s in %s seconds', name, attempt + 1, retry.count, delay)
                if delay: await asyncio.sleep(delay)
                if not retry.elapsed_limit or perf_counter() - started < retry.elapsed_limit:
                    continue
            fault = {'type': getattr(error, 'fault_type', type(error).__name__), 'description': str(error), 'activityId': activity_id}
            if retry_boolean(policy.get('includeInput', True)): fault['input'] = ctx.last
            if fault_variable := policy.get('outputVariable'):
                if fault_variable in raw.get('_protectedTaskVariables', ()):
                    logging.warning('%s skipped writing its error to Task Variable "%s". Use Assign to update it.', name, fault_variable)
                else:
                    ctx.variables[fault_variable] = fault
            if policy.get('action') == 'ignore': return ctx.last
            if policy.get('action') == 'continue': return fault
            raise


async def execute(kind: str, raw: dict, ctx: Context, activity_id: str, name: str) -> Any:
    """Execute supported Python-native operations; never load Mina JSON or DSL."""
    # SAP tRFC confirmation is identified by the live listener delivery,
    # rather than a generic broker acknowledgement token.  A Confirm activity
    # placed after an IDoc Parser can therefore retain an editor-created
    # ``ackId`` mapping without attempting to resolve a field that SAP never
    # exposes.  This mirrors the regular runtime's early-confirm behaviour.
    sap_early_confirm = (
        kind == 'confirm'
        and ctx.transport.get('technology') == 'sap'
        and ctx.transport.get('deliveryId')
        and ctx.transport.get('listenerKey')
    )
    ignored_confirm_handles = {'ackId', 'ackIds', 'acknowledgementHandle'} if sap_early_confirm else set()
    literal_keys = {'script', 'libraries', 'outputs', 'sourceSchema', 'targetSchema', 'targetSchemaText', 'sourceSchemaText', 'schemaText', '_dataFormatText', 'interfaceSchemaText', 'lookupTables', 'testCases', 'templateHistory', 'contractBaseline', 'xmlSource', 'xmlStylesheet', 'xmlNamespaces', 'xmlVariables', 'sourceTypeOverrides', 'sourceCoercions', 'xmlSchemaDocuments'}
    static_config = {
        key: value for key, value in raw.items()
        if key not in literal_keys and key not in {'inputMappings', 'mappings', 'customFunctions', 'advanced', 'errorPolicy'} and key not in ignored_confirm_handles
    }
    cfg = resolve(static_config, ctx)
    cfg.update({key: value for key, value in raw.items() if key in literal_keys})
    if raw.get('customFunctions'):
        cfg['customFunctions'] = raw['customFunctions']
        ctx.attributes['customFunctions'] = raw['customFunctions']
    input_mappings = {
        key: value for key, value in (raw.get('inputMappings') or {}).items()
        if key not in ignored_confirm_handles
    }
    resolved_input = mapped({'inputMappings': input_mappings, 'customFunctions': raw.get('customFunctions'), 'lookupTables': raw.get('lookupTables')}, ctx)
    if kind == 'json': cfg['_mappedInput'] = resolved_input
    for key, value in resolved_input.items():
        cfg[key] = value
    operation = str(cfg.get('operation') or '')
    if kind in ('start', 'end'):
        if kind == 'start': return mapped_boundary(resolved_input, 'payload', ctx.input, input_mappings)
        return mapped_boundary(resolved_input, 'result', ctx.last, input_mappings)
    if kind == 'catch': return ctx.fault or ctx.last
    # CAPABILITY timer START
    if kind == 'timer':
        now = datetime.now(timezone.utc)
        run_once = timer_enabled(cfg.get('runOnceOnLocalStart', True)) and ctx.environment_name.lower() == 'local'
        mode = str(cfg.get('scheduleMode') or 'dateTime').strip().lower()
        if run_once:
            scheduled, trigger_mode = now, 'local-run-once'
        elif mode == 'cron':
            scheduled, trigger_mode = next_cron_time(str(cfg.get('cronExpression') or ''), now), 'cron'
        else:
            raw_time = str(cfg.get('scheduledDateTime') or '')
            if not raw_time: raise ValueError('Scheduler needs a date/time or a local Run once setting')
            scheduled = datetime.fromisoformat(raw_time.replace('Z', '+00:00'))
            if scheduled.tzinfo is None: scheduled = scheduled.astimezone()
            scheduled, trigger_mode = scheduled.astimezone(timezone.utc), 'dateTime'
        delay = max(0.0, (scheduled - now).total_seconds())
        if delay: await asyncio.sleep(delay)
        return {'scheduledTime': scheduled.isoformat(), 'actualTime': datetime.now(timezone.utc).isoformat(),
                'sequence': 1, 'triggerMode': trigger_mode, 'payload': ctx.last}
    # CAPABILITY timer END
    # CAPABILITY confirm START
    if kind == 'confirm':
        delivery = ctx.transport
        previous = ctx.last if isinstance(ctx.last, dict) else {}
        handles = cfg.get('ackIds') or cfg.get('ackId') or cfg.get('acknowledgementHandle')
        if not sap_early_confirm and not handles and not (input_mappings.keys() & {'ackIds', 'ackId', 'acknowledgementHandle'}):
            handles = previous.get('ackIds') or previous.get('ackId') or previous.get('AckID')
        handles = [str(handle) for handle in (handles if isinstance(handles, list) else [handles]) if handle]
        if pending := delivery.get('brokerDeliveries'):
            if not handles:
                if cfg.get('failIfMissing', True): raise RuntimeError('Confirm Message requires an active acknowledgement handle')
                return {'confirmed': False, 'count': 0, 'ackIds': []}
            if len(set(handles)) != len(handles) or any(handle not in pending for handle in handles):
                raise RuntimeError('Confirm Message acknowledgement handle does not match the active delivery')
            for handle in handles:
                await pending.pop(handle)(True)
            return {'confirmed': True, 'count': len(handles), 'ackIds': handles}
        delivery_id, listener_key = delivery.get('deliveryId'), delivery.get('listenerKey')
        if not delivery_id or not listener_key:
            if cfg.get('failIfMissing', True): raise RuntimeError('Confirm Message requires an active acknowledgement handle')
            return {'confirmed': False, 'count': 0}
        if handles and handles != [str(delivery_id)]:
            raise RuntimeError('Confirm Message acknowledgement handle does not match the active delivery')
        if delivery.get('completed'): raise RuntimeError('Delivery was already confirmed')
        from . import connectors
        if delivery.get('technology') == 'sap':
            await connectors.settle_sap_delivery(delivery, True)
        else:
            connectors.acknowledge_jms(listener_key, delivery_id, True)
        delivery['completed'] = True
        return {'confirmed': True, 'count': 1, 'ackIds': [str(delivery_id)]}
    # CAPABILITY confirm END
    # CAPABILITY faults START
    if kind in {'throw', 'rethrow'}:
        from .native.faults import MinaFault, configured_fault

        if kind == 'throw':
            raise configured_fault(cfg)
        if ctx.error:
            raise ctx.error
        raise MinaFault('Rethrow requires an active caught exception', fault_type='RethrowException')
    # CAPABILITY faults END
    # CAPABILITY log START
    if kind == 'log':
        level = str(cfg.get('level') or 'INFO').upper()
        message = cfg.get('message') or f'{name} payload'
        payload = cfg.get('payload', ctx.last)
        logging.log(getattr(logging, level, logging.INFO), '%s%s', message,
                    f' | payload={json.dumps(payload, default=str)}' if cfg.get('includePayload') else '')
        return ctx.last
    # CAPABILITY log END
    # CAPABILITY basic START
    if kind == 'basic':
        if operation in {'watermark_read', 'watermark_save'}:
            from .native.watermark_state import execute as execute_watermark
            return await asyncio.to_thread(execute_watermark, operation, cfg)
        if operation in {'compress_payload', 'decompress_payload', 'transcode_payload_text', 'pack_zip_payload', 'unpack_zip_payload'}:
            from .native.payload_codecs import execute as execute_payload_codec
            return await asyncio.to_thread(execute_payload_codec, operation, cfg, cfg.get('payload', ctx.last))
        if operation in {'edi_parse', 'edi_render', 'edi_ack_create', 'edi_ack_read', 'as2_send', 'as2_receive', 'as2_receipt', 'as2_lookup', 'as2_mdn_receive', 'as2_mdn_deliver'}:
            from .native.trading_partner import execute as execute_partner
            partner = ctx.resources.get(cfg.get('resourceId'))
            profile = resolve(partner.config, ctx) if partner and partner.type == 'trading_partner' else None
            return await asyncio.to_thread(execute_partner, operation, cfg, cfg.get('payload', ctx.last),
                                           cfg.get('resourceId') if profile is not None else '', profile)
        if operation in {'s3_list', 's3_get', 's3_put', 's3_event', 'sqs_send', 'sqs_receive', 'sqs_ack', 'cdc_receive', 'cdc_ack'}:
            from .native.platform_connectors import execute as execute_platform
            return await asyncio.to_thread(execute_platform, operation, cfg, cfg.get('payload', ctx.last))
        if operation in {'asyncapi_validate', 'cloudevent_encode', 'cloudevent_decode'}:
            from .native.event_contracts import execute as execute_contract
            return await asyncio.to_thread(execute_contract, operation, cfg, cfg.get('payload', ctx.last))
        if operation in {'deduplicate', 'message_receipt', 'replay_messages', 'aggregate_messages', 'split_records'}:
            from .native.message_state import operate
            return await asyncio.to_thread(operate, operation, cfg, cfg.get('payload', ctx.last))
        if operation == 'empty': return ctx.last
        if operation in {'assign', 'get_process_variable'}:
            from .native.variable_state import access_task_variable
            from .config import SCHEMAS
            return access_task_variable(operation, cfg, ctx.variables, ctx.last, raw.get('_taskVariableTypes', {}),
                                        raw.get('_taskVariableSchemas'), SCHEMAS)
        if operation == 'sleep':
            duration = float(cfg.get('duration') or 0)
            unit = str(cfg.get('unit') or 'milliseconds')
            seconds = duration * (60 if unit == 'minutes' else 1 if unit == 'seconds' else .001)
            await asyncio.sleep(max(0, seconds))
            return {'sleptMilliseconds': round(seconds * 1000), 'payload': ctx.last}
        if operation == 'checkpoint':
            from uuid import uuid4
            return {'checkpointId': str(uuid4()), 'name': str(cfg.get('checkpointName') or name),
                    'timestamp': datetime.now(timezone.utc).isoformat(), 'activityId': activity_id}
        if operation in {'get_shared_variable', 'set_shared_variable'}:
            from . import activities
            from .registry import TASK_DETAILS
            entry = TASK_DETAILS.get(ctx.task_id)
            origin = (entry[3] or {}) if entry else {}
            return activities.shared_variable(operation, cfg, ctx, origin.get('alias'))
        if operation == 'external_command':
            from . import activities
            return await activities.external_command(cfg)
    # CAPABILITY basic END
    # CAPABILITY mapper START
    if kind == 'mapper':
        if retry_boolean(cfg.get('streamEnabled', False)):
            from .native.transform_engine import execute_activity_async
            from .config import SCHEMAS
            plan = await execute_activity_async({**cfg, 'mappings': mapping_expression(raw.get('mappings') or [])}, ctx.last, ctx.attributes, ctx.variables, [vars(a) | {'id': key} for key, a in SCHEMAS.items()], kind='mapper', mapping_context=mapping_document(ctx))
            return plan['output']
        from .native.mapper import execute_async as execute_mapping_async
        rules = mapping_expression(raw.get('mappings') or [])
        return await execute_mapping_async(mapping_document(ctx), rules, cfg)
    # CAPABILITY mapper END
    # CAPABILITY call_task START
    if kind == 'call_task':
        from unicodedata import normalize
        from .registry import TASKS, TASK_DETAILS
        reference = str(cfg.get('dynamicTaskId') or cfg.get('taskId') or '').strip()
        caller_origin = TASK_DETAILS[ctx.task_id][3] if ctx.task_id in TASK_DETAILS else None
        def visible(entry):
            _, _, kind, origin = entry
            return kind == 'subtask' and (not origin or origin.get('public') or
                (caller_origin and caller_origin['alias'] == origin['alias']))
        if reference in TASK_DETAILS and visible(TASK_DETAILS[reference]):
            target = reference
        else:
            def key(value):
                return '/'.join(normalize('NFKC', '-'.join(part.split())).lower() for part in value.split('/'))
            matches = [identity for identity, entry in TASK_DETAILS.items()
                       if visible(entry) and key(f'{entry[1]}/{entry[0]}' if '/' in reference else entry[0]) == key(reference)]
            if len(matches) != 1:
                raise RuntimeError(f'Sub Task {reference!r} was not found')
            target = matches[0]
        fallback = ctx.last if isinstance(ctx.last, dict) else {'value': ctx.last}
        child = Context(mapped_boundary(resolved_input, 'payload', fallback, input_mappings), ctx.properties, ctx.resources)
        child.timing_run_id = ctx.timing_run_id
        child.environment_name = ctx.environment_name
        if cfg.get('spawn'):
            async def run_detached():
                try:
                    await TASKS[target](child)
                except Exception:
                    logging.exception('Spawned subtask %s failed', target)
                finally:
                    await release_broker_deliveries(child)

            start_background_call(run_detached())
            return {'spawned': True, 'taskId': target}
        child.transport['brokerDeliveries'] = ctx.transport.setdefault('brokerDeliveries', {})
        target_origin = TASK_DETAILS[target][3]
        expose_outputs = not target_origin or caller_origin and caller_origin.get('alias') == target_origin.get('alias')
        if expose_outputs:
            baseline = dict(ctx.outputs)
            child.outputs = dict(baseline)
            child.output_owners = dict(ctx.output_owners)
        child.job_variables = ctx.job_variables
        try:
            result = await TASKS[target](child)
            # Call Sub Task exposes the same output envelope as Studio Run.
            return result if isinstance(result, dict) else {'result': result}
        finally:
            if expose_outputs:
                ctx.publish_call_outputs(child, baseline)
    # CAPABILITY call_task END
    # CAPABILITY file START
    if kind == 'file':
        from . import activities
        from .native.file_operations import run_io
        if operation.startswith('read_batch_'):
            from .native.file_batches import read_file_batch
            return await run_io(read_file_batch, operation, cfg, ctx.file_batch_cursors, activity_id)
        return await run_io(activities.file_activity, operation, cfg, ctx.last)
    # CAPABILITY file END
    # CAPABILITY data_formats START
    if kind in {'xml', 'json', 'flat', 'avro'}:
        from . import activities
        from .config import SCHEMAS
        cfg['_formatSchemaAssets'] = [(asset.source_path or asset.name, asset.content) for asset in SCHEMAS.values()
                                      if (asset.source_path or asset.name).lower().endswith('.xsd')]
        if kind == 'avro':
            cfg['_avroSchemaAssets'] = {**{asset.name: asset.content for asset in SCHEMAS.values()},
                                       **{schema_id: asset.content for schema_id, asset in SCHEMAS.items()}}
        return await activities.data_activity_async(kind, operation, cfg, ctx.last, ctx.format_cursors, activity_id)
    # CAPABILITY data_formats END
    # CAPABILITY excel START
    if kind == 'excel':
        from . import activities
        return await asyncio.to_thread(activities.excel_read, cfg)
    # CAPABILITY excel END
    # CAPABILITY transfer START
    if kind in {'ftp', 'sftp'}:
        from . import activities
        resource_id = str(cfg.get('resourceId') or '')
        resource = ctx.resources.get(resource_id)
        if not resource or resource.type != kind: raise ValueError(f'{name} requires a shared {kind.upper()} connection')
        from .native.file_operations import run_io
        return await run_io(activities.transfer, kind, operation, resolve(resource.config, ctx), cfg)
    # CAPABILITY transfer END
    # CAPABILITY inbound_http START
    if kind == 'http_listener' or kind == 'rest' and operation == 'receiver' or kind == 'soap' and operation == 'service':
        return ctx.input
    # CAPABILITY inbound_http END
    # CAPABILITY http_client START
    if kind in {'http', 'rest', 'soap'}:
        from . import activities
        resource = ctx.resources.get(str(cfg.get('resourceId') or ''))
        connection = resolve(resource.config, ctx) if resource else {}
        request_cfg = dict(cfg)
        if kind == 'soap':
            request_cfg['method'] = 'POST'; request_cfg['body'] = cfg.get('envelope', ctx.last); request_cfg['bodyType'] = 'text'
            request_cfg['headers'] = {'Content-Type': cfg.get('contentType') or 'text/xml; charset=utf-8', **(cfg.get('headers') or {})}
            if cfg.get('soapAction'): request_cfg['headers']['SOAPAction'] = cfg['soapAction']
        response = await asyncio.to_thread(activities.http_request, request_cfg, connection)
        if cfg.get('operation') in ('sse_read', 'websocket_exchange', 'write_precondition'):
            return response
        return response['body'] if kind == 'http' and cfg.get('responseMode', 'payload') == 'payload' and not (cfg.get('RestInputRequest') is not None or cfg.get('requestModel') == 'tree') else response
    # CAPABILITY http_client END
    # CAPABILITY http_response START
    if kind == 'http_response':
        from .native.http_messages import response_message
        return {'sent': True, **response_message(cfg,ctx.last)}
    # CAPABILITY http_response END
    # CAPABILITY script_transform START
    if kind == 'script_transform':
        from .native.transform_engine import execute_activity_async
        from .config import SCHEMAS
        plan = await execute_activity_async(cfg, ctx.last, ctx.attributes, ctx.variables, [vars(a) | {'id': key} for key, a in SCHEMAS.items()])
        if plan['variables'].keys() & set(raw.get('_protectedTaskVariables', ())):
            raise ValueError('Use Assign to update a declared Task Variable')
        if plan['attributesChanged']: ctx.attributes = plan['attributes']
        ctx.variables.update(plan['variables'])
        return plan['output']
    # CAPABILITY script_transform END
    # CAPABILITY python START
    if kind == 'python':
        from . import activities
        return await activities.python_invoke(cfg, ctx.last)
    # CAPABILITY python END
    # CAPABILITY java START
    if kind == 'java':
        from .native.java_activity import java_invoke
        return await java_invoke(cfg, ctx.last)
    # CAPABILITY java END
    # CAPABILITY kafka START
    if kind == 'kafka':
        from . import connectors
        resource_id = str(cfg.get('resourceId') or '')
        resource = ctx.resources.get(resource_id)
        if not resource: raise ValueError(f'{name} requires a shared {kind} connection')
        connection = resolve(resource.config, ctx)
        return await connectors.kafka(operation, connection, cfg, ctx.last,
                                      **({'ctx': ctx} if cfg.get('confirmOnSuccess') else {}))
    # CAPABILITY kafka END
    # CAPABILITY pubsub START
    if kind == 'pubsub':
        from . import connectors
        resource_id = str(cfg.get('resourceId') or '')
        resource = ctx.resources.get(resource_id)
        if not resource: raise ValueError(f'{name} requires a shared Pub/Sub connection')
        return await connectors.pubsub(operation, resolve(resource.config, ctx), cfg, ctx.last, ctx=ctx)
    # CAPABILITY pubsub END
    # CAPABILITY sap START
    if kind == 'sap':
        from . import connectors
        resource_id = str(cfg.get('resourceId') or '')
        resource = ctx.resources.get(resource_id)
        if not resource or resource.type != 'sap':
            raise ValueError(f'{name} requires a shared SAP connection')
        connection = resolve_sap_connection(resource.config, ctx)
        source = str(cfg.get('messagingSource') or 'NoMessaging').strip().lower().replace(' ', '')
        if operation == 'idoc_listener' and source not in {'', 'nomessaging', 'direct', 'sapjcorfc/idoc_inbound_asynchronous'}:
            technology = {'ems': 'ems', 'jms': 'jms', 'kafka': 'kafka'}.get(source)
            if not technology: raise ValueError(f'Unsupported SAP IDoc messaging source: {cfg.get("messagingSource")}')
            broker_resource = ctx.resources.get(str(cfg.get('messagingResourceId') or ''))
            if not broker_resource or broker_resource.type != technology:
                raise ValueError(f'{name} requires a shared {technology.upper()} messaging connection')
            broker_connection = resolve(broker_resource.config, ctx)
            destination = cfg.get('messagingDestination') or cfg.get('destination') or cfg.get('topic')
            broker_cfg = {**cfg, 'destination': destination, 'topic': destination, 'maxMessages': 1}
            if technology == 'kafka': received = await connectors.kafka('receive', broker_connection, broker_cfg, ctx.last)
            else: received = await connectors.jms(technology, 'queue_receiver' if technology == 'ems' else 'receive_message', broker_connection, broker_cfg, ctx.last, ctx)
            messages = received.get('messages') if isinstance(received, dict) else []
            first = messages[0] if isinstance(messages, list) and messages else {}
            broker_payload = received.get('body') if technology in {'ems', 'jms'} else (first.get('data') if isinstance(first, dict) else first)
            properties = received.get('properties') or {}
            from .native.sap import SapAdapter
            sap_idoc = properties.get('SAPIDoc', {}) if isinstance(properties, dict) else {}
            return {**received, 'payload': broker_payload, 'SAPIDoc': SapAdapter._normalize_idoc_arrays(sap_idoc, {**connection, **cfg}), 'messagingSource': technology.upper()}
        return await connectors.sap(operation, connection, cfg, cfg.get('payload', ctx.last), ctx)
    # CAPABILITY sap END
    # CAPABILITY jms START
    if kind in {'ems', 'jms'}:
        from . import connectors
        resource_id = str(cfg.get('resourceId') or '')
        resource = ctx.resources.get(resource_id)
        if not resource or resource.type != kind: raise ValueError(f'{name} requires a shared {kind.upper()} connection')
        connection = resolve(resource.config, ctx)
        cfg['_activityId'] = activity_id
        return await connectors.jms(kind, operation, connection, cfg, cfg.get('data', cfg.get('message', ctx.last)), ctx)
    # CAPABILITY jms END
    # CAPABILITY jdbc START
    if kind == 'jdbc':
        from . import connectors
        resource_id = str(cfg.get('resourceId') or '')
        resource = ctx.resources.get(resource_id)
        if not resource or resource.type != 'jdbc':
            raise ValueError(f'{name} requires a shared JDBC connection')
        return await connectors.jdbc(resolve(resource.config, ctx), cfg, ctx.transactions.get(resource_id))
    # CAPABILITY jdbc END
    # CAPABILITY snowflake START
    if kind == 'snowflake':
        from . import connectors
        resource_id = str(cfg.get('resourceId') or '')
        resource = ctx.resources.get(resource_id)
        if not resource or resource.type != 'snowflake': raise ValueError(f'{name} requires a shared Snowflake connection')
        return await connectors.snowflake(operation, resolve(resource.config, ctx), cfg, ctx.last)
    # CAPABILITY snowflake END
    # CAPABILITY amqp START
    if kind == 'amqp':
        from . import connectors
        resource_id = str(cfg.get('resourceId') or '')
        resource = ctx.resources.get(resource_id)
        if not resource or resource.type != 'amqp': raise ValueError(f'{name} requires a shared AMQP connection')
        return await connectors.amqp(operation, resolve(resource.config, ctx), cfg, ctx.last, ctx=ctx)
    # CAPABILITY amqp END
    raise NotImplementedError(f'Raw Python operation is not implemented: {kind}/{operation}')
