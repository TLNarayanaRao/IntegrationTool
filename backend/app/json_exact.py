"""JSON encoding that keeps Decimal values exact.

Parsers (xs:decimal, CSV decimal fields, script arithmetic) produce ``Decimal``
for amounts a float cannot hold exactly. The standard library cannot encode a
Decimal, and converting it to float would round it, so every place that
serializes payload data uses :func:`dumps_exact`, which writes a Decimal as the
exact JSON number it represents.
"""
from __future__ import annotations

import base64
import json
import math
import re
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any, Callable


def decimal_text(value: Decimal) -> str:
    if not value.is_finite():
        raise ValueError('Out of range decimal values are not JSON compliant: ' + str(value))
    return str(value)


def dumps_exact(value: Any, *, default: Callable[[Any], Any] | None = None, **kwargs) -> str:
    """``json.dumps`` that writes ``Decimal`` values as exact JSON numbers.

    Binary values, such as a database BLOB, are written as Base64 text.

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
        if isinstance(item, (bytes, bytearray, memoryview)) and default in (None, str):
            return base64.b64encode(item).decode('ascii')
        if default is not None:
            return default(item)
        raise TypeError(f'Object of type {type(item).__name__} is not JSON serializable')

    content = json.dumps(value, default=encode, **kwargs)
    if not tokens:
        return content
    # One pass over the output: replacing token by token was quadratic in the
    # number of Decimal values (20k decimals took ~10 s).
    pattern = re.compile('"(@@mina-decimal-' + nonce[0] + r'-\d+@@)"')
    return pattern.sub(lambda match: tokens[match.group(1)], content)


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
    return json.loads(text, parse_float=exact_float, **kwargs)
