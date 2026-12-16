"""Compile per-record delivery independently of in-document mapping loops."""
import re

from .ai_repeating_mappings import collection
from .mapper_assistant import fields

PATH = r'[A-Za-z_][\w-]*(?:\.[A-Za-z_][\w-]*)*'
SEND = r'(?:send|publish|forward|deliver|emit)'
ITEM = r'(?:item|record|row|element|entry|message)'
PER_ITEM = re.compile(
    rf'\b(?:for each {ITEM} (?:in|of) ({PATH}),?\s+(?:then )?{SEND}(?: it| the {ITEM})?'
    rf'|{SEND} (?:each|every) {ITEM}(?: (?:in|of|from) ({PATH}))?)'
    r'(?: in batches of (\d+))? to\b', re.I)
HANDLER = re.compile(r'\b(?:add|enable|include|use) automatic (?:error|exception) handling\b', re.I)


def delivery_spec(path, size):
    if path is not None and (not re.fullmatch(PATH, path) or len(path) > 256):
        raise ValueError('Delivery Plan needs a dotted collection path such as shipment.lines.')
    if not re.fullmatch(r'[1-9]\d{0,3}', str(size)):
        raise ValueError('Delivery Plan batch size must be a whole number from 1 to 9999.')
    return path, int(size)


def worksheet_plan(sheet):
    rows = sheet.iter_rows(values_only=True, max_row=1001, max_col=3)
    header = next(rows, ())
    if [str(cell).strip().lower() for cell in header[:2]] != ['collection', 'batch size'] or header[2] or (sheet.max_column or 0) > 2:
        raise ValueError('Delivery Plan row 1 needs Collection and Batch Size columns.')
    data = [(i, row) for i, row in enumerate(rows, 2) if any(v is not None for v in row)]
    if len(data) != 1 or data[0][1][2] is not None or (sheet.max_row or 0) > 1000:
        raise ValueError('Delivery Plan needs exactly one delivery instruction.')
    number, (path, size, _) = data[0]
    try:
        return delivery_spec(str(path or '').strip(), 1 if size is None else size)
    except ValueError as exc:
        raise ValueError(f'Delivery Plan row {number}: {exc}') from exc


def extract_delivery(text):
    plans, prompt, automatic, fenced = [], [], False, False

    def replace(match):
        if re.search(r"\b(?:never|don't|do not|without)\s*$", match.string[:match.start()], re.I):
            raise ValueError('Describe the desired delivery positively, including the collection name.')
        plans.append(delivery_spec(match[1] or match[2], match[3] or 1))
        return 'send to'

    for line in text.splitlines():
        if line.lstrip().startswith('~~~') or line.lstrip().startswith('```'):
            fenced = not fenced
        if not fenced:
            line = PER_ITEM.sub(replace, line)
            if plans and re.search(r'\bin batches of\b', line, re.I):
                raise ValueError('Place the batch size before the destination, for example “send each item in orders in batches of 5 to Kafka topic orders.out”.')
            if re.search(rf'\b{SEND}\s+(?:each|every)\s+{ITEM}\b', line, re.I):
                raise ValueError('Use “publish each item in orders in batches of 10 to Kafka topic orders.out”.')
            if HANDLER.search(line):
                automatic = True
                line = HANDLER.sub('', line)
        prompt.append(line)
    if len(plans) > 1:
        raise ValueError('Use one publication collection per design.')
    return '\n'.join(prompt), next(iter(plans), None), automatic


