"""Compile conditional and ordered broker delivery into native transitions."""
from copy import deepcopy
import re

from .ai_activity_catalog import ALIASES
from .ai_build_stages import compile_condition
from .ai_build_transports import NEGATED, transport_intent
from .ai_rule_inference import infer_rule


SEND = r'(?:send|publish|deliver|forward|route|push|relay)'
BRANCH = re.compile(
    rf'^(?:if|when)\s+(.+?)(?:\s*,\s*|\s+)(?:then\s+)?({SEND}\s+.+?)'
    rf'\s*[,;.]?\s+(?:otherwise|else)\s*,?\s*((?:{SEND}\s+)?(?:to\s+)?.+?)\.?$', re.I)
BROKERS = {
    'kafka': 'topic', 'pubsub': 'topic', 'amqp': 'queueName', 'jms': 'destination', 'ems': 'queue',
}

# "If … send to A, if … send to B, otherwise send to C": every condition keeps its own destination.
_CLAUSE = re.compile(rf'^(?:if|when)\s+(.+?)(?:\s*,\s*|\s+)(?:then\s+)?({SEND}\s+.+)$', re.I)
_CLAUSES = re.compile(r'\s*[,;]\s*(?:and\s+|or\s+)?(?=(?:if|when|otherwise|else)\b)', re.I)

_BROKER = (r'(?:(?:apache\s+)?kafka|(?:(?:gcp|google\s+cloud)\s+)?pub\s*[/ -]?\s*sub'
           r'|rabbit\s*mq|amqp|ems|jms)')
_ENDPOINT = rf'''(?:the\s+)?{_BROKER}\s+(?:topic|queue)\s+(?:(?:named|called)\s+)?(?:["'\x60][\w.-]+["'\x60]|[\w-]+(?:\.[\w-]+)*)'''
_VERB = rf'{SEND}\s+(?:(?:the\s+)?(?:result|message|payload|data|transformed (?:message|payload|data))\s+)?to\s+'
_FIRST = re.compile(rf'\b{_VERB}(?:both\s+)?({_ENDPOINT})', re.I)
_NEXT = re.compile(rf'(?:\s*[,;]\s*(?:and\s+)?|\s+and\s+|\s+then\s+|[.]\s+|\s*\n\s*)'
                   rf'(?:then\s+|also\s+)?(?:{_VERB}|to\s+)?({_ENDPOINT})', re.I)


def worksheet_destinations(sheet):
    rows = sheet.iter_rows(max_col=64)
    headers = [str(c.value or '').strip().lower() for c in next(rows, ())]
    if any(headers.count(name) != 1 for name in ('transport', 'destination')):
        raise ValueError('Destinations row 1 needs one Transport and one Destination column.')
    plan = []
    for number, row in enumerate(rows, 2):
        if number > 1025:
            raise ValueError('Keep the Destinations list within the first 1,025 worksheet rows.')
        if all(c.value is None for c in row):
            continue
        transport, address = (row[headers.index(name)] for name in ('transport', 'destination'))
        if (any(c.data_type == 'f' or not isinstance(c.value, str) for c in (transport, address))
                or not re.fullmatch(rf'{_BROKER} +(topic|queue)', transport.value.strip(), re.I)
                or not re.fullmatch(r'[\w-]+(?:\.[\w-]+)*', address.value.strip())):
            raise ValueError(f'Destinations row {number}: use plain text such as Kafka topic and orders.out.')
        try:
            entry = branch_destination(f'{transport.value.strip()} {address.value.strip()}')
        except ValueError as exc:
            raise ValueError(f'Destinations row {number}: {exc}') from exc
        if any(entry[1:] == earlier[1:] for earlier in plan):
            raise ValueError(f'Destinations row {number}: duplicate publication destination.')
        if len(plan) >= 32:
            raise ValueError('Use at most 32 publication destinations.')
        plan.append(entry)
    if not plan:
        raise ValueError('Add at least one destination below the Destinations headers.')
    return plan


def delivery_prompt(plan):
    templates = {}
    for instruction, pair, _, _ in plan:
        templates.setdefault(pair, instruction + '.')
    return '\n'.join(templates.values())


