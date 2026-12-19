"""Stateless keyed batch operations shared by Studio previews and Engine Python."""
import json
import math

from .faults import MinaFault


def invalid(message):
    raise MinaFault(message, fault_type='InvalidInputException')


def keyed(rows, path, label):
    if not isinstance(rows, list):
        invalid(f'{label} must be an array of objects')
    parts = path.split('.') if isinstance(path, str) else []
    if not parts or not all(part.strip() for part in parts):
        invalid(f'Enter a valid key path for {label}')
    for number, row in enumerate(rows, 1):
        value = row
        for part in parts:
            value = value.get(part) if isinstance(value, dict) else None
        if (type(value) not in (str, int, float) or
                isinstance(value, str) and not value.strip() or
                isinstance(value, float) and not math.isfinite(value)):
            invalid(f'{label} row {number} needs a nonblank string or numeric key at {path}')
        yield number, value, row


def index(rows, path, label):
    result = {}
    for number, key, row in keyed(rows, path, label):
        if key in result:
            invalid(f'{label} row {number} has a duplicate key at {path}')
        result[key] = row
    return result


def same(a, b):
    # JSON booleans must not compare equal to the numbers 0 and 1.
    if type(a) is not type(b):
        return type(a) in (int, float) and type(b) in (int, float) and a == b
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def execute(operation, cfg):
    path = cfg.get('recordKey') or 'id'
    if operation == 'join_records':
        mode = cfg.get('joinMode') or 'Left'
        if mode not in ('Left', 'Inner'):
            invalid('Choose Left or Inner for the join mode')
        lookup = index(cfg.get('referenceRows'), cfg.get('referenceKey') or path, 'Reference')
        joined, missing = [], 0
        for _, key, row in keyed(cfg.get('records'), path, 'Records'):
            match = lookup.get(key)
            if match is None:
                missing += 1
                if mode == 'Inner':
                    continue
            joined.append({'record': row, 'match': match})
        return {'joined': joined, 'matchedCount': len(cfg['records']) - missing, 'unmatchedCount': missing}
    if operation != 'compare_records':
        invalid('Unknown record operation')
    previous = index(cfg.get('previousRows'), path, 'Previous')
    current = index(cfg.get('currentRows'), path, 'Current')
    inserted, updated = [], []
    for key, row in current.items():
        old = previous.pop(key, None)
        if old is None:
            inserted.append(row)
        elif not same(old, row):
            updated.append({'before': old, 'after': row})
    return {'inserted': inserted, 'updated': updated, 'deleted': list(previous.values()),
            'unchangedCount': len(current) - len(inserted) - len(updated)}


def preview(payload):
    source = payload.get('input')
    if not isinstance(source, str) or len(source) > 250000:
        invalid('Provide up to 250,000 characters of JSON')
    try:
        cfg = json.loads(source)
        if not isinstance(cfg, dict):
            invalid('Provide a JSON object with the two input arrays')
        result = execute(payload.get('operation'), cfg)
        # A single large reference row may be matched thousands of times.
        chunks, size = [], 0
        for chunk in json.JSONEncoder(indent=2, allow_nan=False).iterencode(result):
            size += len(chunk)
            if size > 1000000:
                invalid('Result exceeds the preview limit. Try fewer records.')
            chunks.append(chunk)
        return {'output': ''.join(chunks)}
    except json.JSONDecodeError as exc:
        invalid(f'{exc.msg} at line {exc.lineno}, column {exc.colno}')
    except (ValueError, RecursionError):
        invalid('Check the JSON numbers and nesting depth')

