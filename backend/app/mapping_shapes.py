"""DataCompose record-shaping functions for integration mappings.

``mapper.apply_function`` dispatches these names here; the relative import links
this module into exported engines with ``mapper.py``, so Map & Test, Studio Run,
Debug and an exported application give the same result.

* ``nestRecords``    flat rows (CSV, SQL joins) -> one header per key with a child array
* ``flattenObject``  nested objects -> one level of path keys (``customer.name``, ``lines[1].sku``)
* ``unflattenObject`` path keys -> nested objects and arrays (the inverse)
* ``validateRecords`` Validate Document rules per record -> accepted / rejected with every error
"""
from __future__ import annotations

import re
from typing import Any

from .mapper import MappingExecutionLimit, _copy_value, mapping_group_identity

MAX_RECORDS = 1_000_000
MAX_KEYS = 1_000_000
MAX_DEPTH = 128
MAX_POSITION = 10_000
_SEGMENT = re.compile(r'(?P<name>[^\[\]]*)(?P<indexes>(?:\[[1-9][0-9]{0,4}\])*)')


def _records(value, name):
    if not isinstance(value, list):
        raise ValueError(f'{name} expects an array of records')
    if len(value) > MAX_RECORDS:
        raise MappingExecutionLimit(f'{name} exceeds {MAX_RECORDS} records')
    return value


def _names(value, name, label, *, allow_empty=False):
    names = [value] if isinstance(value, str) else value
    if (not isinstance(names, list) or not allow_empty and not names or len(names) > 64
            or any(not isinstance(item, str) or not item for item in names) or len(set(names)) != len(names)):
        raise ValueError(f'{name} {label} must be a field name or an array of distinct field names')
    return names


# ---------------------------------------------------------------------------
# nestRecords
# ---------------------------------------------------------------------------

def nest_records(records, keys, child_name='items', child_fields=None):
    """Group flat rows into one object per key with the remaining fields in a child array.

    Groups and children keep first-seen input order. Key values match by value (1 and 1.0 are one
    key, "1" is another); a missing key groups with null. The header copies the key fields of the
    group's first row."""
    rows = _records(records, 'nestRecords')
    keys = _names(keys, 'nestRecords', 'keys')
    if not isinstance(child_name, str) or not child_name or child_name in keys:
        raise ValueError('nestRecords child name must be nonempty text that is not one of the keys')
    fields = None if child_fields is None else _names(child_fields, 'nestRecords', 'child fields')
    groups = {}
    for position, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f'nestRecords record {position}: expected an object')
        identity = tuple(mapping_group_identity(row.get(key)) for key in keys)
        group = groups.get(identity)
        if group is None:
            group = groups[identity] = {key: row.get(key) for key in keys}
            group[child_name] = []
        if fields is None:
            child = {name: value for name, value in row.items() if name not in keys}
        else:
            child = {name: row[name] for name in fields if name in row}
        group[child_name].append(child)
    return list(groups.values())


# ---------------------------------------------------------------------------
# flattenObject / unflattenObject
# ---------------------------------------------------------------------------

def _separator(value, name):
    if value is None: return '.'
    if not isinstance(value, str) or not 1 <= len(value) <= 8 or '[' in value or ']' in value:
        raise ValueError(f'{name} separator must be 1 to 8 characters other than [ and ]')
    return value


def _flatten_one(value, separator, expand_arrays):
    result = {}

    def put(key, item):
        if key in result:
            raise ValueError(f'flattenObject: two fields flatten to the same key {key[:128]!r}')
        if len(result) >= MAX_KEYS:
            raise MappingExecutionLimit(f'flattenObject exceeds {MAX_KEYS} keys')
        result[key] = item

    def walk(item, prefix, depth):
        if depth > MAX_DEPTH:
            raise MappingExecutionLimit('flattenObject: the value is nested too deeply to process')
        if isinstance(item, dict) and item:
            for key, child in item.items():
                walk(child, f'{prefix}{separator}{key}' if prefix else str(key), depth + 1)
        elif isinstance(item, list) and item and expand_arrays:
            for position, child in enumerate(item, 1):
                walk(child, f'{prefix}[{position}]', depth + 1)
        else:
            put(prefix, item)  # scalars, kept arrays and empty containers keep their value

    if not isinstance(value, dict):
        return value
    if not value:
        return {}
    walk(value, '', 0)
    return result


def flatten_object(value, separator='.', arrays='index'):
    """Nested object -> one level of path keys. An array of objects flattens each record.

    arrays="index" (default) writes array items as one-based positions (lines[1].sku), the same
    path syntax DataCompose reads; arrays="keep" leaves arrays as values."""
    separator = _separator(separator, 'flattenObject')
    if arrays not in ('index', 'keep'):
        raise ValueError('flattenObject arrays must be "index" or "keep"')
    expand = arrays == 'index'
    if value is None: return None
    if isinstance(value, list):
        return [_flatten_one(item, separator, expand) for item in _records(value, 'flattenObject')]
    if not isinstance(value, dict):
        raise ValueError('flattenObject expects an object or an array of objects')
    return _flatten_one(value, separator, expand)


