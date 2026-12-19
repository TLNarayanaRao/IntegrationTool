"""Interpret business-rule prose and propose bounded, local rule fixtures."""
from __future__ import annotations

import ast
from decimal import Decimal
from itertools import chain, islice, product
import json
import math
import re

from .json_exact import dumps_exact, exact_float, loads_exact


QUOTED = r'''"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*' '''.strip()
SENTENCES = re.compile(rf'{QUOTED}|([.!?]+)(?=\s|$)')
JOINS = re.compile(rf'{QUOTED}|\b(?:greater|less) than or equal to\b|\b(and|or)\b', re.I)
DIRECTION = re.compile(r'^(filter(?:\s+out)?|skip|drop|discard|ignore|reject|validate|require)\b\s*', re.I)
SUBJECT = re.compile(r'^(?:(?:the\s+)?(?:orders?|records?|messages?|requests?|rows?|documents?)\s+)?(?:when|where|if|with)\s+', re.I)
COMPARISONS = {
    'greater than or equal to': '>=', 'less than or equal to': '<=', 'no more than': '<=', 'no less than': '>=',
    'at least': '>=', 'at most': '<=', 'greater than': '>', 'more than': '>', 'above': '>', 'over': '>', 'exceeds': '>',
    'less than': '<', 'fewer than': '<', 'below': '<', 'under': '<', 'equal to': '=', 'equals': '=',
    'does not equal': '!=', 'not equal to': '!=', 'is not': '!=', 'is': '=',
    '>=': '>=', '<=': '<=', '!=': '!=', '==': '=', '>': '>', '<': '<', '=': '=',
}
FIELD = r'`[^`]+`|[A-Za-z_@][\w@.-]*(?: [A-Za-z_][\w-]*){0,4}?'
QUALIFY = re.compile(rf'^(?P<field>{FIELD})\s+(?:must\s+(?:be\s+)?|to\s+be\s+)?(?:is\s+)?(?P<qualifier>not empty|present|required|missing|empty|non-positive|non-negative|positive|negative)$', re.I)
OPERATOR = '|'.join(re.escape(operator) for operator in COMPARISONS)
COMPARE = re.compile(rf'^(?P<field>{FIELD})\s*(?:(?:must\s+be|to\s+be|be)\s+)?(?:is\s+(?=(?:{OPERATOR})\s))?(?P<op>{OPERATOR})(?:(?<=[=<>])|(?!\w))\s*(?P<value>.+)$', re.I)
ATOM = re.compile(rf'(?P<literal>{QUOTED}|[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|\b(?:true|false|null)\b)|(?P<ref>\$\{{input\.(?:request|enrichment)(?:\.[^}}]+)?\}})|(?P<op>>=|<=|!=|==|[=<>])', re.I)
OUTCOMES = ('accepted', 'filtered', 'validation-failed')


def _parts(text, pattern):
    start = 0
    for match in pattern.finditer(text):
        if match[1]:
            yield text[start:match.start()], match[1]
            start = match.end()
    yield text[start:], ''


def _path(field):
    field = field.strip('`')
    field = re.sub(r'^input\.request\.', 'request.', field, flags=re.I)
    if field.lower().startswith('the '):
        field = field[4:]
    if ' ' in field:
        first, *rest = field.split()
        field = first.lower() + ''.join(word[:1].upper() + word[1:] for word in rest)
    if not re.fullmatch(r'[A-Za-z_@][\w@-]*(?:\.[\w@-]+)*', field):
        raise ValueError('Use a field name such as amount or customer.id.')
    return '${' + (field if field.startswith(('request.', 'enrichment.')) else 'request.' + field) + '}'


def _value(raw):
    raw = raw.strip()
    words = {'zero': 0, 'one': 1, 'two': 2, 'ten': 10, 'true': True, 'false': False, 'null': None}
    if raw.lower() in words:
        return words[raw.lower()]
    if re.fullmatch(QUOTED, raw):
        return ast.literal_eval(raw)
    if re.fullmatch(r'[+-]?0\d+', raw):
        # Codes such as 007 or a ZIP of 02134 are text. A number would drop
        # the zeros and also match 7 or 2134.
        return raw
    if re.fullmatch(r'[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?', raw):
        if not any(mark in raw for mark in '.eE'):
            return int(raw)
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError('Use a finite numeric comparison value.')
        # Keep every written digit when a float would round the value.
        return exact_float(raw, value)
    return _value_word(raw)


