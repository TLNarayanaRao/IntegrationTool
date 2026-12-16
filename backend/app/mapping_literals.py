"""Literal syntax shared by generic Input mappings and standalone Python code."""
import ast
import copy
import json
import re
from typing import Any


def parse_literal(value):
    if not isinstance(value, str): return value, False
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        return ast.literal_eval(text), True
    if text in ('true', 'false', 'null'): return json.loads(text), True
    if re.fullmatch(r'[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?', text):
        return float(text) if any(char in text for char in '.eE') else int(text), True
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