_HOLE = object()


def _unflatten_one(value, separator):
    if not isinstance(value, dict):
        return value
    result, sparse = {}, False
    for key, item in value.items():
        key = str(key)
        steps = []
        for segment in key.split(separator):
            match = _SEGMENT.fullmatch(segment)
            if not match or not match['name'] and match['indexes']:
                steps.append(segment)  # not a path segment: keep it as a literal field name
                continue
            if match['name'] or not match['indexes']:
                steps.append(match['name'])
            steps.extend(int(index) for index in re.findall(r'\[(\d+)\]', match['indexes']))
        if len(steps) > MAX_DEPTH:
            raise MappingExecutionLimit('unflattenObject: a key is nested too deeply to process')
        container = result
        for step, following in zip(steps, steps[1:] + [None]):
            last = following is None
            if isinstance(step, int):
                if not isinstance(container, list):
                    raise ValueError(f'unflattenObject: {key[:128]!r} conflicts with a field that is not an array')
                if step > MAX_POSITION:
                    raise MappingExecutionLimit(f'unflattenObject positions are limited to {MAX_POSITION}')
                sparse = sparse or len(container) < step - 1
                while len(container) < step: container.append(_HOLE)
                index, current = step - 1, container[step - 1]
            else:
                if not isinstance(container, dict):
                    raise ValueError(f'unflattenObject: {key[:128]!r} conflicts with a field that is not an object')
                index, current = step, container.get(step, _HOLE)
            if last:
                if current is not _HOLE and not (isinstance(current, dict) and isinstance(item, dict)
                                                 and not current.keys() & item.keys()):
                    raise ValueError(f'unflattenObject: {key[:128]!r} is given more than once')
                # A copy: later path keys must never write into the caller's objects.
                container[index] = {**current, **_copy_value(item)} if current is not _HOLE else _copy_value(item)
                break
            if current is _HOLE:
                current = [] if isinstance(following, int) else {}
                container[index] = current
            container = current

    def holes(item):  # positions that were never written are null
        if isinstance(item, list): return [None if child is _HOLE else holes(child) for child in item]
        if isinstance(item, dict): return {name: holes(child) for name, child in item.items()}
        return item
    return holes(result) if sparse else result


def unflatten_object(value, separator='.'):
    """Path keys -> nested objects; [n] positions (one-based) build arrays and unwritten positions
    are null. An array of objects unflattens each record."""
    separator = _separator(separator, 'unflattenObject')
    if value is None: return None
    if isinstance(value, list):
        return [_unflatten_one(item, separator) for item in _records(value, 'unflattenObject')]
    if not isinstance(value, dict):
        raise ValueError('unflattenObject expects an object or an array of objects')
    return _unflatten_one(value, separator)


# ---------------------------------------------------------------------------
# validateRecords
# ---------------------------------------------------------------------------

def validate_records(records, rules, max_errors=20):
    """Apply Validate Document business rules (required, pattern, range, allowed, compare) to each
    record. Valid records are accepted; every other record is rejected with its one-based position,
    all of its errors (up to max_errors) and the original record. Rule paths are relative to the
    record: "email", "$.customer.id" or "lines[*].qty"."""
    from .data_quality import _rule_errors, _rules
    from .faults import MinaFault
    rows = _records(records, 'validateRecords')
    if isinstance(max_errors, bool) or not isinstance(max_errors, int) or not 1 <= max_errors <= 1000:
        raise ValueError('validateRecords maxErrors must be a whole number from 1 to 1000')
    try:
        rules = _rules({'rules': rules})
        if not rules:
            raise ValueError('validateRecords needs at least one rule')
        accepted, rejected, count = [], [], 0
        for position, row in enumerate(rows, 1):
            if not isinstance(row, dict):
                errors = [{'path': '$', 'message': 'Record must be an object', 'rule': 'type'}]
            else:
                errors = _rule_errors(row, rules, max_errors)[:max_errors]
            if errors:
                count += len(errors)
                rejected.append({'position': position, 'errors': errors, 'record': row})
            else:
                accepted.append(row)
    except MinaFault as error:
        raise ValueError(f'validateRecords: {error}') from None
    return {'accepted': accepted, 'rejected': rejected, 'errorCount': count}


FUNCTIONS = {'nestrecords': nest_records, 'flattenobject': flatten_object,
             'unflattenobject': unflatten_object, 'validaterecords': validate_records}
