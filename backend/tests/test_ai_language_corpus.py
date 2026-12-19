"""Score AI Build's deterministic language understanding against the plain-English corpus.

Run ``python -m backend.tests.test_ai_language_corpus`` for the per-dimension
report (tuned corpus, held-out corpus and the pre-existing baseline parser).
The held-out file is never used for tuning; its floor only guards regressions.
"""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

from app.ai_language import understand

FIXTURES = Path(__file__).parent / 'fixtures'
DIMENSIONS = ('sources', 'destinations', 'trigger', 'schedule', 'rules', 'routes', 'conditions', 'retry', 'onError',
              'enrichment', 'operations', 'mappings', 'formats', 'ack', 'flows', 'ambiguity')


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding='utf-8'))['entries']


def _field(name):
    return re.sub(r'[^a-z0-9.]', '', str(name).lower())


def _value(value):
    if isinstance(value, list):
        return tuple(sorted(_value(item) for item in value))
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().lower()
    try:
        return float(text.replace(',', ''))
    except ValueError:
        return text


def _rules(items):
    return {(item.get('kind'), _field(item['field']), item['op'], _value(item.get('value'))) for item in items or []}


def _routes(items):
    return {(_field(item['field']), item['op'], _value(item.get('value')), item['destination']) for item in items or []}


def _mapping(items):
    return {(_field(item['source']), _field(item['target']), (item.get('transform') or '').lower()) for item in items or []}


def _retry(expected, actual):
    if expected is None:
        return actual is None
    if actual is None:
        return False
    for key in ('count', 'intervalSeconds', 'backoff'):
        if key in expected and expected[key] != actual.get(key):
            return False
    for key in ('on', 'notOn'):
        if key in expected and set(expected[key] or []) != set(actual.get(key) or []):
            return False
    return True


def predicted(understanding):
    return {
        'sources': [item['system'] for item in understanding['sources']],
        'destinations': [item['system'] for item in understanding['destinations']],
        'trigger': understanding['trigger'],
        'rules': understanding['rules'], 'routes': understanding['routes'], 'retry': understanding['retry'],
        'onError': understanding['onError'], 'enrichment': [item['system'] for item in understanding['enrichment']],
        'operations': understanding['operations'], 'mappings': understanding['mappings'], 'formats': understanding['formats'],
        'ack': understanding['ack'], 'flows': understanding['flows'], 'ambiguous': bool(understanding['openQuestions']),
    }


def score_entry(expect, actual):
    """Return {dimension: bool} for every dimension the entry checks."""
    result = {
        'sources': set(expect['sources']) == set(actual['sources']),
        'destinations': set(expect['destinations']) == set(actual['destinations']),
        'trigger': expect['trigger']['type'] == actual['trigger'].get('type'),
        'rules': _rules(expect['rules']) == _rules(actual['rules']),
        'routes': _routes(expect['routes']) == _routes(actual['routes']),
        'retry': _retry(expect['retry'], actual['retry']),
        'onError': set(expect['onError']) == set(actual['onError']),
        'enrichment': set(expect.get('enrichment', [])) == set(actual['enrichment']),
        'operations': set(expect.get('operations', [])) == set(actual['operations']),
        'mappings': _mapping(expect.get('mappings')) == _mapping(actual['mappings']),
        'ack': bool(expect.get('ack', False)) == bool(actual['ack']),
        'flows': int(expect.get('flows', 1)) == int(actual['flows']),
        'ambiguity': bool(expect['ambiguous']) == bool(actual['ambiguous']),
    }
    result['conditions'] = result['rules'] and result['routes']
    trigger = expect['trigger']
    if 'cron' in trigger or 'intervalSeconds' in trigger:
        result['schedule'] = (trigger.get('cron') == actual['trigger'].get('cron')
                              and trigger.get('intervalSeconds') == actual['trigger'].get('intervalSeconds'))
    if 'formats' in expect:
        result['formats'] = set(expect['formats']) == set(actual['formats'])
    return result


