"""What the Studio Debug logs show about one step: input, configuration, output, variables and the path taken.

Every value is a short, masked preview. A job can carry a document of many
megabytes, and Studio reads the logs more than once a second.
"""
from __future__ import annotations

import re
from collections import deque
from datetime import date, datetime, time
from decimal import Decimal

MAX_ENTRIES = 200  # log entries that keep their details; older ones keep their message
MAX_NODES, MAX_TEXT, MAX_ITEMS, MAX_DEPTH = 250, 500, 20, 8
MAX_CHARACTERS = 4000
MASK = '••••••'
_SECRET = re.compile(r'password|passwd|passphrase|secret|(?:^|[-_.]|access|refresh|bearer|auth|id)token$|private.?key|credential|'
                     r'service.?account|api.?key$|access.?key$|^(?:proxy-)?authorization$|^(?:set-)?cookie$', re.I)
# The same secrets inside a text: a URL with a login, an Authorization value, and JSON, XML, form or connection-string fields.
_NAMED = r'(?:password|passwd|passphrase|secret|api[_-]?key|access[_-]?key|private[_-]?key|(?:access|refresh|bearer|auth|id)[_-]?token)'
_IN_TEXT = (
    (re.compile(r'(://[^/\s:@]*:)(?!\$\{)[^/\s@]+(?=@)'), rf'\1{MASK}'),
    (re.compile(r'\b((?i:bearer))\s+(?!\$\{)[\w.~+/=-]{6,}'), rf'\1 {MASK}'),
    (re.compile(r'\b((?i:basic))\s+(?=[a-z]*[A-Z\d+/=])[\w+/=]{6,}'), rf'\1 {MASK}'),
    (re.compile(rf'(<[\w.:-]{{0,60}}{_NAMED}(?:\s[^>]*)?>)(?!\$\{{)[^<]+', re.I), rf'\1{MASK}'),
    (re.compile(rf'({_NAMED}\\?["\']?\s*[:=]\s*\\?["\'])(?!\$\{{)[^"\'\\]+', re.I), rf'\1{MASK}'),
    (re.compile(rf'({_NAMED}\s*[:=]\s*)(?![\s"\'\\]|\$\{{|{MASK})[^&;,\s"\'<>}}]+', re.I), rf'\1{MASK}'),
)
# Mapping rules are shown as the input that they produced.
_OMIT = {'inputMappings', 'inputOccurrences', 'outputs', 'position', 'advanced', 'errorPolicy'}


def secret_values(project, environment):
    """Texts that must never appear in a log: the protected properties of the environment."""
    found = set()
    for item in (getattr(project, 'properties', None) or {}).get(environment, ()):
        value = str(item.value or '')
        if len(value) >= 4 and (item.data_type == 'password' or _SECRET.search(item.key)):
            found.add(value)
    return sorted(found, key=len, reverse=True)


