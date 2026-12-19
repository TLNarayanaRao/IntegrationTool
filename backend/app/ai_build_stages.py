"""Compile the project-build success path into the standard integration stages."""
from __future__ import annotations

import json
import re

from .ai_activity_catalog import publication_operation
from .mapper import rewrite_references
from .retry_policy import outbound_activity


STAGES = ('Filters', 'Validations', 'Enrichment', 'Transformation', 'Publication')
ACTIVITY_ORDER = ('Router', 'Enrichment', 'Transformation', 'Publication')
STAGE_INSTRUCTIONS = ('Return the ordered success path in the entry task. Include source processing, lookups, transformation and publication in that order. '
                      'Parse the incoming request at most once. Reuse its parsed output in later steps. Use separate parsers only for distinct documents. '
                      'Use activity names and matching IDs with letters, digits, hyphens or underscores. '
                      'Studio generates the Router and Main tasks, the five stage calls, workbook gates and transport settlement locally. '
                      'Studio binds the transaction ID on Call Main. Omit any automatic transaction ID assignment from the proposed activities.')
PATH = r'[A-Za-z_@][\w@-]*(?:\.(?:[\w@-]+))*'
RULE_REF = rf'\$\{{(?:request|enrichment)(?:\.{PATH})?\}}'
RULE_TOKEN = re.compile(rf'''{RULE_REF}|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|>=|<=|!=|==|[=<>()]|\b(?:and|or|not|true|false|null)\b''', re.I)
COMPARISONS = {'=', '==', '!=', '<', '>', '<=', '>='}
INLINE_RULE = re.compile(r'^\s*(?:[-*]\s+)?(Filter when|Reject when)\s*:\s*(.*)$', re.I)
RULE_MESSAGE = re.compile(r'''"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|(=>)''')


def compile_condition(condition, location):
    if len(condition) > 512:
        raise ValueError(f'{location}: a condition may contain at most 512 characters.')
    offset = 0
    tokens = []
    has_reference = False
    for token in RULE_TOKEN.finditer(condition):
        if condition[offset:token.start()].strip():
            break
        value = token[0]
        if value.startswith('${'):
            if not re.fullmatch(RULE_REF, value):
                break
            has_reference = True
        offset = token.end()
        tokens.append(value)
    if condition[offset:].strip() or not has_reference:
        raise ValueError(f'{location}: use MINA comparisons with ${{request.field}} or ${{enrichment.field}}, literals, and/or/not.')

    cursor = 0

    def peek():
        return tokens[cursor].lower() if cursor < len(tokens) else ''

    def operand():
        nonlocal cursor
        if peek() in COMPARISONS | {'', 'and', 'or', 'not', '(', ')'}:
            raise ValueError('Expected a field or literal')
        cursor += 1

    def clause():
        nonlocal cursor
        while peek() == 'not':
            cursor += 1
        if peek() == '(':
            cursor += 1
            expression()
            if peek() != ')':
                raise ValueError('Expected a closing parenthesis')
            cursor += 1
        else:
            operand()
            if peek() in COMPARISONS:
                cursor += 1
                operand()

    def expression():
        nonlocal cursor
        clause()
        while peek() in ('and', 'or'):
            cursor += 1
            clause()

    try:
        expression()
        if cursor != len(tokens):
            raise ValueError(f'Unexpected token {tokens[cursor]}')
    except ValueError as error:
        raise ValueError(f'{location}: invalid condition: {error}.') from error
    # Normalize spacing around logical operators without changing quoted values.
    return ''.join((' ' if index and token != ')' and tokens[index - 1] != '(' else '') +
                   ('${input.' + token[2:] if token.startswith('${') else token)
                   for index, token in enumerate(tokens))


def inline_rules(requirement):
    """Separate locally compiled rule declarations from connector instructions."""
    from .ai_rule_inference import infer_line, infer_rule

    prompt, rules = [], []
    fenced = False
    for number, line in enumerate(requirement.splitlines(), 1):
        if line.lstrip().startswith('```'):
            fenced = not fenced
        match = None if fenced else INLINE_RULE.fullmatch(line)
        if not match:
            if fenced or line.lstrip().startswith('```'):
                prompt.append(line)
            else:
                remaining, inferred = infer_line(line, number)
                prompt.append(remaining)
                rules.extend(inferred)
            continue
        stage = 'Filters' if match[1].lower() == 'filter when' else 'Validations'
        declaration = match[2]
        separator = next((token for token in RULE_MESSAGE.finditer(declaration) if token[1]), None)
        expression = declaration[:separator.start()] if separator else declaration
        reason = declaration[separator.end():].strip()[:240] if separator else ''
        location = f'Requirement line {number} ({match[1]})'
        expression = expression.strip()
        if not expression:
            raise ValueError(f'{location}: enter a filter or validation condition.')
        if '${' not in expression:
            natural = 'Filter when ' if stage == 'Filters' else 'Reject when '
            try:
                stage, expression = infer_rule(natural + expression)
            except (ValueError, SyntaxError) as error:
                raise ValueError(f'{location}: {error}') from error
            location = f'Requirement line {number} (inferred rule)'
        rules.append((stage, compile_condition(expression, location), reason, location))
        prompt.append('')
    return '\n'.join(prompt).strip(), rules


def _rule_context(stage_rules):
    roots = set()

    def collect(reference):
        roots.add(reference[8:-1].partition('.')[0])
        return reference

    for rules in stage_rules.values():
        for condition, _ in rules:
            rewrite_references(condition, collect)
    return roots


def _step(id_, kind, config=None):
    return {'id': id_, 'name': id_, 'type': kind, 'config': config or {}, 'position': {'x': 80, 'y': 120}}


def _ref(id_, path=''):
    return '${activities.' + id_ + '.output' + ('.' + path if path else '') + '}'


def is_enrichment(item, requirement=''):
    from .ai_build_transports import OUTBOUND_REQUESTS

    operation = (item['type'], item['config'].get('operation'))
    if operation == ('jdbc', 'query'):
        return True
    if operation not in OUTBOUND_REQUESTS:
        return False
    name = item['name'].replace('-', ' ').replace('_', ' ')
    if re.search(r'\b(?:enrich(?:ment)?|look ?up)\b', name, re.I):
        return True
    return bool(re.search(r'\b(?:enrich(?:ment)?|look[ -]?up|supporting data)\b', requirement, re.I) and not
                re.search(r'\b(?:target\s+(?:protocol|url)|publish to|post to|send to)\b', requirement, re.I))