def evaluate(entries, interpret):
    totals = {name: [0, 0] for name in DIMENSIONS}
    misses = {name: [] for name in DIMENSIONS}
    for entry in entries:
        scores = score_entry(entry['expect'], interpret(entry['text']))
        for name, ok in scores.items():
            totals[name][0] += ok
            totals[name][1] += 1
            if not ok:
                misses[name].append(entry['id'])
    accuracy = {name: (hit / count if count else 1.0) for name, (hit, count) in totals.items()}
    return accuracy, totals, misses


# ---------------------------------------------------------------------------
# Baseline: the understanding available before this module, read from the
# existing transport, rule, route and retry parsers.

def baseline(text):
    from app.ai_build_transports import broker_instructions, transport_intent
    from app.ai_build_stages import inline_rules
    from app.ai_publication_route import extract_route

    kinds = {'kafka': 'kafka', 'pubsub': 'pubsub', 'ems': 'ems', 'jms': 'jms', 'amqp': 'amqp', 'sftp': 'sftp', 'ftp': 'ftp',
             'file': 'file', 'jdbc': 'jdbc', 'snowflake': 'snowflake', 'soap': 'soap', 'http_listener': 'http', 'rest': 'http',
             'http': 'http', 'excel': 'excel'}

    def system(pair):
        kind, op = pair[0], pair[1]
        if kind == 'basic':
            for prefix, name in (('sqs', 'sqs'), ('s3', 's3'), ('cdc', 'cdc'), ('as2', 'as2'), ('email', 'email'), ('ldap', 'ldap'),
                                 ('graphql', 'graphql')):
                if op.startswith(prefix):
                    return name
            return None
        if kind == 'sap':
            return 'sap_rfc' if 'rfc' in op else 'sap'
        if kind == 'http' and op == 'websocket_exchange':
            return 'websocket'
        return kinds.get(kind)

    try:
        sources, targets, unresolved = transport_intent(broker_instructions(text))
    except Exception:
        sources, targets, unresolved = {}, {}, {}
    trigger = {'type': 'manual'}
    source_ids = []
    for pair in sources:
        if pair[0] == 'timer':
            trigger = {'type': 'schedule'}
            continue
        if pair[:2] == ('file', 'poll'):
            trigger = {'type': 'file'}
        name = system(pair)
        if name and name not in source_ids:
            source_ids.append(name)
        if pair[0] in ('http_listener', 'rest', 'soap'):
            trigger = {'type': 'listener'}
        elif trigger['type'] == 'manual' and pair[0] in ('kafka', 'pubsub', 'ems', 'jms', 'amqp') or pair[1] in ('sqs_receive', 'cdc_receive', 'idoc_listener'):
            trigger = {'type': 'event'}
    interval = re.search(r'\bevery\s+(\d{1,9})\s+(minute|hour)s?\b', text.lower())
    if trigger['type'] == 'schedule' and interval:
        trigger['cron'] = f'*/{interval[1]} * * * *' if interval[2] == 'minute' else f'0 */{interval[1]} * * *'
    target_ids = list(dict.fromkeys(name for pair in targets if (name := system(pair))))
    rules = []
    try:
        _, declared = inline_rules(text)
    except Exception:
        declared = []
    for stage, condition, _, _ in declared:
        negate = stage == 'Filters'
        inner = re.fullmatch(r'not \((.*)\)', condition)
        if inner:
            condition, negate = inner[1], not negate
        match = re.fullmatch(r'\$\{input\.request\.([\w.]+)\}\s*(=|!=|>=|<=|>|<)\s*(.+)', condition)
        if match:
            op = match[2]
            if negate:
                op = {'=': '!=', '!=': '=', '>': '<=', '<': '>=', '>=': '<', '<=': '>'}[op]
            rules.append({'kind': 'filter' if stage == 'Filters' else 'validate', 'field': match[1], 'op': op,
                          'value': json.loads(match[3]) if match[3][:1] in '"0123456789-' else match[3]})
    routes = []
    try:
        _, route = extract_route(text)
    except Exception:
        route = None
    if route:
        match = re.search(r'\$\{input\.request\.([\w.]+)\}\s*(=|!=|>=|<=|>|<)\s*(.+)', route[1])
        if match:
            routes.append({'field': match[1], 'op': match[2], 'value': json.loads(match[3]) if match[3][:1] in '"0123456789-' else match[3],
                           'destination': system(route[2][1]) or ''})
    retry = None
    match = re.search(r'\bretry (?:the )?(?:publication|publisher|delivery|send) (?:up to )?(once|twice|\d{1,4} times?)\b'
                      r'(?: (?:every|after) (\d{1,6}) seconds?)?', text, re.I)
    if match:
        retry = {'count': int({'once': '1', 'twice': '2'}.get(match[1].lower(), match[1].split()[0])),
                 'intervalSeconds': int(match[2]) if match[2] else None, 'backoff': None, 'on': [], 'notOn': []}
    return {'sources': source_ids, 'destinations': target_ids, 'trigger': trigger, 'rules': rules, 'routes': routes,
            'retry': retry, 'onError': [], 'enrichment': [], 'operations': [], 'mappings': [], 'formats': [], 'ack': False,
            'flows': 1, 'ambiguous': bool(unresolved) or not (source_ids and target_ids)}