def _value_word(raw):
    if re.fullmatch(r'[A-Za-z_][\w-]*', raw):
        return raw
    raise ValueError('Quote text values with spaces and use explicit field comparisons.')


def _clause(text):
    if match := re.fullmatch(rf'(?:(?:a|an)\s+)?missing\s+({FIELD})', text, re.I):
        return f'{_path(match[1])} = null'
    if match := QUALIFY.fullmatch(text):
        field, test = _path(match['field']), match['qualifier'].lower()
        if test in ('empty', 'not empty', 'present', 'required', 'missing'):
            empty = f'({field} = null or {field} = "")'
            return empty if test in ('empty', 'missing') else 'not ' + empty
        operator = {'positive': '>', 'negative': '<', 'non-positive': '<=', 'non-negative': '>='}[test]
        return f'{field} {operator} 0'
    if match := COMPARE.fullmatch(text):
        # Natural phrasing can repeat the field noun after an unquoted value.
        # Preserve quoted text exactly and never discard unrelated words.
        raw = match['value']
        words = raw.split()
        noun = re.split(r'[._ -]|(?<=[a-z])(?=[A-Z])', match['field'].strip('`'))[-1]
        if len(words) == 2 and words[1].casefold() == noun.casefold() and not re.fullmatch(QUOTED, raw):
            raw = words[0]
        return f"{_path(match['field'])} {COMPARISONS[match['op'].lower()]} {dumps_exact(_value(raw), ensure_ascii=False)}"
    raise ValueError('Use a field comparison such as “status is CANCELLED” or “amount is at most zero”.')


_ITEM = r'(?:(?:this|that|the|entire|whole|incoming|input)\s+)*(?:request|message|order|record|document|transaction)s?'
_PROCESS = rf'process\s+(?:{_ITEM}|it)'
_FILTER = rf'(?:skip|drop|discard|filter(?: out)?|ignore|do not process)\s+(?:{_ITEM}|it)'


_REJECT = rf'reject(?:\s+(?:{_ITEM}|it))?'


# Collapse equivalent absence tests before splitting boolean clauses.
# Quoted text is a literal, even if it contains one of these phrases.
_ABSENCE = re.compile(
    rf'{QUOTED}|\bis\s+(?:missing|null|empty)\s+or\s+(?:missing|null|empty)(?=\s+(?:and|or)\b|$)', re.I)


def _condition(text):
    text = _ABSENCE.sub(lambda m: m[0] if m[0][0] in ("'", '"') else 'is empty', text.strip())
    return ' '.join(f'{_clause(part.strip())} {join.lower()}'.rstrip() for part, join in _parts(text, JOINS))