def _replace(value, root, replacement):
    if isinstance(value, dict):
        return {key: _replace(item, root, replacement) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace(item, root, replacement) for item in value]
    if isinstance(value, str) and root in value:
        def rewrite(item):
            path = item[2:-1]
            if path != root and not path.startswith((root + '.', root + '[')):
                return item
            # Subtask bindings use the runtime's zero-based dotted list offsets.
            suffix = re.sub(r'\[(0*[1-9]\d*)\]', lambda index: '.' + str(int(index[1]) - 1), path[len(root):])
            return '${' + replacement + suffix + '}'

        return rewrite_references(value, rewrite)
    return value


def _preserve_variable_reads(item, stage, assignments):
    config = item['config']
    for name, (owner, reference) in assignments.items():
        if owner != stage:
            config = _replace(config, f'vars.{name}', reference)
    item['config'] = config
    # Bind aliases to the actual result record for both Run and Debug. An
    # Assign Variable result exposes the stored value under `value`.
    assigned = config.get('variable') if item['type'] == 'basic' and config.get('operation') == 'assign' else None
    for name, owner, suffix in ((assigned, stage, '.value'), (config.get('outputName'), None, '')):
        if isinstance(name, str) and re.fullmatch(r'[\w@-]+', name.strip()):
            assignments[name.strip()] = (owner, f'activities.{item["id"]}.output{suffix}')


def _declared_paths(requirement, label):
    setting = re.search(rf'(?im)^\s*{label}\s*:\s*([^\r\n]+)', requirement)
    if not setting:
        return []
    paths = [item.strip(' \t`\"\'').removeprefix('$.') for item in setting[1].split(',')]
    if len(paths) > 24 or not all(re.fullmatch(PATH, path) for path in paths):
        raise ValueError(f'{label}: provide up to 24 comma-separated request field paths.')
    return list(dict.fromkeys(paths))


def _success_path(task):
    from .models import Activity, is_event_activity

    if task.get('groups') or any(edge.get('type', 'success') not in ('success','error') for edge in task['transitions']):
        raise ValueError(f'{task["name"]}: describe one ordered success path so the build can place activities in the six stages.')
    by_id = {node['id']: node for node in task['activities']}
    starts = [node for node in by_id.values() if is_event_activity(Activity.model_validate(node))]
    if len(starts) != 1:
        raise ValueError(f'{task["name"]}: the staged flow needs one listener or Start.')
    success = [e for e in task['transitions'] if e.get('type', 'success') == 'success']
    outgoing = {edge['source']: edge['target'] for edge in success}
    path, seen = [], set()
    current = starts[0]
    while current and current['id'] not in seen:
        path.append(current)
        seen.add(current['id'])
        current = by_id.get(outgoing.get(current['id']))
    detached = set(by_id).difference(seen)
    handlers = [node for node in task['activities'] if node['id'] in detached]
    handler_edges = [item for item in task['transitions'] if item['source'] in detached or item['type'] == 'error']
    if (current or len(outgoing) != len(success) or any(e['target'] not in detached for e in handler_edges)
            or any(node['type'] not in ('catch', 'throw', 'rethrow', 'log', 'end', 'http_response') for node in handlers)
            or path[-1]['type'] not in ('end', 'http_response')):
        raise ValueError(f'{task["name"]}: the staged flow needs one connected success path to End or HTTP Send Response.')
    return path, handlers, handler_edges


BROKER_ACKNOWLEDGEMENTS = {
    ('ems', 'queue_receiver'), ('ems', 'topic_subscriber'), ('jms', 'receive_message'),
    ('kafka', 'receive'), ('kafka', 'get'), ('pubsub', 'subscribe'), ('amqp', 'receive'),
}


def _generated_acknowledgement(entry):
    kind, cfg = entry['type'], entry['config']
    operation = (kind, cfg.get('operation'))
    if operation in BROKER_ACKNOWLEDGEMENTS:
        managed = {'acknowledgeMode': 'Client', 'maxMessages': 1, 'confirmOnSuccess': True}
        if kind == 'kafka':
            managed.update(enableAutoCommit=False, maxPollRecords=1)
        inputs = cfg.get('inputMappings') or {}
        if set(managed) & inputs.keys():
            raise ValueError('Set acknowledgement and batch settings on the generated receiver, outside Input mappings.')
        cfg.update(managed)
        return 'confirm', {'inputMappings': {'ackId': _ref(entry['id'], 'ackId')}, 'failIfMissing': True}
    if operation in {('basic', 'sqs_receive'), ('basic', 's3_event'), ('basic', 'cdc_receive')}:
        cdc = operation[1] == 'cdc_receive'
        connection_fields = ('channel',) if cdc else ('resourceId', 'queueUrl', 'region', 'endpoint')
        receipt_fields = ('changeId', 'leaseToken') if cdc else ('receiptHandle',)
        settings = {key: cfg[key] for key in connection_fields if key in cfg}
        inputs = {key: value for key, value in (cfg.get('inputMappings') or {}).items() if key in connection_fields}
        inputs.update({key: _ref(entry['id'], key) for key in receipt_fields})
        return 'basic', {**settings, 'operation': 'cdc_ack' if cdc else 'sqs_ack', 'inputMappings': inputs}
    return None


