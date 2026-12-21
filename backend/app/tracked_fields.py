"""Tracked fields (business keys) of a Task.

A Task may declare up to ``MAX_FIELDS`` tracked fields: a name such as
``orderNumber`` and a reference to a job value, for example
``${input.order.id}`` or ``${activities.Parse.output.records[0].id}``.
Run, Debug and the exported Python engine evaluate them with this module when
a job ends, so the three produce identical values. The result is attached to
the job's lifecycle log entry (``trackedFields``) and ``RunResult``; workers
already ship that log, so the Control Plane can index and search the values.

Evaluation never fails a job: an unusable reference yields a warning text and
the field is skipped. Values are bounded (``MAX_VALUE_CHARS``) and a field
marked ``mask`` keeps only a SHA-256 digest and, for values of at least eight
characters, the last four characters. Task properties are not allowed because
they commonly hold credentials.

This module is pure Python with no package imports: it is linked into the
exported engine unchanged.
"""
from __future__ import annotations

import hashlib
import math
import re
from decimal import Decimal
from typing import Any

MAX_FIELDS = 20
MAX_NAME_CHARS = 64
MAX_EXPRESSION_CHARS = 500
MAX_VALUE_CHARS = 200
MAX_PATH_SEGMENTS = 32
NAME_PATTERN = r'^[A-Za-z_][A-Za-z0-9_.-]{0,63}$'
ROOTS = ('input', 'vars', 'activities', 'tasks', 'context', 'last')
FORBIDDEN_ROOTS = ('properties', 'resources', 'connections', 'secrets', 'env')
_NAME = re.compile(NAME_PATTERN)
_REFERENCE = re.compile(r'^\$\{\s*(.+?)\s*\}$', re.S)
_PLAIN = re.compile(r'[^.\[\]\s\'"{}]+')
_MISSING = object()


def _definition(item: Any) -> tuple[str, str, bool]:
    if isinstance(item, dict):
        return str(item.get('name') or ''), str(item.get('expression') or ''), bool(item.get('mask'))
    return str(getattr(item, 'name', '') or ''), str(getattr(item, 'expression', '') or ''), bool(getattr(item, 'mask', False))


def parse_expression(expression: str) -> tuple[str, list[str | int]]:
    """Split ``${root.a.b[0]['c d']}`` into (root, [segments]); raise ValueError when unusable."""
    text = str(expression or '').strip()
    if not text:
        raise ValueError('Enter a reference such as ${input.order.id}')
    if len(text) > MAX_EXPRESSION_CHARS:
        raise ValueError(f'The reference is longer than {MAX_EXPRESSION_CHARS} characters')
    match = _REFERENCE.fullmatch(text)
    path = match.group(1) if match else text
    if '${' in path or '}' in path:
        raise ValueError('Use one reference such as ${input.order.id}; text and functions are not supported')
    segments: list[str | int] = []
    index, size = 0, len(path)
    expect_name = True
    while index < size:
        char = path[index]
        if char == '.':
            if expect_name:
                raise ValueError('The reference has an empty path segment')
            expect_name = True
            index += 1
            continue
        if char == '[':
            end = path.find(']', index)
            if end < 0:
                raise ValueError('A [ in the reference is not closed')
            inner = path[index + 1:end].strip()
            if inner.isdigit():
                segments.append(int(inner))
            elif len(inner) >= 2 and inner[0] == inner[-1] and inner[0] in '\'"':
                segments.append(inner[1:-1])
            else:
                raise ValueError('Use [number] or [\'name\'] inside brackets')
            index, expect_name = end + 1, False
            continue
        found = _PLAIN.match(path, index)
        if not found or not expect_name:
            raise ValueError(f'Unexpected character {char!r} in the reference')
        segments.append(found.group(0))
        index, expect_name = found.end(), False
    if expect_name or not segments:
        raise ValueError('The reference ends with an empty path segment')
    if len(segments) > MAX_PATH_SEGMENTS:
        raise ValueError(f'The reference has more than {MAX_PATH_SEGMENTS} path segments')
    root = segments[0]
    if not isinstance(root, str):
        raise ValueError('The reference must start with a name such as input or activities')
    if root.lower() in FORBIDDEN_ROOTS:
        raise ValueError(f'{root} values can hold credentials and cannot be tracked')
    if root == 'activities' and len(segments) < 2:
        raise ValueError('Name the activity: ${activities.<activity>.output...}')
    return root, segments[1:]


