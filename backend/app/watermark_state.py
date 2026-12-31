"""Durable, versioned state for incremental integrations on one runtime host."""

from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
import json
import math
import os
from pathlib import Path
import sqlite3
import uuid

from .json_exact import exact_float, jsonable, scalar_text
from .text_safety import json_surrogates


MAX_VALUE_BYTES = 16 * 1024
MAX_VERSION = 2**53 - 1
_MISSING = object()
SCHEMA = """
CREATE TABLE IF NOT EXISTS watermarks (
    namespace TEXT NOT NULL,
    name TEXT NOT NULL,
    version INTEGER NOT NULL,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (namespace, name)
)
"""


class WatermarkStateError(ValueError):
    fault_type = 'WatermarkStateError'


def _name(value, label):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 200 or '\x00' in value:
        raise WatermarkStateError(f'{label} must be nonempty text of at most 200 characters')
    text = value.strip()
    try:
        text.encode('utf-8')
    except UnicodeError:
        raise WatermarkStateError(f'{label} must contain valid Unicode text') from None
    return text


def _encode(value):
    if value is None:
        raise WatermarkStateError('Map a watermark value before saving')
    # MAX(updated_at) of a database and an Excel date cell are kept as ISO 8601 text.
    value = jsonable(value) if type(value) in (dict, list) or scalar_text(value) is not None else value
    # JSON's default encoder coerces dictionary keys and tuples. Reject those
    # conversions because a watermark must retain its exact JSON type on read.
    pending = [iter((value,))]
    visited = 0
    while pending:
        item = next(pending[-1], _MISSING)
        if item is _MISSING:
            pending.pop()
            continue
        visited += 1
        if visited > MAX_VALUE_BYTES:
            raise WatermarkStateError('Watermark values are limited to 16 KiB of JSON')
        if type(item) is list:
            pending.append(iter(item))
        elif type(item) is dict:
            if len(item) > MAX_VALUE_BYTES:
                raise WatermarkStateError('Watermark values are limited to 16 KiB of JSON')
            if any(type(key) is not str for key in item):
                raise WatermarkStateError('Watermark object keys must be strings')
            if any(len(key) > MAX_VALUE_BYTES for key in item):
                raise WatermarkStateError('Watermark values are limited to 16 KiB of JSON')
            pending.append(iter(item.values()))
        elif type(item) is str and len(item) > MAX_VALUE_BYTES:
            raise WatermarkStateError('Watermark values are limited to 16 KiB of JSON')
        elif type(item) is Decimal:
            # Exact decimals (for example a JDBC NUMERIC key) keep every digit.
            if not item.is_finite() or len(str(item)) > MAX_VALUE_BYTES:
                raise WatermarkStateError('The watermark must be a valid JSON value')
        elif item is not None and type(item) not in (str, int, float, bool):
            raise WatermarkStateError('The watermark must be a valid JSON value')
    decimals = {}
    nonce = uuid.uuid4().hex
    try:
        chunks = []
        size = 0
        def decimal_token(item):
            if type(item) is Decimal:
                token = f'@@mina-watermark-decimal-{nonce}-{len(decimals)}@@'
                decimals[token] = str(item)
                return token
            raise TypeError(f'Object of type {type(item).__name__} is not JSON serializable')
        encoder = json.JSONEncoder(ensure_ascii=False, separators=(',', ':'), allow_nan=False, default=decimal_token)
        for chunk in map(json_surrogates, encoder.iterencode(value)):
            size += len(chunk.encode('utf-8'))
            if size > MAX_VALUE_BYTES + 80 * len(decimals):  # Tokens are rechecked after replacement.
                raise WatermarkStateError('Watermark values are limited to 16 KiB of JSON')
            chunks.append(chunk)
        content = ''.join(chunks)
        for token, text in decimals.items():
            content = content.replace(f'"{token}"', text, 1)
        if len(content.encode('utf-8')) > MAX_VALUE_BYTES:
            raise WatermarkStateError('Watermark values are limited to 16 KiB of JSON')
    except WatermarkStateError:
        raise
    except (ValueError, TypeError, RecursionError) as error:
        raise WatermarkStateError('The watermark must be a valid JSON value') from error
    return content


def _expected_version(value):
    if isinstance(value, str):
        text = value.strip()
        if len(text) > 16 or not text.isascii() or not text.isdecimal():
            raise WatermarkStateError('Expected version must be a nonnegative integer')
        value = int(text)
    if type(value) is not int or not 0 <= value < MAX_VERSION:
        raise WatermarkStateError('Expected version must be a nonnegative integer below the version limit')
    return value


def _read(connection, scope):
    row = connection.execute('SELECT version, value, updated_at FROM watermarks WHERE namespace=? AND name=?', scope).fetchone()
    if row is None:
        return {'found': False, 'version': 0, 'watermark': None, 'updatedAt': None}
    version, value, updated = row
    if type(version) is not int or not 1 <= version <= MAX_VERSION or not isinstance(value, str) or not isinstance(updated, str):
        raise ValueError('Invalid stored watermark metadata')
    watermark = json.loads(value, parse_constant=_invalid_number, parse_float=_finite_number, object_pairs_hook=_unique_object)
    if watermark is None:
        raise ValueError('Invalid stored watermark value')
    return {'found': True, 'version': version, 'watermark': watermark, 'updatedAt': updated}


def _invalid_number(_value):
    raise ValueError('Non-finite stored watermark number')


def _finite_number(raw):
    number = float(raw)
    return exact_float(raw, number) if math.isfinite(number) else _invalid_number(raw)


def _unique_object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError('Duplicate keys in the stored watermark')
    return value


def execute(operation, config):
    scope = (_name(config.get('watermarkNamespace'), 'Watermark namespace'), _name(config.get('watermarkKey'), 'Watermark key'))
    if operation == 'watermark_save':
        expected = _expected_version(config.get('expectedVersion'))
        value = _encode(config.get('watermark'))
    elif operation != 'watermark_read':
        raise WatermarkStateError('Unknown watermark operation')

    location = config.get('watermarkStore')
    if location in (None, ''):
        location = os.environ.get('MINA_WATERMARK_STATE_FILE') or None
    if location is not None and (not isinstance(location, (str, Path)) or str(location).strip() in ('', ':memory:')):
        raise WatermarkStateError('Use a persistent file path for the watermark store')
    try:
        if location is None:
            location = Path(os.environ.get('MINA_DATA_DIR') or Path.home() / '.mina') / 'watermarks.sqlite3'
        path = Path(location).expanduser().absolute()
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=10, isolation_level=None)) as connection:
            connection.execute(SCHEMA)
            if operation == 'watermark_read':
                return _read(connection, scope)
            connection.execute('BEGIN IMMEDIATE')
            with connection:
                updated = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
                if expected == 0:
                    change = connection.execute(
                        'INSERT INTO watermarks(namespace, name, version, value, updated_at) VALUES (?, ?, 1, ?, ?) '
                        'ON CONFLICT(namespace, name) DO NOTHING', (*scope, value, updated),
                    )
                else:
                    change = connection.execute(
                        'UPDATE watermarks SET value=?, updated_at=?, version=version+1 '
                        'WHERE namespace=? AND name=? AND version=?', (value, updated, *scope, expected),
                    )
                return {'saved': change.rowcount == 1, **_read(connection, scope)}
    except (sqlite3.Error, OSError, ValueError, RuntimeError) as error:
        raise WatermarkStateError('Watermark store is unavailable, corrupt, or busy') from error