def retry_options(tail):
    """Restrict retries to explicitly named faults, never widen a malformed list."""
    clause = re.split(r'[.!?;\n]', tail, maxsplit=1)[0].strip(' ,')
    extra = {}
    backoff = re.search(r'\b(?:with|using) (?:an? )?(fixed|exponential) backoff\b', clause, re.I)
    if backoff:
        extra['retryBackoff'] = backoff[1].lower()
        clause = (clause[:backoff.start()] + clause[backoff.end():]).strip(' ,')
    condition = re.match(r'^(?:only )?(?:on|for)\s+(.+)$', clause, re.I)
    if condition:
        # Each condition lists the names real faults carry: HTTP activities raise
        # HTTP_TIMEOUT / HTTP_CONNECTIVITY; other connectors keep the Python
        # class (TimeoutError, ConnectionError) as the fault or its cause.
        timeout, connection = ('TimeoutError', 'HTTP_TIMEOUT'), ('ConnectionError', 'HTTP_CONNECTIVITY')
        names = {'timeouts': timeout, 'timeout': timeout, 'timeout error': timeout,
                 'connection loss': connection, 'connection errors': connection,
                 'connection error': connection, 'rate limits': ('429',), 'rate limiting': ('429',),
                 'service unavailable': ('503',), 'bad gateway': ('502',), 'gateway timeout': ('504',)}
        selected, conditions = [], 0
        for raw in re.split(r'\s*(?:,\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+)\s*', condition[1].lower()):
            label = re.sub(r'^http(?: status)?\s+', '', raw.strip())
            values = (label,) if re.fullmatch(r'[45]\d\d', label) else names.get(label)
            if not values:
                raise ValueError(f'Unrecognized publication retry condition {raw!r}. Use timeouts, connection errors or HTTP status codes.')
            if any(value not in selected for value in values):
                conditions += 1
            selected.extend(value for value in values if value not in selected)
        if conditions > 10:
            raise ValueError('Choose up to ten publication retry conditions.')
        extra['retryFaultTypes'] = ','.join(selected)
    elif re.search(r'\b(?:on|only|except|excluding|unless|backoff)\b', clause, re.I):
        raise ValueError('Use “Retry publication twice every 2 seconds only on timeouts, 429 and 503 with exponential backoff.”')
    return extra


def apply_publication_retry(proposal, requirement, publication):
    match = re.search(r'(?<!do not )(?<!never )(?<!without )(?<!don\x27t )\bretry (?:the )?(?:publication|publisher|delivery|send) '
                      r'(?:up to )?(once|twice|\d{1,4} times?)\b(?: (?:every|after) (\d{1,6}) seconds?)?', requirement, re.I)
    if not match:
        return
    count = int({'once': '1', 'twice': '2'}.get(match[1].lower(), match[1].split()[0]))
    seconds = int(match[2] or 1)
    if count > 100 or seconds > 86400:
        raise ValueError('Publication retries support up to 100 retries and 86400 seconds between attempts.')
    options = retry_options(requirement[match.end():])
    configured = []
    for item in publication:
        config = item['config']
        if outbound_activity(item['type'], config.get('operation', '')):
            settings = dict(options)
            if 'retryFaultTypes' in settings:
                # HTTP clients raise HTTP_TIMEOUT / HTTP_CONNECTIVITY; other connectors
                # keep the Python class name. Give each activity only names it can raise.
                http = item['type'] in ('http', 'rest', 'soap')
                skip = {'TimeoutError', 'ConnectionError'} if http else {'HTTP_TIMEOUT', 'HTTP_CONNECTIVITY'}
                settings['retryFaultTypes'] = ','.join(name for name in settings['retryFaultTypes'].split(',') if name not in skip)
            config.setdefault('advanced', {}).update(retryEnabled=count > 0, retryCount=count, retryIntervalSeconds=seconds, **settings)
            configured.append(item['name'])
    if configured:
        proposal.setdefault('planningDecisions', []).append(
            f'Applied {count} retries with {options.get("retryBackoff", "fixed")} backoff starting at {seconds}s '
            f'to {", ".join(configured)} for {options.get("retryFaultTypes", "all eligible faults")}. '
            'Check duplicate delivery handling before deployment.')
    else:
        proposal.setdefault('planningDecisions', []).append('No outbound Publication activity supports the requested retries.')