def compile_delivery(proposal, spec, assets):
    path, size = spec
    if assets and 'targetMapping' in assets:
        candidates = [f['path'] for f in fields(assets['targetMapping'], include_structures=True)
                      if collection(f) and len(f['repeats']) == 1]
        if path is None and len(candidates) == 1:
            path = candidates[0]
            proposal.setdefault('planningDecisions', []).append(f'Inferred {path} as the only outer target collection.')
        if path is None:
            raise ValueError('Name the delivery collection. Eligible target paths: ' + (', '.join(candidates[:12]) or 'none'))
        if path not in candidates:
            raise ValueError(f'Delivery Plan: {path} must be a repeating target field outside other repeats.')
        if not any(rule['target'] == path or path.startswith(rule['target'] + '.') and
                   rule.get('operator') == 'copy-of' for rule in assets['rules']):
            raise ValueError(f'Delivery Plan: {path} has no target collection mapping.')
    if path is None:
        raise ValueError('Name the collection, for example “publish each item in orders to Kafka topic orders.out”.')
    tasks = [t for t in proposal['project']['tasks'] if t['name'] == 'Publication']
    if len(tasks) != 1 or len(tasks[0]['activities']) != 3:
        raise ValueError('Per-item delivery needs one Publication sender without a render step.')
    task = tasks[0]
    _, sender, end = task['activities']
    inputs = sender['config'].get('inputMappings', {})
    bindings = [(k, v) for k, v in inputs.items() if v in ('${input.value}', '${input.value.document}')]
    if sender['type'] not in ('kafka', 'pubsub', 'ems', 'jms', 'amqp') or len(bindings) != 1:
        raise ValueError('Per-item delivery needs a supported queue or topic with a structured message.')
    field, base = bindings[0]
    source = base[:-1] + '.' + path + '}'
    inputs[field] = '${vars.currentElement}'
    sender['position'] = {'x': 350, 'y': 120}
    end['position']['x'] = 620
    task['groups'] = [{'id': 'Deliver-Items', 'name': 'Deliver-Items', 'type': 'iterate',
                       'member_activity_ids': [sender['id']], 'position': {'x': 245, 'y': 40},
                       'size': {'width': 245, 'height': 180},
                       'config': {'source': source, 'batchSize': size, 'requireArray': True}}]
    proposal.setdefault('planningDecisions', []).append(
        f'Iterate {path} sequentially in Publication, {size} record(s) per send. Empty arrays skip delivery. '
        'Missing arrays fail. Earlier sends can be replayed after a failure, so use an idempotent consumer.')


def add_router_handler(proposal, outcome):
    for task in proposal['project']['tasks']:
        if not any(a['type'] == 'call_task' and a['id'].startswith('Call-Main') for a in task['activities']):
            continue
        if any(a['type'] == 'catch' for a in task['activities']) or any(e['type'] == 'error' for e in task['transitions']):
            raise ValueError('The Router already has a handler. Choose one error handling strategy.')
        http = any(a['type'] == 'http_response' for a in task['activities'])
        terminal = ('Rethrow-Error', 'rethrow', {'operation': 'rethrow'})
        if outcome == 'fallback':
            payload = '__mina_constant__:{"accepted":false}'
            terminal = (('Fallback-Response', 'http_response', {'operation': 'response', 'statusCode': 503, 'inputMappings': {'body': payload}})
                        if http else ('Fallback-End', 'end', {'inputMappings': {'result': payload}}))
        y = max(a['position']['y'] for a in task['activities']) + 180
        chain = [('Catch-Error', 'catch', {'catchAll': True}),
                 ('Log-Error', 'log', {'level': 'ERROR', 'message': 'Router processing failed'}), terminal]
        for i, (name, kind, cfg) in enumerate(chain):
            task['activities'].append({'id': name, 'name': name, 'type': kind, 'config': cfg,
                                       'position': {'x': 80 + 195*i, 'y': y}})
            if i:
                task['transitions'].append({'id': 'Handle-' + name, 'type': 'success',
                                            'source': chain[i-1][0], 'target': name})
        proposal.setdefault('planningDecisions', []).append(
            f'{task["name"]} logs errors and uses {terminal[0]}. No additional source confirmation is issued.')


def guard_routers(proposal):
    for task in proposal['project']['tasks']:
        steps = task['activities']
        if not any(a['type'] == 'call_task' and a['id'].startswith('Call-Main') for a in steps):
            continue
        if any(a['type'] == 'catch' for a in steps) or any(e['type'] == 'error' for e in task['transitions']):
            continue
        y = max(a['position']['y'] for a in steps) + 180
        catch, fail = 'Catch-Router-Fault', 'Rethrow-Router-Fault'
        steps[-1:-1] = [
            {'id': catch, 'name': catch, 'type': 'catch', 'position': {'x': 80, 'y': y},
             'config': {'operation': 'catch', 'catchAll': True}},
            {'id': fail, 'name': fail, 'type': 'rethrow', 'position': {'x': 275, 'y': y},
             'config': {'operation': 'rethrow'}}]
        task['transitions'].append({'id': 'Propagate-Router-Fault', 'source': catch, 'target': fail, 'type': 'success'})
        proposal.setdefault('planningDecisions', []).append(
            f'{task["name"]} catches and rethrows faults. Failed processing bypasses the success acknowledgement.')
