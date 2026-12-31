"""Literal syntax shared by generic Input mappings and standalone Python code."""
import copy
import json
import math
import re
from decimal import Decimal
from typing import Any
from .mapper import quoted_literal

# Unquoted numbers become numbers only when that loses nothing: identifiers
# with leading zeros (00012345), an explicit "+", or formatted decimals such as
# 1.10 or 5. stay text, exactly as written.
_NUMBER = re.compile(r'-?(?:0|[1-9]\d*)(?:\.\d*[1-9])?(?:[eE][+-]?\d+)?')


def parse_literal(value):
    if not isinstance(value, str): return value, False
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        return quoted_literal(text), True
    if text in ('true', 'false', 'null'): return json.loads(text), True
    if _NUMBER.fullmatch(text):
        if not any(char in text for char in '.eE'):
            return int(text), True
        number = float(text)
        # Keep values a float cannot hold exactly (too many digits) as text.
        if math.isfinite(number) and Decimal(repr(number)) == Decimal(text):
            return number, True
        return value, False
    if text.startswith(('{', '[')):
        try: return json.loads(text), True
        except (ValueError, TypeError): pass
    return value, False


def merge_mapped_input(target, values, mappings, parent=''):
    """Replace mapped fields, retaining defaults only on intermediate objects."""
    for key, value in values.items():
        path = f'{parent}.{key}' if parent else key
        if path not in mappings and isinstance(value, dict) and isinstance(target.get(key), dict):
            target[key] = dict(target[key])
            merge_mapped_input(target[key], value, mappings, path)
        else:
            target[key] = copy.deepcopy(value)


CALL_PROPERTIES = '$properties'  # Input target of the optional properties a Call Sub Task sends


def call_properties(values: dict, mappings: dict | None):
    """Split the resolved inputs of a Call Sub Task.

    Returns (properties, payload values, payload mappings, problems). The properties are rows
    of name and value ($properties.0.name) or a whole object, such as ${context.properties}."""
    mappings = mappings or {}
    own = lambda path: path == CALL_PROPERTIES or str(path).startswith(CALL_PROPERTIES + '.')
    if CALL_PROPERTIES not in values and not any(own(path) for path in mappings):
        return {}, values, mappings, []
    raw = values.get(CALL_PROPERTIES)
    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except ValueError:
            pass  # reported below
    result, problems = {}, []

    def add(row):
        name = row.get('name')
        name = '' if name is None else str(name).strip()
        if name:
            result[name] = copy.deepcopy(row.get('value'))
        elif row.get('value') not in (None, ''):
            problems.append('A property without a name was not sent to the Sub Task')

    if isinstance(raw, dict):
        named = {key: value for key, value in raw.items() if not str(key).isdecimal()}
        if named and set(named) <= {'name', 'value'} and 'name' in named:
            add(named)
        else:
            result.update(copy.deepcopy(named))
        for key in sorted((key for key in raw if str(key).isdecimal()), key=int):
            add(raw[key]) if isinstance(raw[key], dict) else result.__setitem__(str(key), raw[key])
    elif isinstance(raw, list):
        for row in raw:
            if isinstance(row, dict):
                add(row)
            elif row is not None:
                problems.append('A property that is not a name and value was not sent to the Sub Task')
    elif raw not in (None, ''):
        problems.append('The properties were not sent to the Sub Task: map an object or names and values')
    payload = {key: value for key, value in values.items() if key != CALL_PROPERTIES}
    rules = {}
    for key, rule in mappings.items():
        if key == '$occurrences' and isinstance(rule, list):
            rule = [item for item in rule if not (isinstance(item, dict) and own(item.get('target', '')))]
            if not rule:
                continue
        if not own(key):
            rules[key] = rule
    return result, payload, rules, problems


def mapped_boundary(values: dict, wrapper: str, fallback: Any, mappings: dict | None = None):
    # Unconfigured boundaries pass through. A configured projection that
    # selected no fields must never leak the original document instead.
    if not values:
        mappings = mappings or {}
        if any(key != '$occurrences' for key in mappings):
            return values
        copies = mappings.get('$occurrences')
        if isinstance(copies, list) and any(
            isinstance(rule, dict) and rule.get('duplicateOf') and not rule.get('parentOccurrenceId')
            and rule.get('enabled', True) and not rule.get('pending')
            and (rule.get('select') or rule.get('source')) for rule in copies
        ):
            return values
        return fallback
    return values[wrapper] if set(values) == {wrapper} else values