def apply_stages(proposal, requirement, assets=None, *, policy_tasks=None):
    from .ai_build_assets import DESTINATIONS, MAPPING_TASK_ID, SOURCES, _wire_document, task_object_contract
    from .ai_builder import transport_operations
    from .ai_activity_catalog import ALIASES
    from .ai_build_transports import ADDITIONAL_PUBLICATION_REQUESTS

    project = proposal['project']
    original_tasks = list(project['tasks'])
    children = {node['config'].get('taskId') for task in original_tasks for node in task['activities'] if node['type'] == 'call_task'}
    roots = [task for task in original_tasks if task['id'] not in children]
    if not roots:
        raise ValueError('The proposed design needs an entry task outside the subtask call chain.')
    if assets and len(roots) != 1:
        raise ValueError('A set of design files applies to one entry flow. Generate independent entry flows separately.')
    if assets and 'contracts' in assets and not any(node['type'] == 'call_task' and node['config'].get('taskId') == MAPPING_TASK_ID
                                                   for node in roots[0]['activities']):
        raise ValueError('Place the contract mapping in the entry flow so Router and Publication use the same document.')
    sources, targets, _ = transport_operations(requirement)
    named_publications = {choice[:2] for choice in targets}
    if proposal.get('provider') != 'local-blueprint':
        operations = {(item['type'], item['config'].get('operation')) for task in original_tasks for item in task['activities']}
        entries = {(path[0]['type'], path[0]['config'].get('operation')) for task in roots for path, _, _ in [_success_path(task)]}
        for choices, actual in ((sources, entries), (targets, operations)):
            available = {ALIASES.get(pair, pair) for pair in actual}
            for kind, operation, label in choices:
                if ALIASES.get((kind, operation), (kind, operation)) not in available:
                    raise ValueError(f'The proposed design omitted the requested {label}.')
    occupied = {task['id'].casefold() for task in original_tasks} | {node['id'].casefold() for task in original_tasks for node in task['activities']}

    def unique(id_):
        while id_.casefold() in occupied:
            id_ += '-AI'
        occupied.add(id_.casefold())
        return id_

    def node(id_, kind, cfg=None):
        return _step(unique(id_), kind, cfg)

    def edge(left, right, kind='success', condition=''):
        return {'id': f'{left["id"]}-{right["id"]}-{kind}', 'source': left['id'], 'target': right['id'],
                'type': kind, 'condition': condition}

    def linear(steps):
        return [edge(left, right) for left, right in zip(steps, steps[1:])]

    def position(steps):
        for index, step in enumerate(steps):
            step['position'] = {'x': 80 + 195 * index, 'y': step['position'].get('y', 120)}

    keys = _declared_paths(requirement, 'business keys?')
    explicit_transactions = _declared_paths(requirement, r'transaction[ -]?id(?: field)?')
    schema_transactions = []
    if assets and ('contracts' in assets or assets.get('filterSchemas')):
        from .mapper_assistant import fields
        paths = [item['path'] for item in fields(assets.get('sourceMapping', assets['source'][0]))
                 if item['type'] in ('string', 'integer', 'number') and not item['repeats']]

        def field_name(path):
            return re.sub(r'[-_]', '', path.rsplit('.', 1)[-1]).casefold()

        if not keys:
            keys = [path for path in paths if field_name(path) in {'orderid', 'customerid', 'accountid', 'itemid', 'businesskey'}][:12]
        schema_transactions = [path for path in paths if field_name(path) in ('transactionid', 'correlationid')]
    transactions = explicit_transactions or schema_transactions
    stage_rules = (assets or {}).get('stageRules', {})
    rule_context = _rule_context(stage_rules)
    controls = (assets or {}).get('controlTotals')
    if controls:
        rule_context.add('request')
        config, paths = controls
        details = []
        if 'expectedCount' in paths:
            details.append(f"count against {paths['expectedCount']}")
        if 'expectedTotal' in paths:
            details.append(f"sum of {config['amountPath'] or 'values'} against {paths['expectedTotal']} within {config['tolerance']}")
        proposal.setdefault('planningDecisions', []).append(
            f"Check {paths['records']} before enrichment ({', '.join(details)}). Reject mismatches before publication.")
    early_rules, deferred_rules = {}, {}
    for name, rules in stage_rules.items():
        for rule in rules:
            destination = deferred_rules if 'enrichment' in _rule_context({name: [rule]}) else early_rules
            destination.setdefault(name, []).append(rule)
    for index, task in enumerate(roots, 1):
        path, handlers, handler_edges = _success_path(task)
        entry, terminal = path[0], path[-1]
        if any(not re.fullmatch(r'[A-Za-z0-9_-]+', item['id']) for item in path):
            raise ValueError(f'{task["name"]}: use activity identifiers with letters, digits, hyphens or underscores.')
        stages = {name: [] for name in ('Router', *STAGES)}
        confirms = []
        assignments = {}
        _preserve_variable_reads(entry, 'Entry', assignments)
        pending_stage = 'Router'
        last_transform = max((index for index, item in enumerate(path)
                              if item['type'] in ('mapper', 'native_map', 'transform', 'ai_transform', 'script_transform')
                              or item['config'].get('taskId') == MAPPING_TASK_ID), default=-1)
        for index, item in enumerate(path[1:-1], 1):
            kind, cfg = item['type'], item['config']
            operation = (kind, cfg.get('operation'))
            if kind == 'confirm' or operation in {('basic', 'sqs_ack'), ('basic', 'cdc_ack')}:
                _preserve_variable_reads(item, 'Entry', assignments)
                confirms.append(item)
                continue
            if is_enrichment(item, requirement):
                stage = 'Enrichment'
            elif operation in ADDITIONAL_PUBLICATION_REQUESTS and operation not in named_publications and index < last_transform:
                stage = 'Transformation'
            elif (operation in DESTINATIONS or publication_operation(operation) or cfg.get('taskId') == 'ai-delivery'
                  or cfg.get('aiTransportPlaceholder', {}).get('role') == 'target'):
                stage = 'Publication'
            elif kind in ('mapper', 'native_map', 'transform', 'ai_transform', 'script_transform') or cfg.get('taskId') == MAPPING_TASK_ID or cfg.get('operation') == 'render':
                stage = 'Transformation'
            elif kind == 'log':
                stage = pending_stage
            elif operation in SOURCES or cfg.get('operation') in ('parse', 'idoc_parser'):
                stage = 'Router'
            else:
                stage = pending_stage if pending_stage != 'Router' else 'Transformation'
            if ACTIVITY_ORDER.index(stage) < ACTIVITY_ORDER.index(pending_stage):
                raise ValueError(f'{task["name"]}: {item["name"]} is out of order for the {stage} stage. Describe source, enrichment, transformation and publication in that order.')
            pending_stage = stage
            item['config'] = _replace(cfg, 'input', 'input' if stage == 'Router' else 'input.original')
            _preserve_variable_reads(item, stage, assignments)
            stages[stage].append(item)
        automatic_ack = False
        if acknowledgement := _generated_acknowledgement(entry):
            ack_kind, ack_config = acknowledgement
            existing = next((item for item in confirms if item['type'] == ack_kind and
                             item['config'].get('operation') == ack_config.get('operation')), None)
            if existing:
                existing['config'].update(ack_config)
            else:
                confirms.append(node('Confirm-Source-Message', ack_kind, ack_config))
                automatic_ack = True
            proposal.setdefault('planningDecisions', []).append(
                f'{entry["name"]}: acknowledge the source after the downstream stages complete successfully.')
        _preserve_variable_reads(terminal, 'Entry', assignments)
        # Studio canonicalizes activity IDs to their names, including when the
        # generated project is applied. Preserve references crossing stage tasks.
        for item in path:
            item['name'] = item['id']
        if 'enrichment' in rule_context and not stages['Enrichment']:
            raise ValueError(f'{task["name"]}: a rule reads enrichment fields. Add the lookup to Enrichment or update the rule.')

        package = 'AI-Build' if len(roots) == 1 else f'AI-Build/Flow-{index}'
        main = node('Call-Main', 'call_task', {'taskId': unique(f'{task["id"]}-main')})
        labels = {'Validations': 'Validation'}
        calls = [node(labels.get(name, name), 'call_task', {'taskId': unique(f'{task["id"]}-{name.lower()}')}) for name in STAGES]
        filters, validations, enrichment, transformation, publication = calls
        mapping_task = next((child for child in original_tasks if child['id'] == MAPPING_TASK_ID), None)
        delivery_task = next((child for child in original_tasks if child['id'] == 'ai-delivery'), None)
        transform_nodes = stages['Transformation']
        contract_call = next((item for item in transform_nodes if item['type'] == 'call_task' and
                              item['config'].get('taskId') == MAPPING_TASK_ID), None)
        mapping_call = contract_call if mapping_task and len(roots) == 1 and len(transform_nodes) == 1 else None
        if mapping_call:
            transformation['config']['taskId'] = MAPPING_TASK_ID
            value = f'activities.{transformation["id"]}.output.value'
            for item in [*stages['Publication'], terminal]:
                item['config'] = _replace(_replace(item['config'], f'activities.{mapping_call["id"]}.output', value),
                                          mapping_call['id'], value)
        if delivery_task and len(roots) == 1 and len(stages['Publication']) == 1 and (
                stages['Publication'][0]['config'].get('taskId') == delivery_task['id']):
            stages['Publication'] = delivery_task['activities'][1:-1]
            for item in stages['Publication']:
                item['config'] = _replace(item['config'], 'input', 'input.value')
            project['tasks'].remove(delivery_task)
        if acknowledgement:
            for item in stages['Publication']:
                if (item['type'], item['config'].get('operation')) in {('kafka', 'publish'), ('kafka', 'send'), ('pubsub', 'publish')}:
                    options = {'waitForDelivery': True}
                    if item['type'] == 'kafka':
                        options.update(acks='all', requireBrokerAcknowledgement=True)
                    if options.keys() & (item['config'].get('inputMappings') or {}).keys():
                        raise ValueError('Set Wait for delivery on publishers before confirming the source message.')
                    item['config'].update(options)
        apply_publication_retry(proposal, requirement, stages['Publication'])
        router_steps = stages['Router']
        source = next((item for item in reversed([entry, *router_steps])
                       if (item['type'], item['config'].get('operation')) in SOURCES), entry)
        source_field = SOURCES.get((source['type'], source['config'].get('operation')))
        parsed = next((item for item in reversed(router_steps) if item['config'].get('operation') in ('parse', 'idoc_parser')), None)
        # A transport may return text even when the requirement names the format.
        # A mapping contract supplies its own parser below.
        inferred_parser = False
        if not parsed and not contract_call and len(roots)==1 and source_field:
            inbound = re.search(
                r'\b(?:receive|consume|ingest|read|accept|listen for)\s+(?:(?:an?|the|incoming|inbound)\s+)*'
                r'(json|xml)\b',requirement,re.I)
            if inbound and not re.search(r'\b(?:do not|never|without)\s+pars(?:e|ing)\b',requirement,re.I):
                kind = inbound[1].lower()
                inferred_parser = True
                parsed = node('Parse-'+kind.upper(),kind,{'operation':'parse'})
                router_steps.append(parsed)
                proposal.setdefault('planningDecisions',[]).append(f'Parse the inbound {kind.upper()} once in Router.')
        if assets and assets.get('filterSchemas'):
            shape, xsd, root, kind, _ = assets['source']
            project.setdefault('schemas', []).extend(assets['filterSchemas'])
            if not parsed:
                if (terminal['type'] == 'http_response' and terminal['config'].get('inputMappings', {}).get('body') == '${last.body}'
                        and not stages['Publication'] and not stages['Transformation']):
                    terminal['config']['inputMappings']['body'] = '${last}'
                parsed = node('Parse-' + kind.upper(), kind, {'operation': 'parse'})
                router_steps.append(parsed)
            if parsed['type'] != kind and not (xsd and parsed['type'] == 'json'):
                raise ValueError('Choose a source contract matching the Router parser.')
            cfg = parsed['config']
            cfg.update(schemaId=assets['filterSchemas'][0]['id'], validateOutput=True)
            if xsd:
                cfg.update(schemaText=xsd, rootElement=root, nilAsNull=True)
                if parsed['type'] == 'json':
                    cfg.update(schemaType='XSD', xsdTreeOutput=True)
            if parsed['type'] == 'json':
                cfg['unwrapDocumentEnvelope'] = False
        if parsed and source_field and parsed['type'] in ('json', 'xml') and router_steps.index(parsed) > (
                router_steps.index(source) if source in router_steps else -1):
            cfg = parsed['config']
            field = 'jsonString' if parsed['type'] == 'json' else 'xmlString'
            inputs = cfg.get('inputMappings') or {}
            payload_keys = {'source', 'value', 'jsonString', 'xmlString', 'xmlBinary'}
            if inputs.get(field) in (None, '${last}', '${last.' + source_field + '}') and not (
                    (payload_keys - {field}).intersection(inputs) or payload_keys.intersection(cfg)):
                cfg['inputMappings'] = {**inputs, field: _ref(source['id'], source_field)}
            if parsed['type'] == 'json' and field in cfg.get('inputMappings', {}):
                cfg.setdefault('unwrapDocumentEnvelope', False)
        request = _ref(parsed['id'], 'value' if parsed['type'] == 'avro' else '') if parsed else _ref(source['id'], source_field)
        mapping_steps = []
        if contract_call and mapping_task:
            parser = mapping_task['activities'][1]
            parse_options = parser['config']
            if parsed and parsed['type'] == parser['type']:
                # Preserve the parser's input binding and format options while
                # applying the selected source contract at the same boundary.
                parsed['config'] = {**parsed['config'], **parse_options}
            else:
                field = 'xmlString' if parser['type'] == 'xml' else 'jsonString'
                # A collapsed explicit parser may have selected a nested field
                # of the inbound activity. Bind that field before any stage runs.
                bound = contract_call['config']['inputMappings']['payload']
                if bound == '${last}' or parsed:
                    bound = request
                else:
                    bound = _replace(_replace(bound, 'input.original', 'input'), 'last', f'activities.{source["id"]}.output')
                parsed = node(parser['id'], parser['type'], {**parse_options, 'inputMappings': {field: bound}})
                router_steps.append(parsed)
            request = _ref(parsed['id'])
            mapping_steps = mapping_task['activities'][2:-1]
            if not mapping_call:
                steps = [mapping_task['activities'][0], *mapping_steps, mapping_task['activities'][-1]]
                shape = assets['source'][0]
                steps[0]['config'].update(outputSchema=shape, inputMappings={'payload': '${input}'})
                project['tasks'][project['tasks'].index(mapping_task)] = {
                    **mapping_task, 'activities': steps, 'transitions': linear(steps),
                    'input_schema': shape,
                    'output_schema': task_object_contract({'document': assets['target'][0]}),
                }
                contract_call['config']['inputMappings']['payload'] = '${input.request}'
            proposal['planningDecisions'].append('The input is parsed once and validated in Router. Downstream stages reuse the parsed request.')
        if parsed and (parsed['type'] == 'xml' or parsed['type'] == 'json' and
                       str(parsed['config'].get('schemaType', '')).lower() == 'xsd'):
            parsed['config']['includeStructuredDocument'] = True
            request = _ref(parsed['id'], 'structuredDocument')
            if mapping_steps:
                mapping_steps[-1]['config']['sampleSource']['includeStructuredDocument'] = True
        if not parsed and 'request' in rule_context and source_field:
            raise ValueError(f'{task["name"]}: rules need structured request fields. Add Parse JSON or Parse XML before checking the request, or attach the source and target contracts.')
        request_path = request[:-1] + '.'
        transaction_paths = transactions or (
            ['transactionId'] if not (assets and 'source' in assets) and
            (parsed and parsed['type'] == 'json' or source['type'] in ('http_listener', 'rest')) else []
        )
        transaction = (f'string(coalesce({", ".join(request_path + path + "}" for path in transaction_paths)}, uuid()))'
                       if transaction_paths else 'uuid()')
        main['config']['inputMappings'] = {'request': request, 'original': '${input}', 'transactionId': transaction}
        business_keys = {key: request_path + key + '}' for key in keys}
        router_logs = []
        if keys or explicit_transactions:
            message = f'concat("Received request. transactionId=", {_ref(main["id"], "transactionId")})'
            router_logs.append(node('Log-Request', 'log', {'operation': 'write', 'level': 'INFO',
                                    'inputMappings': {'message': message, **({'payload': business_keys} if keys else {})}}))

        source_contract = assets['source'][0] if assets and assets.get('filterSchemas') else {}
        if not source_contract and parsed and parsed['type'] in ('xml','json'):
            source_contract = {'type':'object','additionalProperties':True}
        target_contract = {}
        source_asset = (parsed or {}).get('config', {}).get('schemaId')
        target_asset = None
        target_xsd = ''
        if assets and 'contracts' in assets:
            source_contract = assets['sourceMapping'] if assets['source'][3] == 'xml' else assets['source'][0]
            target_contract, target_xsd, target_root, _, _ = assets['target']
            target_asset = assets['contracts'][1]['id']
        contract = {'request': {**source_contract, 'description': 'Original parsed request from Router.'},
                    'original': {'description': 'Original Router input before parsing.'},
                    'transactionId': {'type': 'string'}}
        interface = task_object_contract

        producing = next((item for item in reversed(transform_nodes) if item['type'] != 'log'), None)
        document_wrapper = bool(contract_call and producing is contract_call)
        publication_path = '${input.value}'
        render_formats = {('json', 'render'): ('content', 'application/json'), ('xml', 'render'): ('content', 'application/xml'),
                          ('flat', 'render'): ('content', 'text/plain'), ('avro', 'render'): ('avroBytes', 'application/avro')}
        rendered = render_formats.get((producing['type'], producing['config'].get('operation'))) if producing else None
        media = rendered[1] if rendered else ('application/xml' if assets and 'contracts' in assets and assets['target'][3] == 'xml' else None)
        working_target = interface({'document': target_contract}) if document_wrapper else (
            {'type': 'string'} if rendered else target_contract if producing else source_contract)
        passthrough = producing and proposal.get('provider') == 'local-blueprint' and producing['type'] in (
            'mapper', 'native_map', 'transform', 'ai_transform') and not producing['config'].get('mappings')
        if passthrough:
            producing['config'].update(mappings=[{'target': 'document', 'source': '${last}', 'nullPolicy': 'keep'}],
                                       targetSchema=interface({'document': source_contract}))
            working_target = source_contract
            proposal.setdefault('planningDecisions', []).append('DataCompose passes the request through until field mapping rules are supplied.')
        if target_xsd and contract_call:
            xml_mapping = mapping_steps[-1]
            xml_mapping['config']['includeStructuredDocument'] = True
            mapping_task['activities'][-1]['config']['inputMappings']['document'] = '${last.structuredDocument}'
        automatic_response = terminal['type'] == 'http_response' and (
            terminal['config'].get('inputMappings', {}).get('body') in (None, '${last.document}') and 'body' not in terminal['config'])
        xml_renderer = None
        destinations = []
        for item in stages['Publication']:
            operation = (item['type'], item['config'].get('operation'))
            if operation in DESTINATIONS and not (item['type'] in ('http', 'rest') and
                    str(item['config'].get('method', 'POST')).upper() in ('GET', 'HEAD')):
                destinations.append(item)
        if target_xsd and contract_call and (destinations or automatic_response):
            xml_renderer = node('Render-Target-XML', 'xml', {
                'operation': 'render', 'schemaId': target_asset, 'schemaText': target_xsd, 'rootElement': target_root,
                'validateInput': True, 'suppressXmlDeclaration': True, 'formatUsingDefaultNamespacePrefix': True,
                'inputMappings': {'value': publication_path},
            })
            stages['Publication'].insert(0, xml_renderer)
        for item in destinations:
            payload = _ref(xml_renderer['id'], 'content') if xml_renderer else publication_path
            _wire_document(item, payload, None if item['config'].get('contentType') else media)

        def start_config(working, expression, asset_id):
            return {'inputMappings': {'payload': expression}, 'outputSchema': working,
                    **({'outputSchemaId': asset_id} if asset_id else {})}

        for name, call in zip(STAGES, calls):
            working = (target_contract if document_wrapper else working_target) if name == 'Publication' else source_contract
            schema_id = source_asset
            if name == 'Publication' and not passthrough and producing:
                schema_id = target_asset if document_wrapper else None
            document_input = '${input.value}' if name == 'Publication' else '${input.request}'
            start = node(f'{name}-Start', 'start', start_config(working, document_input, schema_id))
            output_contract = {'value': working}
            if name == 'Transformation' and mapping_call:
                finish = mapping_task['activities'][-1]
                mapping_steps[-1]['config']['sampleSource'] = {**mapping_steps[-1]['config']['sampleSource'], 'stageInput': True}
                outputs = {'value.' + key: _replace(expr, 'last', f'activities.{mapping_steps[-1]["id"]}.output')
                           for key, expr in finish['config']['inputMappings'].items()}
                steps = [start, *mapping_steps, node('Transformation-End', 'end', {'inputMappings': outputs})]
                project['tasks'].remove(mapping_task)
                output_contract['value'] = working_target
            else:
                outputs = {'value': '${last}'}
                if name == 'Enrichment' and stages[name]:
                    outputs = {'value': document_input, 'data': '${last}'}
                    output_contract['data'] = {}
                if name == 'Transformation' and producing:
                    if rendered or passthrough:
                        outputs['value'] = _ref(producing['id'], rendered[0] if rendered else 'document')
                    output_contract['value'] = working_target
                if name == 'Publication' and stages[name]:
                    if xml_renderer:
                        if automatic_response:
                            outputs['wireBody'] = _ref(xml_renderer['id'], 'content')
                            output_contract['wireBody'] = {'type': 'string'}
                        if not destinations:
                            outputs['value'] = '${input.value}'
                        else:
                            output_contract['value'] = {}
                    else:
                        output_contract['value'] = {}
                steps = [start, *stages[name], node(f'{name}-End', 'end', {'inputMappings': outputs})]
            stage_edges = linear(steps)
            rules = early_rules.get(name, [])
            if controls and name == 'Validations':
                check = node('Check-Control-Totals', 'basic', controls[0])
                finish = steps[-1]
                finish['config']['inputMappings']['value'] = _ref(start['id'])
                mismatch = (_ref(check['id'], 'valid') + ' = false', 'Batch control totals did not reconcile')
                steps, stage_edges = _rule_steps(name, check, finish, [mismatch, *rules], node, edge)
                rejected = next(step for step in steps if step['type'] == 'end' and step is not finish)
                rejected['config']['inputMappings']['reason'] = _ref(check['id'], 'reason')
                steps.insert(0, start)
                stage_edges.insert(0, edge(start, check))
            elif rules:
                steps, stage_edges = _rule_steps(name, start, steps[-1], rules, node, edge)
            if name == 'Enrichment' and deferred_rules:
                lookup, finish = steps[-2:]
                stage_edges.pop()
                steps.pop()
                lookup_output = f'activities.{lookup["id"]}.output'
                # Keep the lookup output stable even when a policy evaluates several conditions.
                finish['config']['inputMappings']['data'] = _ref(lookup['id'])
                pending = [(stage, deferred_rules[stage]) for stage in STAGES if stage in deferred_rules]
                check = lookup
                for rule_index, (stage, rules) in enumerate(pending):
                    following = finish if rule_index == len(pending) - 1 else node(f'After-Enrichment-{stage}', 'basic', {'operation': 'empty'})
                    bound = [(_replace(condition, 'input.enrichment', lookup_output), reason) for condition, reason in rules]
                    checks, links = _rule_steps(stage, check, following, bound, node, edge)
                    steps.extend(checks[1:])
                    stage_edges.extend(links)
                    check = following
            position(steps)
            stage_task = {'id': call['config']['taskId'], 'name': labels.get(name, name), 'kind': 'subtask', 'package_path': package,
                          'activities': steps, 'transitions': stage_edges,
                          'input_schema': interface({**contract, **({'value': {
                              **working, 'description': 'Transformed data for publication.'}} if name == 'Publication' else {})}),
                          'output_schema': interface(output_contract)}
            project['tasks'].append(stage_task)
            if policy_tasks is not None and (early_rules.get(name) or (controls and name == 'Validations')):
                policy_tasks.append(stage_task)
            with_enrichment = name in ('Transformation', 'Publication') and bool(stages['Enrichment'])
            bindings = {'payload': '${input}'}
            if name == 'Publication' or with_enrichment or (parsed and parsed['type'] in ('xml','json')):
                bindings = {'request': '${input.request}', 'original': '${input.original}',
                            'transactionId': '${input.transactionId}'}
            if name == 'Publication':
                bindings['value'] = _ref(transformation['id'], 'value.document' if document_wrapper else 'value')
            if with_enrichment:
                stage_task['input_schema']['properties']['enrichment'] = {'description': 'Result of the enrichment lookup.'}
                bindings['enrichment'] = _ref(enrichment['id'], 'data')
            call['config']['inputMappings'] = bindings

        if policy_tasks is not None:
            for name in STAGES:
                if rules := deferred_rules.get(name):
                    start, finish = node('Policy-Start', 'start'), node('Policy-End', 'end')
                    steps, links = _rule_steps(name, start, finish, rules, node, edge)
                    policy_tasks.append({'id': unique('policy-' + name), 'name': name, 'kind': 'subtask',
                                         'activities': steps, 'transitions': links})

        main_start = node('Main-Start', 'start', start_config(source_contract, '${input.request}', source_asset))
        main_outputs = {'value': '${last.value}', 'transactionId': '${input.transactionId}'}
        main_contract = {'value': {}, 'transactionId': {'type': 'string'}}
        if xml_renderer and automatic_response:
            main_outputs['wireBody'] = '${last.wireBody}'
            main_contract['wireBody'] = {'type': 'string'}
        main_end = node('Main-End', 'end', {'inputMappings': main_outputs})
        main_steps = [main_start, *calls, main_end]
        main_edges = linear(main_steps)
        for name, gate, enabled in (('Filters', filters, early_rules.get('Filters')),
                                    ('Validation', validations, controls or early_rules.get('Validations')),
                                    ('Enrichment', enrichment, deferred_rules)):
            if not enabled:
                continue
            continuation = next(item for item in main_edges if item['source'] == gate['id'])
            continuation['type'] = 'success_no_match'
            rejected = node(f'Main-End-{name}', 'end', {'inputMappings': {'result': '${last}'}})
            rejected['position']['y'] = 270
            main_steps.append(rejected)
            main_edges.append(edge(gate, rejected, 'success_condition', '${last.rejected} = true'))
        position(main_steps)
        project['tasks'].insert(project['tasks'].index(task) + 1, {'id': main['config']['taskId'], 'name': 'Main', 'kind': 'subtask',
                               'package_path': package, 'activities': main_steps, 'transitions': main_edges,
                               'input_schema': interface(contract),
                               'output_schema': interface(main_contract)})

        # Keep the transport terminal on its owning task, where the request
        # socket or acknowledgement handle is available.
        main_value = f'activities.{main["id"]}.output.value'
        result = '${' + main_value + '}'
        if terminal['type'] == 'http_response':
            if (inferred_parser and not producing and not stages['Publication']
                    and terminal['config'].get('inputMappings',{}).get('body') == '${last.body}'):
                terminal['config']['inputMappings']['body'] = '${last}'
            if document_wrapper and automatic_response and not destinations:
                terminal['config'].setdefault('inputMappings',{})['body'] = '${last}'
            terminal['config'] = _replace(terminal['config'], 'last', main_value)
            if xml_renderer and automatic_response:
                _wire_document(terminal, _ref(main['id'], 'wireBody'), terminal['config'].get('contentType') or 'application/xml')
            elif 'body' not in terminal['config'] and 'body' not in terminal['config'].get('inputMappings', {}):
                media = 'application/xml' if assets and assets.get('target', ({}, '', '', 'json'))[3] == 'xml' else 'application/json'
                _wire_document(terminal, _ref(main['id'], 'value'),
                               terminal['config'].get('contentType') or media)
        elif not confirms or automatic_ack:
            if document_wrapper and not destinations:
                terminal['config'] = _replace(terminal['config'], 'last.document', 'last')
            terminal['config'] = _replace(terminal['config'], 'last', main_value)
            terminal['config'].setdefault('inputMappings', {'result': result})
        router_flow = [entry, *router_steps, main, *router_logs, *confirms, terminal]
        router_edges = linear(router_flow)
        if controls or any(stage_rules.values()):
            junction = router_flow[-2]
            router_edges[-1]['type'] = 'success_no_match'
            for name, status, code in (('Filters', 'filtered', 204), ('Validations', 'validation-failed', 422)):
                if not stage_rules.get(name) and not (controls and name == 'Validations'):
                    continue
                rejected = node(status, 'http_response', {'operation': 'response', 'statusCode': code,
                                'inputMappings': {'body': '""' if code == 204 else _ref(main['id'])}}) if terminal['type'] == 'http_response' else node(
                                    status, 'end', {'inputMappings': {'result': _ref(main['id'])}})
                rejected['position']['y'] = 270 if code == 204 else 400
                router_flow.append(rejected)
                router_edges.append(edge(junction, rejected, 'success_condition', f'{_ref(main["id"], "status")} = {json.dumps(status)}'))
        position(router_flow)
        moved = {edge['source'] for edge in handler_edges} - {a['id'] for a in [*router_flow, *handlers]}
        if moved:
            raise ValueError('An error transition crosses task boundaries. Use a Router Catch or add the handler inside the subtask.')
        task.update(name='Router' if len(roots) == 1 else f'Router-{index}',
                    activities=[*router_flow, *handlers], transitions=[*router_edges, *handler_edges])
    root_ids = {task['id'] for task in roots}
    project['tasks'] = [*roots, *(task for task in project['tasks'] if task['id'] not in root_ids)]
    proposal['planningDecisions'] = [*proposal.get('planningDecisions', []),
        'Router calls Main. Main runs Filters, Validation, Enrichment, Transformation and Publication in that order.',
        *(['Enrichment-dependent rules run immediately after the lookup because their data is unavailable to the earlier stages.'] if deferred_rules else [])]
    proposal['summary'] += ' Generated Router and Main with five integration stages.'
    return proposal


