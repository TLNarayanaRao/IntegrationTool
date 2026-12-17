"""Shared deployment value handling for MINA workers and Engine Python."""
import json
import math
from pathlib import Path
from typing import Any


def deployment_overrides(file: str, inline: str) -> dict[str, Any]:
    """Apply file first and inline last. Keep secret values out of diagnostics."""
    overrides = {}
    for name, source in (('MINA_SECRET_FILE', file), ('MINA_SECRET_VALUES', inline)):
        if not source:
            continue
        try:
            supplied = json.loads(Path(source).read_text(encoding='utf-8-sig') if name.endswith('_FILE') else source)
            if not isinstance(supplied, dict):
                raise ValueError()
        except (OSError, ValueError, RecursionError):
            raise ValueError(f'{name} must provide a readable JSON object') from None
        overrides.update(supplied)
    return overrides


def typed_override(kind: str, value: Any) -> Any:
    """Validate explicit profile overrides without loading optional engine dependencies."""
    if kind in ('integer', 'long'):
        if type(value) is int:
            return value
        if isinstance(value, str):
            return int(value)
        raise ValueError('Expected an integer')
    if kind == 'number':
        if type(value) is int:
            return value
        if isinstance(value, str):
            value = float(value)
        if type(value) is float and math.isfinite(value):
            return value
        raise ValueError('Expected a finite number')
    if kind == 'boolean':
        if isinstance(value, bool):
            return value
        if type(value) is int and value in (0, 1):
            return bool(value)
        if isinstance(value, str):
            token = value.strip().lower()
            if token in ('true', 'yes', 'on', '1'):
                return True
            if token in ('false', 'no', 'off', '0'):
                return False
        raise ValueError('Expected a Boolean')
    if kind == 'json':
        value = json.loads(value) if isinstance(value, str) else value
        # Reject non-finite floats, including nested values and overflowed exponents.
        json.dumps(value, allow_nan=False)
    return value
