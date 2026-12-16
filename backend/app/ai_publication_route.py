"""Compile an explicit two-way delivery instruction into native transitions."""
from copy import deepcopy
import re

from .ai_activity_catalog import ALIASES
from .ai_build_assets import _check_rule_fields
from .ai_build_stages import compile_condition
from .ai_build_transports import transport_intent
from .ai_rule_inference import infer_rule


SEND = r'(?:send|publish|deliver|forward|route|push|relay)'
BRANCH = re.compile(
    rf'^(?:if|when)\s+(.+?)(?:\s*,\s*|\s+)(?:then\s+)?({SEND}\s+.+?)'
    rf'\s*[,;.]?\s+(?:otherwise|else)\s*,?\s*((?:{SEND}\s+)?(?:to\s+)?.+?)\.?$', re.I)
BROKERS = {
    'kafka': 'topic', 'pubsub': 'topic', 'amqp': 'queueName', 'jms': 'destination', 'ems': 'queue',
}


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


def extract_route(requirement):
    prompt, route, fenced = [], None, False
    for number, line in enumerate(requirement.splitlines(), 1):
        if line.lstrip().startswith('```'):
            fenced = not fenced
        head = '' if fenced else re.match(r'^.*[.!?]\s+(?=(?:if|when)\s)', line, re.I)
        prefix = head[0] if head else ''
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


def apply_route(proposal, route, assets):
    location, condition, first, second = route
    if assets and 'source' in assets:
        _check_rule_fields(condition, assets['source'][0], location)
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
        sends.append(alternative)
    edges = task['transitions'][:len(prefix)-1]
    for index, (sender, (_, _, field, value)) in enumerate(zip(sends, (first, second))):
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
             'type': 'success_no_match' if index else 'success_condition', 'condition': '' if index else condition,
             'label': 'Otherwise' if index else 'Match'},
            {'id': f'publication-finish-{index}', 'source': sender['id'], 'target': end['id'], 'type': 'success'},
        ])
    task.update(activities=[*prefix, *sends, end], transitions=edges)
    proposal['planningDecisions'].append(f'Publication sends to {first[3]} when {condition}, otherwise to {second[3]}.')