def infer_rule(sentence):
    sentence = re.sub(r'^(?:\s*[-*]\s+|\s*\d+[.)]\s+)', '', sentence).strip()
    sentence = re.sub(r'\s*[,;]?\s+(?:otherwise|else)\s*,?\s*(?:process|continue processing)\s+(?:it|' + _ITEM + r')$', '', sentence, flags=re.I)
    if only := re.fullmatch(rf'process\s+(?:it|{_ITEM})\s+only\s+(?:when|if)\s+(.+)', sentence, re.I):
        condition = _condition(only[1])
        return 'Filters', f'not ({condition})'
    # The action on the negative branch determines whether a failed
    # acceptance condition is a filter or a validation failure.
    pair = re.fullmatch(
        rf'(?:(?:if|when)\s+)?(.+?)(?:\s*,?\s+then\s+|,\s*){_PROCESS}\s*[,;]?\s*(?:and\s+)?'
        rf'(?:(?:else|otherwise)\s*[,]?\s*|(?:(?:if|when)\s+)?(.+?)\s*,?\s+then\s+)'
        rf'(?P<action>{_FILTER}|{_REJECT})', sentence, re.I)
    if pair:
        stage = 'Validations' if pair['action'].lower().startswith('reject') else 'Filters'
        if not pair[2]:
            return stage, f'not ({_condition(pair[1])})'
        accepted = _clause(pair[1].strip())
        rejected = _clause(pair[2].strip())
        if not any(accepted.replace(f' {op} ', f' {inverse} ', 1) == rejected and f' {op} ' in accepted
                   for op, inverse in (('=', '!='), ('!=', '='), ('>', '<='), ('<', '>='), ('>=', '<'), ('<=', '>'))):
            raise ValueError('The process and filter conditions must be opposites. Specify a single Filter when rule.')
        return stage, rejected
    reject = re.fullmatch(
        rf'(?:if|when)\s+(.+?)\s*,?\s+(?:then\s+)?{_REJECT}'
        r'(?:\s+and\s+(?:end|stop|terminate)\s+(?:(?:the|this)\s+)?(?:flow|process|processing))?', sentence, re.I)
    if reject:
        return 'Validations', _condition(reject[1])
    # Accept condition-first instructions, including compact workbook notation.
    condition_first = re.fullmatch(
        rf'(?:(?:if|when)\s+)?(.+?)\s*,?\s+(?:then\s+)?{_FILTER}'
        r'(?:\s+and\s+(?:end|stop|terminate)\s+(?:(?:the|this)\s+)?(?:flow|process|processing))?', sentence, re.I)
    if condition_first:
        condition = re.sub(r'^(?:from (?:the )?input request[, ]+)?(?:if |when )?(?:any )?(?:element |field )?',
                           '', condition_first[1], flags=re.I)
        sentence = 'Skip when ' + condition
    if re.match(r'^(?:filter|skip|drop|discard|ignore)\b', sentence, re.I):
        sentence = re.sub(r'\s+and\s+(?:end|stop|terminate)\s+(?:(?:the|this)\s+)?(?:flow|process|processing)$', '', sentence, flags=re.I)
    reverse = re.fullmatch(r'if\s+(.+),\s*(?:then\s+)?(skip|drop|filter out|reject)\b.*', sentence, re.I)
    if reverse:
        sentence = f'{reverse[2]} when {reverse[1]}'
    direction = DIRECTION.match(sentence)
    if not direction:
        if re.search(r'\bmust be\b', sentence, re.I) and (QUALIFY.fullmatch(sentence) or COMPARE.fullmatch(sentence)):
            return 'Validations', f'not ({_clause(sentence[0].lower() + sentence[1:])})'
        return None
    verb = direction[1].lower()
    body = re.sub(r'^that\s+', '', sentence[direction.end():], flags=re.I)
    subject = SUBJECT.match(body)
    shorthand = re.fullmatch(r'(cancelled|canceled|duplicate)\s+(?:orders?|records?|messages?|requests?)', body, re.I)
    if verb in ('validate', 'require'):
        if not subject and not (QUALIFY.fullmatch(body) or COMPARE.fullmatch(body)) and not re.match(r'^that\s+', sentence[direction.end():], re.I):
            return None
        stage, invert = 'Validations', True
    elif verb == 'reject':
        stage, invert = 'Validations', False
    elif subject or shorthand:
        stage, invert = 'Filters', False
    else:
        return None  # “Filter data” also describes ordinary transformation work.
    if shorthand:
        body = f'status is {shorthand[1].upper()}'
    elif subject:
        body = body[subject.end():]
        if stage == 'Filters':
            body = re.sub(r'^any\s+(?=[\w@-]+\.)', '', body, flags=re.I)
    condition = _condition(body)
    return stage, f'not ({condition})' if invert else condition


def infer_line(line, number):
    from .ai_build_stages import compile_condition

    remaining, rules = [], []
    # Separate a conditional sentence from neighbouring broker instructions.
    if re.search(_FILTER, line, re.I):
        line = re.sub(rf'{QUOTED}|(?:,\s*(?=(?:(?:if|when)\s+)?[\w.]+\s+is\s+[^,;.!?]+?\bthen\s+{_FILTER})|(?:,\s*|\s+and\s+)(?=(?:use|send|publish)\s+))',
                  lambda m: m[0] if m[0][0] in ('"', "'") else '. ', line, flags=re.I)
    for text, punctuation in _parts(line, SENTENCES):
        location = f'Requirement line {number} (inferred rule)'
        try:
            inferred = infer_rule(text)
            if not inferred:
                remaining.append(text + punctuation)
                continue
            stage, expression = inferred
            rules.append((stage, compile_condition(expression, location), text.strip()[:240], location))
        except (ValueError, SyntaxError) as error:
            raise ValueError(f'{location}: {error}') from error
    return ''.join(remaining).strip(), rules