def validate(definitions: Any) -> list[str]:
    """Problems with a tracked-field list (empty when valid)."""
    problems: list[str] = []
    items = list(definitions or [])
    if len(items) > MAX_FIELDS:
        problems.append(f'A task can track at most {MAX_FIELDS} fields')
    seen: set[str] = set()
    for position, item in enumerate(items, 1):
        name, expression, _mask = _definition(item)
        label = name or f'field {position}'
        if not _NAME.fullmatch(name):
            problems.append(f'Tracked field "{label}": names start with a letter or underscore and use letters, digits, _, . or - (max {MAX_NAME_CHARS})')
        elif name.casefold() in seen:
            problems.append(f'Tracked field "{name}" is declared more than once')
        seen.add(name.casefold())
        try:
            parse_expression(expression)
        except ValueError as exc:
            problems.append(f'Tracked field "{label}": {exc}')
    return problems


def _step(current: Any, segment: str | int) -> Any:
    if isinstance(segment, int):
        if isinstance(current, (list, tuple)) and -len(current) <= segment < len(current):
            return current[segment]
        return _MISSING
    if isinstance(current, dict):
        return current.get(segment, _MISSING)
    if isinstance(current, (list, tuple)) and segment.isdigit():
        return _step(current, int(segment))
    return _MISSING


def _activity_record(records: Any, key: str) -> Any:
    if not isinstance(records, dict):
        return _MISSING
    if key in records:
        return records[key]
    folded = key.casefold()
    for record in records.values():
        if isinstance(record, dict) and str(record.get('name') or '').casefold() == folded:
            return record
    return _MISSING


def resolve(expression: str, ctx: dict) -> Any:
    """The referenced job value, or ``_MISSING``. Raises ValueError for an invalid reference."""
    root, segments = parse_expression(expression)
    if root in ROOTS:
        current = ctx.get(root, _MISSING) if isinstance(ctx, dict) else _MISSING
        if root == 'activities' and segments:
            current = _activity_record(current, str(segments[0]))
            segments = segments[1:]
    else:
        # ``${Parse.records[0].id}``: an activity id or name followed by its output path,
        # the short form mappings already accept.
        current = _activity_record((ctx or {}).get('activities'), root)
        if current is not _MISSING:
            current = current.get('output', _MISSING) if isinstance(current, dict) else _MISSING
    for segment in segments:
        if current is _MISSING:
            break
        current = _step(current, segment)
    return current


def _text(value: Any) -> str | None:
    if value is None or isinstance(value, (dict, list, tuple, set, bytes, bytearray)):
        return None
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return repr(int(value)) if value.is_integer() and abs(value) < 1e16 else repr(value)
    if isinstance(value, (int, Decimal, str)):
        return str(value)
    return str(value)


def digest(value: str) -> str:
    """SHA-256 of a tracked value; the Control Plane hashes search text the same way."""
    return hashlib.sha256(str(value).strip().encode('utf-8')).hexdigest()


def masked_preview(value: str) -> str:
    text = str(value).strip()
    return '…' + text[-4:] if len(text) >= 8 else '****'


def evaluate(definitions: Any, ctx: dict) -> tuple[list[dict[str, Any]], list[str]]:
    """Evaluate tracked fields against a job context.

    Returns ``(fields, warnings)``. A field whose value is absent (for example
    an activity that did not run) is skipped silently; an invalid reference or
    a non-scalar value adds a warning naming the field (never its value).
    """
    fields: list[dict[str, Any]] = []
    warnings: list[str] = []
    for item in list(definitions or [])[:MAX_FIELDS]:
        try:
            name, expression, mask = _definition(item)
            if not _NAME.fullmatch(name):
                continue
            value = resolve(expression, ctx)
            if value is _MISSING:
                continue
            text = _text(value)
            if text is None:
                if value is not None:
                    warnings.append(f'Tracked field "{name}" was not recorded: {expression} is not a single text, number or boolean value')
                continue
            text = text.strip()
            if not text:
                continue
            entry: dict[str, Any] = {'name': name}
            if mask:
                entry.update(value=masked_preview(text), masked=True, hash=digest(text))
            else:
                if len(text) > MAX_VALUE_CHARS:
                    text, entry['truncated'] = text[:MAX_VALUE_CHARS], True
                entry['value'] = text
            fields.append(entry)
        except Exception as exc:  # a tracked field must never fail the job
            warnings.append(f'Tracked field "{_definition(item)[0] or "?"}" could not be evaluated: {type(exc).__name__}: {str(exc)[:200]}')
    return fields, warnings
