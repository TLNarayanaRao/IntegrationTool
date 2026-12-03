"""Compile the project-build success path into the standard integration stages."""
from __future__ import annotations

import json
import re

from .ai_activity_catalog import publication_operation
from .mapper import rewrite_references


STAGES = ('Router', 'Enrichment', 'Filters', 'Validations', 'Transformation', 'Publication')
STAGE_INSTRUCTIONS = ('Return the ordered success path in the entry task. Include source processing, lookups, transformation and publication in that order. '
                      'Use activity names and matching IDs with letters, digits, hyphens or underscores. '
                      'Studio generates the six stage calls, workbook gates and transport settlement locally.')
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
    operation = (item['type'], item['config'].get('operation'))
    if operation == ('jdbc', 'query'):
        return True
    if operation not in (('http', 'request'), ('rest', 'invoke')):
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
        return rewrite_references(value, lambda item: '${' + replacement + item[2 + len(root):]
                                  if item[2:] == root + '}' or item[2:].startswith(root + '.') else item)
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

    if task.get('groups') or any(edge.get('type', 'success') != 'success' for edge in task['transitions']):
        raise ValueError(f'{task["name"]}: describe one ordered success path so the build can place activities in the six stages.')
    by_id = {node['id']: node for node in task['activities']}
    starts = [node for node in by_id.values() if is_event_activity(Activity.model_validate(node))]
    if len(starts) != 1:
        raise ValueError(f'{task["name"]}: the staged flow needs one listener or Start.')
    outgoing = {edge['source']: edge['target'] for edge in task['transitions']}
    path, seen = [], set()
    current = starts[0]
    while current and current['id'] not in seen:
        path.append(current)
        seen.add(current['id'])
        current = by_id.get(outgoing.get(current['id']))
    detached = set(by_id).difference(seen)
    handlers = [node for node in task['activities'] if node['id'] in detached]
    handler_edges = [item for item in task['transitions'] if item['source'] in detached and item['target'] in detached]
    if current or len(outgoing) != len(task['transitions']) or any(node['type'] not in ('catch', 'throw', 'rethrow') for node in handlers) or (
            handlers and not any(node['type'] == 'catch' for node in handlers)) or path[-1]['type'] not in ('end', 'http_response'):
        raise ValueError(f'{task["name"]}: the staged flow needs one connected success path to End or HTTP Send Response.')
    return path, handlers, handler_edges


