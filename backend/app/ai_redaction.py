"""Mask credentials that a user pasted into a requirement before it is echoed back."""
from __future__ import annotations

import re

_SECRET_SETTING = re.compile(
    r'''(?P<key>\b(?:client[_ ]?secret|password|passwd|pwd|secret|api[_ -]?key|access[_ -]?key|private[_ -]?key|token|bearer(?:\s+token)?|'''
    r'''auth(?:orization)?)\b["']?\s*(?:[:=]|\bis\b)\s*)(?P<value>"[^"\n]*"|'[^'\n]*'|[^\s,;]+)''', re.I)
_BEARER = re.compile(r'\b(Bearer)\s+[A-Za-z0-9._~+/=-]{8,}', re.I)
_URL_USER = re.compile(r'(?P<scheme>\b[a-z][a-z0-9+.-]*://)(?P<user>[^/\s:@]+)(?::(?P<password>[^/\s@]*))?@', re.I)
_KEY_LIKE = re.compile(r'\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{8,}\b|\bAKIA[0-9A-Z]{16}\b|\bgh[pousr]_[A-Za-z0-9]{20,}\b|'
                       r'\bxox[abpr]-[A-Za-z0-9-]{10,}\b|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b')
MASK = '[redacted]'


def redact(text: str) -> str:
    """Replace inline passwords, keys, tokens and URL user information with a mask."""
    if not isinstance(text, str) or not text:
        return text
    text = _SECRET_SETTING.sub(lambda m: m['key'] + MASK, text)
    text = _BEARER.sub(lambda m: m[1] + ' ' + MASK, text)
    text = _URL_USER.sub(lambda m: m['scheme'] + MASK + '@', text)
    return _KEY_LIKE.sub(MASK, text)


def redact_value(value):
    """Redact every string inside a JSON-like value."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, dict):
        return {key: redact_value(item) for key, item in value.items()}
    return value