def merge_destinations(requirement, fanout, workbook):
    if not workbook:
        return requirement, fanout
    if fanout:
        requested = fanout
    else:
        requested = [branch_destination(m[1]) for text in requirement.split('```')[::2]
                     for m in _FIRST.finditer(text) if not NEGATED.search(text[:m.start()])]
    if requested:
        if [row[1:] for row in requested] != [row[1:] for row in workbook]:
            raise ValueError('The requested destinations or their order conflict with the Destinations worksheet.')
        return requirement, workbook
    return requirement + '\n' + delivery_prompt(workbook), workbook


def extract_fanout(text):
    """Plan one template per operation and keep every requested delivery in order."""
    parts = text.split('```')
    plan = []
    for index in range(0, len(parts), 2):
        part = parts[index]
        for match in _FIRST.finditer(part):
            before = re.split(r'[.!?]\s+|[\n;]', part[:match.start()])[-1]
            if NEGATED.search(before) or re.search(r'\b(if|when|unless|otherwise|else|never|without|not)\b', before, re.I):
                continue
            endpoints = [match[1]]
            end = match.end()
            while more := _NEXT.match(part, end):
                endpoints.append(more[1])
                end = more.end()
            if len(endpoints) == 1:
                continue
            if plan or re.match(r'\s+(?:if|when|unless|or)\b', part[end:], re.I):
                raise ValueError('Use one unconditional list of destinations for ordered delivery.')
            if (re.match(r'[^\s.,;!?]|\.(?!\s|$)', part[end:])
                    or re.match(rf'(?:\s*[,;]\s*|\s+and\s+)(?:{_VERB})?{_BROKER}\b', part[end:], re.I)
                    or _FIRST.search(part, end)):
                raise ValueError('Keep all destinations together and give every queue or topic a complete name.')
            if len(endpoints) > 32:
                raise ValueError('Split ordered delivery into lists of up to 32 destinations.')
            plan = [branch_destination(endpoint) for endpoint in endpoints]
            if len({row[1:] for row in plan}) != len(plan):
                raise ValueError('Duplicate publication destination. List each queue or topic only once.')
            parts[index] = part[:match.start()] + '\n' + delivery_prompt(plan) + '\n' + part[end:].lstrip('.')
            break
    return '```'.join(parts), plan


def apply_fanout(proposal, plan, *, protected=False):
    tasks = [t for t in proposal['project']['tasks'] if t['name'] == 'Publication']
    if len(tasks) != 1:
        raise ValueError('Ordered delivery needs a single Router entry.')
    task = tasks[0]
    steps = task['activities']
    prefix = steps[:2] if steps[1]['type'] == 'xml' else steps[:1]
    templates = {}
    for step in steps[len(prefix):-1]:
        pair = step['type'], step['config'].get('operation')
        operation = ALIASES.get(pair, pair)
        if operation in templates:
            raise ValueError('Use one destination list without additional publication steps.')
        templates[operation] = step
    if set(templates) != {row[1] for row in plan} or task.get('groups'):
        raise ValueError('Generated publication steps do not match the requested destinations. Review the broker names.')
    ordered = list(prefix)
    for index, (_, operation, field, value) in enumerate(plan, 1):
        step = deepcopy(templates[operation])
        config = step['config']
        if {field, 'destination'}.intersection(config.get('inputMappings') or {}):
            raise ValueError('Remove dynamic destination mappings before selecting named destinations.')
        if field != 'destination':
            config.pop('destination', None)
        config[field] = value
        step['id'] = step['name'] = f'Deliver-{index}-{step["name"]}'
        ordered.append(step)
    ordered.append(steps[-1])
    for i, step in enumerate(ordered):
        step['position']['x'] = 80 + 195 * i
    task.update(activities=ordered, transitions=[
        dict(id=f'Deliver-Step-{n}', source=a['id'], target=b['id'], type='success')
        for n, (a, b) in enumerate(zip(ordered, ordered[1:]), 1)])
    destinations = ' → '.join(f'{pair[0]} {value}' for _, pair, _, value in plan)
    project = proposal['project']
    project['description'] = (project.get('description', '') + '\nOrdered delivery: ' + destinations).strip()
    proposal.setdefault('planningDecisions', []).append(
        'Send the same transformed payload in order to ' + destinations +
        '. Failure stops later sends.' + ('' if protected else ' Earlier deliveries can repeat on redelivery.'))
    for t in project['tasks']:
        if t['name'] != 'Router':
            continue
        receiver = t['activities'][0]
        source = receiver['config']
        if any(sender['type'] == receiver['type'] and source.get('resourceId')
               and source['resourceId'] == sender['config'].get('resourceId')
               and source.get(field) == value
               for sender, (_, _, field, value) in zip(ordered[len(prefix):-1], plan)):
            proposal['planningDecisions'].append(
                'Warning: a destination matches the source on the same connection. '
                'Change the destination or add a loop prevention rule before running.')