def apply_stages(proposal, requirement, assets=None, *, policy_tasks=None):
    from .ai_build_assets import DESTINATIONS, MAPPING_TASK_ID, SOURCES, _wire_document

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
    if assets and 'contracts' in assets:
        from .mapper_assistant import fields
        paths = [item['path'] for item in fields(assets.get('sourceMapping', assets['source'][0]))
                 if item['type'] in ('string', 'integer', 'number') and not item['repeats']]

        def field_name(path):
            return re.sub(r'[-_]', '', path.rsplit('.', 1)[-1]).casefold()

        if not keys:
            keys = [path for path in paths if field_name(path) in {'orderid', 'customerid', 'accountid', 'itemid', 'businesskey'}][:12]
        schema_transactions = [path for path in paths if field_name(path) in ('transactionid', 'correlationid')]
    transactions = explicit_transactions or schema_transactions or ['transactionId', 'transaction_id', 'correlationId']
    stage_rules = (assets or {}).get('stageRules', {})
    rule_context = _rule_context(stage_rules)
    for index, task in enumerate(roots, 1):
        path, handlers, handler_edges = _success_path(task)
        entry, terminal = path[0], path[-1]
        if any(not re.fullmatch(r'[A-Za-z0-9_-]+', item['id']) for item in path):
            raise ValueError(f'{task["name"]}: use activity identifiers with letters, digits, hyphens or underscores.')
        stages = {name: [] for name in STAGES}
        confirms = []
        assignments = {}
        _preserve_variable_reads(entry, 'Entry', assignments)
        pending_stage = 'Router'
        for item in path[1:-1]:
            kind, cfg = item['type'], item['config']
            operation = (kind, cfg.get('operation'))
            if kind == 'confirm':
                _preserve_variable_reads(item, 'Entry', assignments)
                confirms.append(item)
                continue
            if is_enrichment(item, requirement):
                stage = 'Enrichment'
            elif operation in DESTINATIONS or publication_operation(operation) or cfg.get('taskId') == 'ai-delivery':
                stage = 'Publication'
            elif kind in ('mapper', 'native_map', 'transform', 'ai_transform', 'script_transform') or cfg.get('taskId') == MAPPING_TASK_ID or cfg.get('operation') == 'render':
                stage = 'Transformation'
            elif kind == 'log':
                stage = pending_stage
            elif operation in SOURCES or cfg.get('operation') in ('parse', 'idoc_parser'):
                stage = 'Router'
            else:
                stage = pending_stage if pending_stage != 'Router' else 'Transformation'
            if STAGES.index(stage) < STAGES.index(pending_stage):
                raise ValueError(f'{task["name"]}: {item["name"]} is out of order for the {stage} stage. Describe source, enrichment, transformation and publication in that order.')
            pending_stage = stage
            item['config'] = _replace(cfg, 'input', 'input.original')
            _preserve_variable_reads(item, stage, assignments)
            stages[stage].append(item)
        _preserve_variable_reads(terminal, 'Entry', assignments)
        # Studio canonicalizes activity IDs to their names, including when the
        # generated project is applied. Preserve references crossing stage tasks.
        for item in path:
            item['name'] = item['id']
        if 'enrichment' in rule_context and not stages['Enrichment']:
            raise ValueError(f'{task["name"]}: a rule reads enrichment fields. Add the lookup to Enrichment or update the rule.')

        package = 'AI-Build' if len(roots) == 1 else f'AI-Build/Flow-{index}'
        calls = [node(name, 'call_task', {'taskId': unique(f'{task["id"]}-{name.lower()}')}) for name in STAGES]
        router, enrichment, filters, validations, transformation, publication = calls
        mapping_task = next((child for child in original_tasks if child['id'] == MAPPING_TASK_ID), None)
        delivery_task = next((child for child in original_tasks if child['id'] == 'ai-delivery'), None)
        transform_nodes = stages['Transformation']
        mapping_call = transform_nodes[0] if mapping_task and len(roots) == 1 and len(transform_nodes) == 1 and (
            transform_nodes[0]['config'].get('taskId') == MAPPING_TASK_ID) else None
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
        router_steps = stages['Router']
        source = next((item for item in reversed([entry, *router_steps])
                       if (item['type'], item['config'].get('operation')) in SOURCES), entry)
        source_field = SOURCES.get((source['type'], source['config'].get('operation')))
        parsed = next((item for item in reversed(router_steps) if item['config'].get('operation') in ('parse', 'idoc_parser')), None)
        request = _ref(parsed['id'], 'value' if parsed['type'] == 'avro' else '') if parsed else _ref(source['id'], source_field)
        return_value = _ref(router_steps[-1]['id']) if router_steps else '${input.value}'
        # If the workbook checks body fields, decode early, but keep the raw input
        # on the original data path for processors that explicitly consume it.
        inspect_body = bool(keys or any(stage_rules.values()) or explicit_transactions or schema_transactions)
        if not parsed and assets and 'contracts' in assets and inspect_body:
            if mapping_task:
                parser = next(item for item in mapping_task['activities'] if item['type'] in ('json', 'xml'))
                parsed = node('Read-Request-Fields', parser['type'], {**parser['config'], 'validateOutput': False,
                              'inputMappings': {'xmlString' if parser['type'] == 'xml' else 'jsonString': request}})
                router_steps.append(parsed)
                request = _ref(parsed['id'])
                proposal['planningDecisions'] = [item for item in proposal.get('planningDecisions', []) if 'parsed once' not in item]
                proposal['planningDecisions'].append('Inspect request fields in Router before evaluating workbook rules or logging selected business keys.')
        if not parsed and 'request' in rule_context and source_field:
            raise ValueError(f'{task["name"]}: rules need structured request fields. Add Parse JSON or Parse XML before checking the request, or attach the source and target contracts.')
        request_path = request[:-1] + '.'
        transaction = 'coalesce(' + ', '.join([*(request_path + path + '}' for path in transactions),
                                               _ref(source['id'], 'correlationId'), _ref(source['id'], 'headers.JMSCorrelationID'),
                                               _ref(source['id'], 'headers.x-correlation-id'), 'uuid()']) + ')'
        assign = node('Set-Transaction-ID', 'basic', {'operation': 'assign', 'variable': 'transactionId', 'inputMappings': {'value': transaction}})
        business_keys = {key: request_path + key + '}' for key in keys}
        message = 'concat("Received request. transactionId=", ${vars.transactionId})'
        router_log = node('Log-Request', 'log', {'operation': 'write', 'level': 'INFO',
                          'inputMappings': {'message': message, **({'payload': business_keys} if keys else {})}})

        for i, (name, call) in enumerate(zip(STAGES, calls)):
            start = node(f'{name}-Start', 'start', {'inputMappings': {'payload': '${input.value}'}})
            if i == 0:
                value = {'value': return_value, 'request': request, 'transactionId': '${vars.transactionId}'}
                steps = [start, *router_steps, assign, router_log, node('Router-End', 'end', {'inputMappings': value})]
            elif name == 'Transformation' and mapping_call:
                finish = mapping_task['activities'][-1]
                outputs = {'value.' + key: expr for key, expr in finish['config']['inputMappings'].items()}
                steps = [start, *mapping_task['activities'][1:-1], node('Transformation-End', 'end', {'inputMappings': outputs})]
                project['tasks'].remove(mapping_task)
            else:
                outputs = {'value': '${last}'}
                if name == 'Enrichment' and stages[name]:
                    outputs = {'value': '${input.value}', 'data': '${last}'}
                steps = [start, *stages[name], node(f'{name}-End', 'end', {'inputMappings': outputs})]
            stage_edges = linear(steps)
            if rules := stage_rules.get(name):
                steps, stage_edges = _rule_steps(name, start, steps[-1], rules, node, edge)
            position(steps)
            stage_task = {'id': call['config']['taskId'], 'name': name, 'kind': 'subtask', 'package_path': package,
                          'activities': steps, 'transitions': stage_edges}
            project['tasks'].append(stage_task)
            if rules and policy_tasks is not None:
                policy_tasks.append(stage_task)
            call['config']['inputMappings'] = {'value': '${last}' if i == 0 else '${last.value}', 'original': '${input}'}
            if name == 'Transformation' and mapping_call:
                bound = mapping_call['config']['inputMappings']['payload']
                call['config']['inputMappings']['value'] = _replace(_replace(bound, 'last', 'last.value'), 'input.original', 'input')
            if i:
                call['config']['inputMappings'].update(request=_ref(router['id'], 'request'), transactionId=_ref(router['id'], 'transactionId'))
            if i > 1 and stages['Enrichment']:
                call['config']['inputMappings']['enrichment'] = _ref(enrichment['id'], 'data')

        # Keep the transport terminal on its owning task, where the request
        # socket or acknowledgement handle is available.
        result = '${last.value}'
        if terminal['type'] == 'http_response':
            terminal['config'] = _replace(terminal['config'], 'last', 'last.value')
            if 'body' not in terminal['config'] and 'body' not in terminal['config'].get('inputMappings', {}):
                media = 'application/xml' if assets and assets.get('target', ({}, '', '', 'json'))[3] == 'xml' else 'application/json'
                body = 'document' if assets and 'contracts' in assets else ''
                _wire_document(terminal, _ref(transformation['id'], 'value' + ('.' + body if body else '')),
                               terminal['config'].get('contentType') or media)
        elif not confirms:
            terminal['config'] = _replace(terminal['config'], 'last', 'last.value')
            terminal['config'].setdefault('inputMappings', {'result': result})
        main_steps = [entry, *calls, *confirms, terminal]
        main_edges = linear(main_steps)
        for gate, status, next_call in ((filters, 'filtered', validations), (validations, 'validation-failed', transformation)):
            if not stage_rules.get('Filters' if status == 'filtered' else 'Validations'):
                continue
            main_edges.remove(next(item for item in main_edges if item['source'] == gate['id']))
            rejected = node(status, 'http_response', {'operation': 'response', 'statusCode': 204 if status == 'filtered' else 422,
                                'inputMappings': {'body': '""' if status == 'filtered' else _ref(gate['id'])}}) if terminal['type'] == 'http_response' else node(
                         status, 'end', {'inputMappings': {'result': _ref(gate['id'])}})
            reject_steps = [node(f'{status}-Confirm', 'confirm', dict(item['config'])) for item in confirms] + [rejected]
            for step in reject_steps:
                step['position']['y'] = 270 if status == 'filtered' else 400
            main_steps.extend(reject_steps)
            main_edges.extend([edge(gate, reject_steps[0], 'success_condition', '${last.rejected} = true'),
                               edge(gate, next_call, 'success_no_match'), *linear(reject_steps)])
        position(main_steps)
        task.update(activities=[*main_steps, *handlers], transitions=[*main_edges, *handler_edges])
    root_ids = {task['id'] for task in roots}
    project['tasks'] = [*roots, *(task for task in project['tasks'] if task['id'] not in root_ids)]
    proposal['planningDecisions'] = [*proposal.get('planningDecisions', []), 'Generate Router, Enrichment, Filters, Validations, Transformation and Publication in that order.']
    proposal['summary'] += ' Generated the six standard integration stages.'
    return proposal


def _rule_steps(name, start, accepted, rules, node, edge):
    status = 'filtered' if name == 'Filters' else 'validation-failed'
    label = 'Filtered' if name == 'Filters' else 'Validation failed'
    checks = [start] + [node(f'{name}-Check-{i}', 'basic', {'operation': 'empty'}) for i in range(2, len(rules) + 1)]
    steps, edges = [*checks, accepted], []
    for i, (condition, reason) in enumerate(rules):
        check, following = checks[i], (checks + [accepted])[i + 1]
        log = node(f'{name}-Reject-{i + 1}', 'log', {'operation': 'write', 'level': 'INFO' if name == 'Filters' else 'WARN',
            'inputMappings': {'message': f'concat({json.dumps(label + (": " + reason if reason else "") + ". transactionId=")}, ${{input.transactionId}})'}})
        rejected = node(f'{name}-End-Rejected-{i + 1}', 'end', {'inputMappings': {'rejected': True, 'status': status,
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
            result = await runtime.run(task, envelope, project=preview)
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
