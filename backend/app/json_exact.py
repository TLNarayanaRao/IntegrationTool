"""JSON encoding that keeps Decimal values exact.

Parsers (xs:decimal, CSV decimal fields, script arithmetic) produce ``Decimal``
for amounts a float cannot hold exactly. The standard library cannot encode a
Decimal, and converting it to float would round it, so every place that
serializes payload data uses :func:`dumps_exact`, which writes a Decimal as the
exact JSON number it represents.

Database drivers and Excel sheets return dates, times, UUIDs and binary values.
JSON has no such types: they are written as ISO 8601, UUID and Base64 text.
"""
from __future__ import annotations

import base64
import json
import math
import re
import uuid
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from .text_safety import json_surrogates


def decimal_text(value: Decimal) -> str:
    if not value.is_finite():
        raise ValueError('Out of range decimal values are not JSON compliant: ' + str(value))
    return str(value)


_JSON_TYPES = frozenset((str, int, float, bool, type(None), Decimal))


def scalar_text(value: Any) -> str | None:
    """Text of a value that JSON and XML have no type for; None for any other value."""
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return base64.b64encode(value).decode('ascii')
    return str(value) if isinstance(value, uuid.UUID) else None


def jsonable(value: Any) -> Any:
    """``value`` with every date, time, UUID and binary value as text. Unchanged parts are not copied."""
    if type(value) in _JSON_TYPES:
        return value
    if isinstance(value, dict):
        changed = {key: new for key, item in value.items()
                   if type(item) not in _JSON_TYPES and (new := jsonable(item)) is not item}
        return {**value, **changed} if changed else value
    if isinstance(value, (list, tuple)):
        items = [jsonable(item) for item in value]
        return items if any(new is not old for new, old in zip(items, value)) else value
    text = scalar_text(value)
    return value if text is None else text


def dumps_exact(value: Any, *, default: Callable[[Any], Any] | None = None, half_characters: bool = True, **kwargs) -> str:
    """``json.dumps`` that writes ``Decimal`` values as exact JSON numbers.

    Binary values, such as a database BLOB, are written as Base64 text, and
    dates and times as ISO 8601 text.

    Half of an emoji is written as its JSON escape. With ``half_characters=False`` it stays
    in the text, so that writing the text as UTF-8 refuses it.

    ``default`` is still honoured for any other non-JSON type.
    """
    tokens: dict[str, str] = {}
    nonce: list[str] = []

    def encode(item: Any) -> Any:
        if isinstance(item, Decimal):
            if not nonce:
                nonce.append(uuid.uuid4().hex)
            token = f'@@mina-decimal-{nonce[0]}-{len(tokens)}@@'
            tokens[token] = decimal_text(item)
            return token
        if default in (None, str) and (text := scalar_text(item)) is not None:
            return text
        if default is not None:
            return default(item)
        raise TypeError(f'Object of type {type(item).__name__} is not JSON serializable')

    content = json.dumps(value, default=encode, **kwargs)
    if half_characters: content = json_surrogates(content)
    if not tokens:
        return content
    # One pass over the output: replacing token by token was quadratic in the
    # number of Decimal values (20k decimals took ~10 s).
    pattern = re.compile('"(@@mina-decimal-' + nonce[0] + r'-\d+@@)"')
    return pattern.sub(lambda match: tokens[match.group(1)], content)


def canonical_json(value: Any) -> str:
    """The same text for the same JSON value, before and after it was sent.

    A database Decimal 19.90 and the 19.9 a receiver parses are one number, so
    the value is read back once before it is written with sorted keys.
    """
    options = {'sort_keys': True, 'separators': (',', ':'), 'ensure_ascii': False, 'allow_nan': False}
    return dumps_exact(loads_exact(dumps_exact(value, **options)), **options)


def same_numbers(value: Any) -> Any:
    """``value`` with equal numbers written the same way: 10, 10.0 and Decimal('10.00') are one number.

    Only for comparing; true and 1 stay different values.
    """
    if isinstance(value, (float, Decimal)):
        if not (value.is_finite() if isinstance(value, Decimal) else math.isfinite(value)):
            return str(value)
        sign, digits, exponent = (value if isinstance(value, Decimal) else Decimal(repr(value))).as_tuple()
        while len(digits) > 1 and digits[-1] == 0:
            digits, exponent = digits[:-1], exponent + 1
        if digits == (0,):
            return 0
        number = Decimal((sign, digits, exponent))
        return int(number) if 0 <= exponent <= 400 else number
    if isinstance(value, dict):
        return {key: same_numbers(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [same_numbers(item) for item in value]
    return value


def dumps_exact_bytes(value: Any, **kwargs) -> bytes:
    return dumps_exact(value, **kwargs).encode('utf-8')


def exact_float(text: str, number: float | None = None) -> Any:
    """``json.loads`` ``parse_float`` hook that never rounds a written decimal.

    Returns the float when it holds the written value exactly (1.10, 0.5, 1e3)
    and a ``Decimal`` otherwise (12345678901234567.89). Non-finite floats are
    returned unchanged so callers keep their own finite-number policy.
    """
    number = float(text) if number is None else number
    if not math.isfinite(number):
        return number
    shortest = repr(number)
    if shortest == text:
        return number  # Most JSON numbers are written in shortest form: no Decimal needed.
    try:
        exact = Decimal(text)
    except InvalidOperation:
        return number
    return number if Decimal(shortest) == exact else exact


def loads_exact(text: str | bytes, **kwargs) -> Any:
    """``json.loads`` that keeps every decimal digit (see :func:`exact_float`)."""
    kwargs.setdefault('parse_float', exact_float)
    try:
        return json.loads(text, **kwargs)
    except RecursionError:
        # The same kind of error as any other document that cannot be read, so callers answer it as invalid JSON.
        raise json.JSONDecodeError('JSON is nested too deeply', text if isinstance(text, str) else '', 0) from None