def branch_destination(text):
    if not re.match(SEND + r'\b', text, re.I):
        text = 'send ' + ('' if text.lower().startswith('to ') else 'to ') + text
    _, targets, unknown = transport_intent(text)
    if len(targets) != 1 or unknown:
        raise ValueError('Name a single supported queue or topic for each routing branch.')
    kind, operation, _ = next(iter(targets))
    match = re.search(r'''\b(queue|topic)\s+(?:(?:named|called)\s+)?["'`]?([\w.-]+)["'`]?\s*$''', text, re.I)
    if kind not in BROKERS or not match or re.search(r'\b(?:and|or|then)\b', text[:match.start()], re.I):
        raise ValueError('Give each branch a named destination, for example Kafka topic orders.priority.')
    field = 'topic' if kind == 'ems' and operation == 'publish' else BROKERS[kind]
    if match[1].lower() != ('topic' if field == 'topic' else 'queue'):
        raise ValueError(f'Choose a compatible queue or topic for {kind}.')
    return text, ALIASES.get((kind, operation), (kind, operation)), field, match[2]


def _branches(body):
    """[(condition, destination), …] and the otherwise destination, or None unless the line has several conditions."""
    clauses = _CLAUSES.split(body.rstrip(' .'))
    if sum(bool(re.match(r'(?:if|when)\s', clause, re.I)) for clause in clauses) < 2 or not re.search(rf'\b{SEND}\b', clauses[0], re.I):
        return None
    matches = [_CLAUSE.fullmatch(clause) for clause in clauses[:-1]]
    last = re.fullmatch(rf'(?:otherwise|else)\s*,?\s*((?:{SEND}\s+)?(?:to\s+)?.+)', clauses[-1], re.I)
    if not last or not all(matches):
        raise ValueError('Give every condition one destination and end with an otherwise destination, for example '
                         'If country is US, send to Kafka topic orders.us, if country is DE, send to Kafka topic orders.de, '
                         'otherwise send to Kafka topic orders.other.')
    return [(m[1], m[2]) for m in matches], last[1]


def extract_route(requirement):
    prompt, route, fenced = [], None, False
    for number, line in enumerate(requirement.splitlines(), 1):
        if line.lstrip().startswith('```'):
            fenced = not fenced
        head = '' if fenced else re.match(r'^.*[.!?]\s+(?=(?:if|when)\s)', line, re.I)
        prefix = head[0] if head else ''
        several = None if fenced else _branches(line[len(prefix):].strip())
        if several:
            if route:
                raise ValueError('Use one conditional delivery per Router design.')
            route = _several_routes(f'Conditional delivery on line {number}', *several)
            prompt.append(prefix + route[2][0] + '.')
            continue
        match = None if fenced else BRANCH.fullmatch(line[len(prefix):].strip())
        if not match:
            if not fenced and re.search(rf'\b(?:if|when)\b.+\b{SEND}\b.+\b(?:otherwise|else)\b', line, re.I):
                raise ValueError(f'Line {number}: put the conditional delivery on its own line. Use If condition, send to …, otherwise send to …')
            prompt.append(line)
            continue
        if route:
            raise ValueError('Use one conditional delivery per Router design.')
        location = f'Conditional delivery on line {number}'
        _, expression = infer_rule('Skip when ' + match[1])
        condition = compile_condition(expression, location)
        if '${input.enrichment.' in condition:
            raise ValueError(f'{location}: route on request fields.')
        first, second = branch_destination(match[2]), branch_destination(match[3])
        if first[1:] == second[1:]:
            raise ValueError(f'{location}: choose two distinct destinations.')
        route = (location, condition, first, second)
        prompt.append(prefix + first[0] + '.')
        if first[1] != second[1]:
            prompt.append(second[0] + '.')
    return '\n'.join(prompt), route