def _candidate_values(stage_rules):
    values = {}
    for rules in stage_rules.values():
        for condition, _ in rules:
            tokens = list(ATOM.finditer(condition))
            for index, token in enumerate(tokens):
                if not token['ref']:
                    continue
                path = token['ref'][8:-1]
                candidates = values.setdefault(path, [])
                for op, other in ((index+1, index+2), (index-1, index-2)):
                    if not (0 <= other < len(tokens) and 0 <= op < len(tokens) and tokens[op]['op'] and tokens[other]['literal']):
                        continue
                    literal = _value(tokens[other]['literal'])
                    if type(literal) in (int, float, Decimal):
                        step = 1 if type(literal) is int else Decimal('0.5') if type(literal) is Decimal else 0.5
                        candidates.extend((literal, literal-step, literal+step, literal//2 if type(literal) is int else literal/2))
                    elif isinstance(literal, str):
                        candidates.extend((literal, 'OPEN', 'OTHER', ''))
                    else:
                        candidates.extend((literal, 'sample', True, False, ''))
    return {path: list(dict.fromkeys(dumps_exact(v) for v in values))[:8] or ['true', 'false'] for path, values in values.items()}


def generate_policy_samples(stage_rules, source_shape=None):
    from .mapper import evaluate_condition, get_path, set_path
    from .models import AIBuildSample

    desired = ['accepted']
    desired.extend(status for stage, status in zip(('Filters', 'Validations'), OUTCOMES[1:]) if stage_rules.get(stage))
    try:
        candidates = _candidate_values(stage_rules)
    except (ValueError, SyntaxError):
        candidates = {}
    paths = sorted(candidates)
    prefixes = {'.'.join(path.split('.')[:depth]) for path in paths for depth in range(1, len(path.split('.')))}
    supported = (paths and len(paths) <= 16 and
                 all(len(path.split('.')) > 1 and not any(part.isdigit() for part in path.split('.')) for path in paths) and
                 prefixes.isdisjoint(paths))
    cases = {}
    if supported:
        # Probe each field's boundary values as well as combinations. Never
        # synthesize an outcome that the published rule ordering cannot reach
        # with the candidate fixture.
        base = [candidates[path][0] for path in paths]
        assignments = (base[:index] + [value] + base[index+1:] for index, path in enumerate(paths) for value in candidates[path])
        for assignment in chain(assignments, islice(product(*(candidates[path] for path in paths)), 256)):
            fixture = {'request': {}}
            for path, value in zip(paths, assignment):
                set_path(fixture, path, loads_exact(value))
            def shape_arrays(value, schema):
                if isinstance(schema, dict) and schema.get('type') == 'array':
                    return [shape_arrays(value, schema.get('items'))]
                if isinstance(value, dict) and isinstance(schema, dict):
                    return {k: shape_arrays(v, schema.get('properties', {}).get(k)) for k, v in value.items()}
                return value
            fixture['request'] = shape_arrays(fixture['request'], source_shape)
            resolve = lambda text: get_path(fixture, text[8:-1]) if text.startswith('${input.') else _value(text)
            outcome = next((status for stage, status in zip(('Filters', 'Validations'), OUTCOMES[1:])
                            if any(evaluate_condition(f'any-item({condition})' if stage == 'Filters' else condition, resolve)
                                   for condition, _ in stage_rules.get(stage, []))), 'accepted')
            if outcome not in cases:
                cases[outcome] = AIBuildSample(name=f'Generated {outcome}', content=dumps_exact(fixture, indent=2), expected_outcome=outcome)
            if len(cases) == len(desired):
                break
    return ([cases[outcome] for outcome in desired if outcome in cases],
            [{'outcome': outcome, 'message': 'No example found for this outcome. Review rule ordering or add a fixture.'}
             for outcome in desired if outcome not in cases])