def preview(value, secrets=()):
    """A copy of ``value`` that is small, can be written as JSON and has no secret."""
    budget = [MAX_NODES, MAX_CHARACTERS]

    def text(item):
        original = len(item)
        item = item[:MAX_TEXT + 200]  # a secret that crosses the cut is still recognised
        for secret in secrets:
            item = item.replace(secret, MASK)
        for pattern, shown in _IN_TEXT:
            item = pattern.sub(shown, item)
        kept = item[:max(0, min(MAX_TEXT, budget[1]))]
        budget[1] -= len(kept)
        complete = len(kept) == len(item) and original <= MAX_TEXT + 200
        return kept if complete else f'{kept}… ({original:,} characters)'

    def walk(item, depth):
        budget[0] -= 1
        if item is None or isinstance(item, (bool, int, float)):
            return item if not isinstance(item, float) or item == item and abs(item) != float('inf') else str(item)
        if isinstance(item, str):
            return text(item)
        if isinstance(item, (bytes, bytearray, memoryview)):
            return f'({len(item):,} bytes)'
        if isinstance(item, (Decimal, date, datetime, time)):
            return str(item)
        if isinstance(item, dict):
            if depth >= MAX_DEPTH or budget[0] <= 0 or budget[1] <= 0:
                return f'… ({len(item):,} fields)'
            result = {}
            # Headers also come as a list of {name, value}.
            pair = isinstance(item.get('name'), str) and _SECRET.search(item['name'])
            for index, (key, child) in enumerate(item.items()):
                if budget[0] <= 0 or budget[1] <= 0 or index >= 100:
                    result['…'] = f'{len(item) - index:,} more fields'
                    break
                name = str(key)[:200]
                budget[1] -= len(name)
                hidden = child not in (None, '', False, True) if isinstance(child, (str, int, float, bool)) else False
                result[name] = MASK if hidden and (_SECRET.search(name) or pair and name == 'value') and not str(child).startswith('${') else walk(child, depth + 1)
            return result
        if isinstance(item, (list, tuple, set, frozenset, deque)):
            if depth >= MAX_DEPTH or budget[0] <= 0 or budget[1] <= 0:
                return f'… ({len(item):,} items)'
            result = []
            for index, child in enumerate(item):
                if index >= MAX_ITEMS or budget[0] <= 0 or budget[1] <= 0:
                    result.append(f'… {len(item) - index:,} more items')
                    break
                result.append(walk(child, depth + 1))
            return result
        return f'({type(item).__name__})'

    return walk(value, 0)


def configuration(activity, project):
    """The settings as the developer entered them, so a property reference stays a reference."""
    settings = {key: value for key, value in activity.config.items()
                if key not in _OMIT and not key.startswith('_') and value not in (None, '', [], {})}
    connection = next((item.name for item in getattr(project, 'resources', ()) if item.id == settings.get('resourceId')), None)
    if connection:
        settings.pop('resourceId')
        settings = {'connection': connection, **settings}
    return settings or None


def attach(state, **sections):
    """Add details to the newest log entry, and take them from the oldest one that is over the limit."""
    secrets = state.get('_logSecrets')
    if secrets is None:
        secrets = state['_logSecrets'] = secret_values(state['project'], state.get('environment') or 'local')
    entry = state['logs'][-1]
    shown = {}  # a step that hands its input on has the same value twice
    for value in sections.values():
        if value is not None and id(value) not in shown:
            shown[id(value)] = preview(value, secrets)
    entry['details'] = {key: shown[id(value)] for key, value in sections.items() if value is not None}
    kept = state.setdefault('_detailedLogs', deque())
    kept.append(entry)
    while len(kept) > MAX_ENTRIES:
        kept.popleft()['details'] = None  # the key stays: another thread may be reading the entry


def step_input(activity, ctx, previous):
    """The mapped input of an activity, or the payload that it received."""
    mapped = ctx.get('_resolvedActivityInputs', {}).get(activity.id)
    return mapped if mapped is not None or activity.config.get('inputMappings') else previous


def changed_variables(before, after):
    changed = {key: value for key, value in after.items() if key not in before or before[key] is not value}
    return changed or None


def transition_text(task, activity, outgoing, taken):
    """The path after an activity, and the conditions that were not met."""
    names = {item.id: item.name for item in task.activities}
    chosen = {edge.id for edge in taken}

    def describe(edge):
        if edge.type == 'success_condition':
            return f'{names.get(edge.target, edge.target)} (condition: {(edge.condition or edge.label or "XPath")[:200]})'
        return names.get(edge.target, edge.target) + (' (no matching condition)' if edge.type == 'success_no_match' else '')
    skipped = [describe(edge) for edge in outgoing if edge.id not in chosen and edge.type not in ('error', 'success_no_match')]
    path = ', '.join(describe(edge) for edge in taken)
    message = f'Transition: {activity.name} → {path}' if path else f'{activity.name}: no transition was taken'
    return message + (f'. Not taken: {", ".join(skipped)}' if skipped else '')