def _several_routes(location, branches, otherwise):
    rows = []
    for text, destination in branches:
        condition = compile_condition(infer_rule('Skip when ' + text)[1], location)
        if '${input.enrichment.' in condition:
            raise ValueError(f'{location}: route on request fields.')
        # The first condition that holds decides, so a message is never sent twice.
        guard = ''.join(f'not ({earlier}) and ' for earlier, _, _ in rows)
        rows.append((condition, f'{guard}({condition})' if guard else condition, branch_destination(destination)))
    last = branch_destination(otherwise)
    destinations = [row[2] for row in rows] + [last]
    if len({d[1:] for d in destinations}) != len(destinations):
        raise ValueError(f'{location}: choose a different destination for each branch.')
    if len({d[1] for d in destinations}) != 1:
        raise ValueError(f'{location}: use the same broker for every branch when there are more than two.')
    if len(destinations) > 16:
        raise ValueError(f'{location}: use at most 16 branches.')
    return (location, rows[0][1], destinations[0], last, [(row[1], row[2]) for row in rows[1:]])


def apply_route(proposal, route, assets):
    from .ai_build_assets import _check_rule_fields
    location, condition, first, second = route[:4]
    middle = route[4] if len(route) > 4 else []
    if assets and 'source' in assets:
        for rule in (condition, *(row[0] for row in middle)):
            _check_rule_fields(rule, assets['source'][0], location)
    publications = [task for task in proposal['project']['tasks'] if task['name'] == 'Publication']
    if len(publications) != 1:
        raise ValueError(f'{location}: use a single Router entry.')
    task = publications[0]
    steps = task['activities']
    count = 1 if first[1] == second[1] else 2
    prefix, sends, end = steps[:-count-1], steps[-count-1:-1], steps[-1]
    if not prefix or any(item['type'] not in ('start', 'xml') for item in prefix):
        raise ValueError(f'{location}: only the two requested sends may follow the publication input or XML renderer.')

    def operation(item):
        pair = item['type'], item['config'].get('operation')
        return ALIASES.get(pair, pair)
    if [operation(item) for item in sends] != [first[1], second[1]][:count]:
        raise ValueError(f'{location}: the planned publishers do not match the requested destinations.')
    if count == 1:
        alternative = deepcopy(sends[0])
        alternative['id'] = alternative['name'] = sends[0]['id'] + '-Otherwise'
        for number, _ in enumerate(middle, 2):
            branch = deepcopy(sends[0])
            branch['id'] = branch['name'] = f'{sends[0]["id"]}-{number}'
            sends.append(branch)
        sends.append(alternative)
    edges = task['transitions'][:len(prefix)-1]
    plan = [(condition, first), *middle, ('', second)]
    for index, (sender, (rule, (_, _, field, value))) in enumerate(zip(sends, plan)):
        config = sender['config']
        if {field, 'destination'}.intersection(config.get('inputMappings') or {}):
            raise ValueError(f'{location}: a dynamic destination conflicts with the named route.')
        if field != 'destination':
            config.pop('destination', None)
        config[field] = value
        sender['position']['y'] = 100 + index * 160
        sender['position']['x'] = prefix[-1]['position']['x'] + 210
        edges.extend([
            {'id': f'publication-route-{index}', 'source': prefix[-1]['id'], 'target': sender['id'],
             'type': 'success_condition' if rule else 'success_no_match', 'condition': rule,
             'label': 'Match' if rule else 'Otherwise'},
            {'id': f'publication-finish-{index}', 'source': sender['id'], 'target': end['id'], 'type': 'success'},
        ])
    task.update(activities=[*prefix, *sends, end], transitions=edges)
    proposal['planningDecisions'].append('Publication sends to ' + ', '.join(f'{to[3]} when {rule}' for rule, to in plan[:-1]) +
                                         f', otherwise to {second[3]}.')