def _rule_steps(name, start, accepted, rules, node, edge):
    status = 'filtered' if name == 'Filters' else 'validation-failed'
    label = 'Filtered' if name == 'Filters' else 'Validation failed'
    checks = [start] + [node(f'{name}-Check-{i}', 'basic', {'operation': 'empty'}) for i in range(2, len(rules) + 1)]
    steps, edges = [*checks, accepted], []
    for i, (condition, reason) in enumerate(rules):
        if name == 'Filters' and '${input.request.' in condition:
            condition = f'any-item({condition})'
        check, following = checks[i], (checks + [accepted])[i + 1]
        log = node(f'{name}-Reject-{i + 1}', 'log', {'operation': 'write', 'level': 'INFO' if name == 'Filters' else 'WARN',
            'inputMappings': {'message': f'concat({json.dumps(label + (": " + reason if reason else "") + ". transactionId=")}, ${{input.transactionId}})'}})
        rejected = node(f'{name}-End-Rejected-{i + 1}', 'end', {'inputMappings': {'rejected': True, 'status': json.dumps(status),
                        'transactionId': '${input.transactionId}', 'reason': json.dumps(reason or label)}})
        log['position']['y'] = rejected['position']['y'] = 270
        steps.extend([log, rejected])
        edges.extend([edge(check, log, 'success_condition', condition), edge(check, following, 'success_no_match'), edge(log, rejected)])
    return steps, edges