def current(text):
    return predicted(understand(text))


TARGETS = {'sources': 0.95, 'destinations': 0.95, 'trigger': 0.95, 'conditions': 0.85}


class LanguageCorpusTests(unittest.TestCase):
    def test_corpus_size_and_holdout_are_separate(self):
        tuned, held = load('ai_language_corpus.json'), load('ai_language_heldout.json')
        self.assertGreaterEqual(len(tuned) + len(held), 150)
        self.assertGreaterEqual(len(held), 30)
        self.assertFalse({e['id'] for e in tuned} & {e['id'] for e in held})
        self.assertFalse({e['text'] for e in tuned} & {e['text'] for e in held})

    def test_tuned_corpus_meets_accuracy_targets(self):
        accuracy, _, misses = evaluate(load('ai_language_corpus.json'), current)
        for name, floor in TARGETS.items():
            self.assertGreaterEqual(accuracy[name], floor, f'{name}: {accuracy[name]:.1%} misses {misses[name]}')
        for name in ('schedule', 'retry', 'onError', 'mappings', 'ambiguity'):
            self.assertGreaterEqual(accuracy[name], 0.85, f'{name}: {accuracy[name]:.1%} misses {misses[name]}')

    def test_held_out_corpus_does_not_regress(self):
        # The held-out floor is set below the measured value; it guards regressions only.
        accuracy, _, misses = evaluate(load('ai_language_heldout.json'), current)
        for name in ('sources', 'destinations', 'trigger'):
            self.assertGreaterEqual(accuracy[name], 0.80, f'{name}: {accuracy[name]:.1%} misses {misses[name]}')

    def test_understanding_beats_the_baseline(self):
        entries = load('ai_language_corpus.json') + load('ai_language_heldout.json')
        before, _, _ = evaluate(entries, baseline)
        after, _, _ = evaluate(entries, current)
        for name in ('sources', 'destinations', 'trigger', 'conditions', 'retry'):
            self.assertGreater(after[name], before[name], name)


def report(stream=sys.stdout):
    for label, name, interpret in (('baseline', 'ai_language_corpus.json', baseline), ('tuned', 'ai_language_corpus.json', current),
                                   ('baseline', 'ai_language_heldout.json', baseline), ('held-out', 'ai_language_heldout.json', current)):
        accuracy, totals, misses = evaluate(load(name), interpret)
        print(f'\n{label} · {name}', file=stream)
        for dimension in DIMENSIONS:
            hit, count = totals[dimension]
            extra = '' if label == 'baseline' else ' ' + ','.join(misses[dimension][:12])
            print(f'  {dimension:<13} {accuracy[dimension]:6.1%}  ({hit}/{count}){extra}', file=stream)


if __name__ == '__main__':
    report()