async def test_policy_samples(tasks, samples):
    """Run only the compiler-owned rule subtasks on post-Router fixture data."""
    from .models import Project
    from .runtime import WorkflowRuntime

    preview = Project(id='ai-rule-preview', name='AI Rule Preview', tasks=tasks)
    needs_enrichment = {task.id for task in preview.tasks if 'enrichment' in _rule_context({task.id: [
        (edge.condition, '') for edge in task.transitions if edge.type == 'success_condition'
    ]})}
    results = []
    for sample in samples:
        row = {'name': sample.name, 'expectedOutcome': sample.expected_outcome}
        try:
            fixture = json.loads(sample.content)
        except (ValueError, RecursionError):
            fixture = None
        if not isinstance(fixture, dict) or 'request' not in fixture:
            results.append({**row, 'status': 'failed', 'message': 'Use a JSON object with a request field and optional enrichment field.'})
            continue
        envelope = {'request': fixture['request'], 'value': fixture['request'], 'transactionId': 'sample-preview'}
        if 'enrichment' in fixture:
            envelope['enrichment'] = fixture['enrichment']
        outcome, reason, error = 'accepted', '', ''
        runtime = WorkflowRuntime()
        for task in preview.tasks:
            if task.id in needs_enrichment and 'enrichment' not in envelope:
                error = f'{task.name} reads enrichment fields. Supply enrichment in the JSON fixture.'
                break
            inputs = envelope
            if task.activities[0].config.get('mapRootDirectly') and isinstance(fixture['request'], dict):
                inputs = {**fixture['request'], **{k:envelope[k] for k in ('transactionId','enrichment') if k in envelope}}
            result = await runtime.run(task, inputs, project=preview)
            if result.status != 'completed':
                error = f'{task.name} could not evaluate this fixture.'
                break
            if isinstance(result.output, dict) and result.output.get('rejected'):
                outcome, reason = result.output['status'], result.output['reason']
                break
        if error:
            results.append({**row, 'status': 'failed', 'message': error})
        elif outcome != sample.expected_outcome:
            results.append({**row, 'status': 'failed', 'outcome': outcome, 'reason': reason,
                            'message': f'Expected {sample.expected_outcome}, but the rules returned {outcome}.'})
        else:
            results.append({**row, 'status': 'passed', 'outcome': outcome, 'reason': reason})
    return results
