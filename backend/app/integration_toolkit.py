"""Integration toolkit activities.

* Verify Webhook Signature / Sign Webhook: Standard Webhooks, GitHub, Stripe,
  Slack, Shopify and generic HMAC conventions, with replay windows and secret
  rotation.
* Hash Payload: digests, checksums and idempotency keys with constant-time
  comparison.
* Check Schedule Window: business hours, maintenance windows and holidays in
  an IANA time zone.
* Render Template: a small, sandboxed Mustache-style text template language.
* JSON Patch: RFC 6902 apply, RFC 7386 merge patch and patch generation.
* Query Records: filter, sort, de-duplicate, page, project and group records.

Everything here is pure standard library code, so Run, Debug and the exported
Python engine produce identical results. Faults are ``MinaFault`` values whose
``fault_type`` is listed in the activity editor's error catalog. Secrets arrive
in resolved Configuration fields bound to protected properties; they never
appear in outputs, fault messages or details.
"""
from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import hmac
import json
import math
import re
import time
import urllib.parse
import uuid
import zlib
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, localcontext

from .faults import MinaFault
from .json_exact import canonical_json, decimal_text, dumps_exact, exact_float, jsonable, loads_exact, same_numbers, scalar_text

OPERATIONS = frozenset({'webhook_verify', 'webhook_sign', 'hash_payload', 'schedule_window', 'render_template',
                        'json_patch', 'query_records'})
SECRET_FIELDS = {'webhook_verify': ('signingSecret', 'previousSigningSecret'), 'webhook_sign': ('signingSecret',)}
MAX_BYTES = 64 * 1024 * 1024
MAX_WEBHOOK_BYTES = 16 * 1024 * 1024
MIN_SECRET_BYTES = 16
_MISSING = object()


def _fault(message, fault_type='VALIDATION', code='', **details):
    return MinaFault(message, fault_type=fault_type, code=code, details=details)


def _flag(value, default, label, fault_type):
    if value is None or value == '':
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ('true', '1', 'yes', 'on'):
        return True
    if text in ('false', '0', 'no', 'off'):
        return False
    raise _fault(f'{label} must be true or false', fault_type, 'INVALID_SETTING', field=label)


def _integer(value, default, minimum, maximum, label, fault_type):
    if value is None or value == '':
        return default
    try:
        if isinstance(value, bool):
            raise ValueError
        number = Decimal(str(value).strip())
        if not number.is_finite() or number != number.to_integral_value():
            raise ValueError
        number = int(number)
    except (ValueError, InvalidOperation):
        raise _fault(f'{label} must be a whole number from {minimum} to {maximum}', fault_type, 'INVALID_SETTING',
                     field=label) from None
    if not minimum <= number <= maximum:
        raise _fault(f'{label} must be a whole number from {minimum} to {maximum}', fault_type, 'INVALID_SETTING',
                     field=label)
    return number


def _choice(value, options, default, label, fault_type):
    text = str(value if value not in (None, '') else default).strip()
    for option in options:
        if text.lower() == option.lower():
            return option
    raise _fault(f'{label} must be one of {", ".join(options)}', fault_type, 'INVALID_SETTING', field=label)


def _json_value(value, label, fault_type='VALIDATION'):
    """Accept a JSON value or JSON text (exact decimals)."""
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode('utf-8', 'strict')
    if isinstance(value, str):
        text = value.strip().lstrip('\ufeff')
        if text[:1] in ('{', '['):
            try:
                return loads_exact(text)
            except ValueError as error:
                raise _fault(f'{label} is not valid JSON: {error}', fault_type, 'INVALID_JSON') from None
    return value


def _b64decode(text, label, fault_type='VALIDATION'):
    value = re.sub(r'\s+', '', str(text or ''))
    value = value.rstrip('=').replace('-', '+').replace('_', '/')
    try:
        return base64.b64decode(value + '=' * (-len(value) % 4), validate=True)
    except (binascii.Error, ValueError):
        raise _fault(f'{label} must be Base64 text', fault_type, 'INVALID_BASE64') from None


def canonical_bytes(payload, content_base64=None, limit=MAX_BYTES, mapped=False):
    """Bytes of the content and how they were produced: text, binary or canonical JSON."""
    if mapped and content_base64 == '':
        data, kind = b'', 'binary'  # an empty file, not a reason to take the payload
    elif content_base64 not in (None, ''):
        data, kind = _b64decode(content_base64, 'contentBase64'), 'binary'
    elif isinstance(payload, (bytes, bytearray, memoryview)):
        data, kind = bytes(payload), 'binary'
    elif isinstance(payload, str):
        data, kind = payload.encode('utf-8'), 'text'
    else:
        try:
            data = canonical_json(payload).encode('utf-8')
        except (TypeError, ValueError) as error:
            raise _fault(f'Payload cannot be serialized as canonical JSON: {error}', code='NOT_JSON') from None
        kind = 'json'
    if len(data) > limit:
        raise _fault(f'Content exceeds the {limit // (1024 * 1024)} MiB limit', code='TOO_LARGE', size=len(data))
    return data, kind


# --------------------------------------------------------------------- paths

_PATH = re.compile(r'[^.\[\]\s][^.\[\]]*(?:\.[^.\[\]]+|\[\d+\])*')
_PATH_PART = re.compile(r'\[(\d+)\]|([^.\[\]]+)')


def path_parts(path, label='path', fault_type='VALIDATION'):
    text = str(path or '').strip()
    if text.startswith('$.'):
        text = text[2:]
    elif text == '$':
        return []
    if not _PATH.fullmatch(text):
        raise _fault(f'{label} "{str(path)[:80]}" is not a dotted path such as order.lines[0].sku', fault_type,
                     'INVALID_PATH')
    return [int(index) if index else name.strip() for index, name in _PATH_PART.findall(text)]


def lookup(value, parts):
    for part in parts:
        if isinstance(part, int):
            if not isinstance(value, list) or part >= len(value):
                return _MISSING
            value = value[part]
        elif isinstance(value, dict) and part in value:
            value = value[part]
        else:
            return _MISSING
    return value


def _split_list(value):
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [item.strip() for item in re.split(r'[,\n]', str(value or '')) if item.strip()]


# ------------------------------------------------------------------ secrets

def check_secret_bindings(operation, raw_config, fault_type):
    """Secrets must be bound to properties, never inline or mapped (mapped inputs are recorded)."""
    raw_config = raw_config or {}
    mappings = raw_config.get('inputMappings') or {}
    for field in SECRET_FIELDS.get(operation, ()):
        if isinstance(mappings, dict) and field in mappings:
            raise _fault(f'{field} must be set in Configuration, not Input: mapped inputs are recorded with the activity',
                         fault_type, 'SECRET_MAPPED', field=field)
        value = raw_config.get(field)
        if value in (None, ''):
            continue
        if not isinstance(value, str) or '${' not in value:
            raise _fault(f'Bind {field} to a protected environment property such as ${{properties.name}}; '
                         'inline secrets are not accepted', fault_type, 'SECRET_INLINE', field=field)


# ------------------------------------------------------------------ webhooks

WEBHOOK_PROFILES = ('standard', 'github', 'stripe', 'slack', 'shopify', 'hmac')
WEBHOOK_CONFIGURATION = 'WEBHOOK_CONFIGURATION'
WEBHOOK_SIGNATURE = 'WEBHOOK_SIGNATURE_INVALID'
WEBHOOK_TIMESTAMP = 'WEBHOOK_TIMESTAMP_INVALID'
_HASHES = {'sha256': hashlib.sha256, 'sha512': hashlib.sha512, 'sha1': hashlib.sha1}


def _webhook_secret(config, field, profile, required=True):
    value = config.get(field)
    if value in (None, ''):
        if required:
            raise _fault(f'Bind {field} to a protected environment property', WEBHOOK_CONFIGURATION, 'SECRET_MISSING',
                         field=field)
        return None
    text = str(value)
    if profile == 'standard' and text.startswith('whsec_'):
        secret = _b64decode(text[6:], field, WEBHOOK_CONFIGURATION)
    else:
        secret = text.encode('utf-8')
    if len(secret) < MIN_SECRET_BYTES:
        raise _fault(f'{field} must be at least {MIN_SECRET_BYTES} bytes', WEBHOOK_CONFIGURATION, 'SECRET_TOO_SHORT',
                     field=field)
    return secret


def _header_map(value):
    """Case-insensitive header lookup from an object, JSON text or name/value pairs."""
    value = _json_value(value, 'headers', WEBHOOK_CONFIGURATION) if isinstance(value, str) else value
    if value in (None, ''):
        return {}
    pairs = []
    if isinstance(value, dict):
        pairs = list(value.items())
    elif isinstance(value, list):
        pairs = [(item.get('name'), item.get('value')) for item in value if isinstance(item, dict)]
    else:
        raise _fault('headers must be an object of header names and values', WEBHOOK_CONFIGURATION, 'INVALID_HEADERS')
    headers = {}
    for name, item in pairs:
        if name is None:
            continue
        values = item if isinstance(item, list) else [item]
        text = ', '.join(str(part) for part in values if part is not None)
        key = str(name).strip().lower()
        headers[key] = f'{headers[key]}, {text}' if key in headers else text
    return headers


def _webhook_body(config, request, payload):
    if config.get('bodyBase64') not in (None, ''):
        data = _b64decode(config['bodyBase64'], 'bodyBase64', WEBHOOK_CONFIGURATION)
    else:
        body = config.get('body', _MISSING)
        if body is _MISSING or body is None:
            if isinstance(request, dict):
                body = next((request[key] for key in ('rawBody', 'body') if isinstance(request.get(key), str)), _MISSING)
                if body is _MISSING and request.get('binaryContent'):
                    body = _b64decode(request['binaryContent'], 'request.binaryContent', WEBHOOK_CONFIGURATION)
            elif isinstance(payload, (str, bytes, bytearray)):
                body = payload
        if isinstance(body, (bytes, bytearray)):
            data = bytes(body)
        elif isinstance(body, str):
            data = body.encode('utf-8')
        else:
            raise _fault('Map the exact request text to body. A parsed JSON object cannot be verified because '
                         'whitespace and key order are part of the signature; enable Keep raw request text on the '
                         'HTTP Listener and map request (or its rawBody)', WEBHOOK_CONFIGURATION, 'RAW_BODY_REQUIRED')
    if len(data) > MAX_WEBHOOK_BYTES:
        raise _fault('Webhook body exceeds the 16 MiB limit', WEBHOOK_CONFIGURATION, 'TOO_LARGE', size=len(data))
    return data


def _epoch(value, label, fault_type):
    if value in (None, ''):
        return int(time.time())
    if isinstance(value, bool):
        raise _fault(f'{label} must be epoch seconds or an ISO 8601 time', fault_type, 'INVALID_TIME')
    if isinstance(value, (int, float, Decimal)):
        number = Decimal(str(value))
    else:
        text = str(value).strip()
        if re.fullmatch(r'-?\d+(?:\.\d+)?', text):
            number = Decimal(text)
        else:
            try:
                moment = datetime.fromisoformat(text.replace('Z', '+00:00').replace('z', '+00:00'))
            except ValueError:
                raise _fault(f'{label} must be epoch seconds or an ISO 8601 time', fault_type, 'INVALID_TIME') from None
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            return int(moment.timestamp())
    if not number.is_finite():
        raise _fault(f'{label} must be epoch seconds or an ISO 8601 time', fault_type, 'INVALID_TIME')
    return int(number)


def _profile_settings(config, profile):
    """Header names and signing rules for the selected convention."""
    if profile != 'hmac':
        return {'standard': ('webhook-signature', 'sha256', 'base64', '', 'webhook-timestamp', 'id.timestamp.body'),
                'github': ('x-hub-signature-256', 'sha256', 'hex', 'sha256=', '', 'body'),
                'stripe': ('stripe-signature', 'sha256', 'hex', '', '', 'timestamp.body'),
                'slack': ('x-slack-signature', 'sha256', 'hex', 'v0=', 'x-slack-request-timestamp', 'v0:timestamp:body'),
                'shopify': ('x-shopify-hmac-sha256', 'sha256', 'base64', '', '', 'body')}[profile]
    header = str(config.get('signatureHeader') or 'X-Signature').strip()
    timestamp_header = str(config.get('timestampHeader') or '').strip()
    for name in (header, timestamp_header):
        if name and not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name):
            raise _fault(f'Header name {name[:60]!r} is invalid', WEBHOOK_CONFIGURATION, 'INVALID_HEADER_NAME')
    algorithm = _choice(config.get('hashAlgorithm'), tuple(_HASHES), 'sha256', 'hashAlgorithm', WEBHOOK_CONFIGURATION)
    encoding = _choice(config.get('signatureEncoding'), ('hex', 'base64'), 'hex', 'signatureEncoding', WEBHOOK_CONFIGURATION)
    signed = _choice(config.get('signedContent'), ('body', 'timestamp.body'), 'body', 'signedContent', WEBHOOK_CONFIGURATION)
    if signed == 'timestamp.body' and not timestamp_header:
        raise _fault('Signed content timestamp.body needs a Timestamp header', WEBHOOK_CONFIGURATION, 'TIMESTAMP_HEADER')
    prefix = str(config.get('signaturePrefix') or '')
    if any(character in prefix for character in '\r\n'):
        raise _fault('Signature prefix cannot contain line breaks', WEBHOOK_CONFIGURATION, 'INVALID_PREFIX')
    return header.lower(), algorithm, encoding, prefix, timestamp_header.lower(), signed


def _signed_content(rule, webhook_id, timestamp, body):
    if rule == 'body':
        return body
    if rule == 'timestamp.body':
        return f'{timestamp}.'.encode() + body
    if rule == 'v0:timestamp:body':
        return f'v0:{timestamp}:'.encode() + body
    return f'{webhook_id}.{timestamp}.'.encode() + body


def _encode_signature(digest, encoding):
    return digest.hex() if encoding == 'hex' else base64.b64encode(digest).decode('ascii')


def _decode_signature(text, encoding):
    text = text.strip()
    try:
        if encoding == 'hex':
            return bytes.fromhex(text)
        return base64.b64decode(text + '=' * (-len(text) % 4), validate=True)
    except (ValueError, binascii.Error):
        return None


def _payload_from_body(body):
    try:
        text = body.decode('utf-8')
    except UnicodeDecodeError:
        return None, base64.b64encode(body).decode('ascii')
    stripped = text.lstrip('\ufeff \t\r\n')
    if stripped[:1] in ('{', '['):
        try:
            return text, loads_exact(stripped)
        except ValueError:
            pass
    return text, text


def webhook_verify(config, payload, raw_config=None):
    if raw_config is not None:
        check_secret_bindings('webhook_verify', raw_config, WEBHOOK_CONFIGURATION)
    profile = _choice(config.get('webhookProfile'), WEBHOOK_PROFILES, 'standard', 'webhookProfile', WEBHOOK_CONFIGURATION)
    secrets = [('current', _webhook_secret(config, 'signingSecret', profile))]
    previous = _webhook_secret(config, 'previousSigningSecret', profile, required=False)
    if previous is not None:
        secrets.append(('previous', previous))
    header, algorithm, encoding, prefix, timestamp_header, rule = _profile_settings(config, profile)
    tolerance = _integer(config.get('toleranceSeconds'), 300, 0, 86400, 'toleranceSeconds', WEBHOOK_CONFIGURATION)
    fail = _flag(config.get('failOnInvalid'), True, 'failOnInvalid', WEBHOOK_CONFIGURATION)
    request = config.get('request')
    if request in (None, '') and isinstance(payload, dict) and 'headers' in payload:
        request = payload
    if request not in (None, '') and not isinstance(request, dict):
        raise _fault('request must be the HTTP Listener output object', WEBHOOK_CONFIGURATION, 'INVALID_REQUEST')
    headers = _header_map(config['headers'] if config.get('headers') not in (None, '') else (request or {}).get('headers'))
    body = _webhook_body(config, request, payload)
    now = _epoch(config.get('verificationTime'), 'verificationTime', WEBHOOK_CONFIGURATION)
    text, parsed = _payload_from_body(body)
    webhook_id = None
    if profile == 'standard':
        webhook_id = headers.get('webhook-id') or headers.get('svix-id')
    elif profile in ('github', 'shopify'):
        webhook_id = headers.get('x-github-delivery' if profile == 'github' else 'x-shopify-webhook-id')
    result = {'valid': False, 'profile': profile, 'webhookId': webhook_id, 'timestamp': None, 'ageSeconds': None,
              'matchedSecret': None, 'reason': '', 'body': text, 'payload': parsed}

    def reject(message, fault_type, code):
        if fail:
            raise _fault(message, fault_type, code, profile=profile, webhookId=webhook_id)
        result['reason'] = code
        return result

    # Collect the presented signatures and the signed timestamp for the profile.
    timestamp_text = None
    candidates = []
    if profile == 'stripe':
        presented = headers.get('stripe-signature')
        if not presented:
            return reject('The Stripe-Signature header is missing', WEBHOOK_SIGNATURE, 'MISSING_SIGNATURE')
        for item in presented.split(','):
            key, _, value = item.strip().partition('=')
            if key == 't':
                timestamp_text = value
            elif key == 'v1':
                candidates.append(value)
    elif profile == 'standard':
        presented = headers.get('webhook-signature') or headers.get('svix-signature')
        timestamp_text = headers.get('webhook-timestamp') or headers.get('svix-timestamp')
        if not presented:
            return reject('The webhook-signature header is missing', WEBHOOK_SIGNATURE, 'MISSING_SIGNATURE')
        if not webhook_id:
            return reject('The webhook-id header is missing', WEBHOOK_SIGNATURE, 'MISSING_ID')
        for item in presented.split():
            version, _, value = item.partition(',')
            if version == 'v1':
                candidates.append(value)
    else:
        presented = headers.get(header)
        if not presented:
            return reject(f'The {header} header is missing', WEBHOOK_SIGNATURE, 'MISSING_SIGNATURE')
        for item in presented.split(',') if profile == 'hmac' else [presented]:
            item = item.strip()
            if prefix and item[:len(prefix)].lower() != prefix.lower():
                continue
            candidates.append(item[len(prefix):])
        if timestamp_header:
            timestamp_text = headers.get(timestamp_header)
    needs_timestamp = profile in ('standard', 'stripe', 'slack') or bool(timestamp_header)
    if needs_timestamp:
        if not timestamp_text or not re.fullmatch(r'\d{1,12}', timestamp_text.strip()):
            return reject('The signed webhook timestamp is missing or not epoch seconds', WEBHOOK_TIMESTAMP,
                          'MISSING_TIMESTAMP')
        timestamp = int(timestamp_text.strip())
        result['timestamp'] = timestamp
        result['ageSeconds'] = now - timestamp
        if tolerance and now - timestamp > tolerance:
            return reject(f'The webhook timestamp is {now - timestamp} seconds old; the tolerance is {tolerance}',
                          WEBHOOK_TIMESTAMP, 'EXPIRED')
        if tolerance and timestamp - now > tolerance:
            return reject('The webhook timestamp is in the future beyond the tolerance', WEBHOOK_TIMESTAMP, 'FUTURE')
    decoded = [digest for digest in (_decode_signature(item, encoding) for item in candidates) if digest]
    if not decoded:
        return reject('The webhook signature header has no signature in the expected format', WEBHOOK_SIGNATURE,
                      'MALFORMED_SIGNATURE')
    content = _signed_content(rule, webhook_id, timestamp_text.strip() if timestamp_text else '', body)
    for name, secret in secrets:
        expected = hmac.new(secret, content, _HASHES[algorithm]).digest()
        # Compare every candidate so timing does not reveal which one matched.
        if any([hmac.compare_digest(expected, digest) for digest in decoded]):
            result.update(valid=True, matchedSecret=name)
            return result
    return reject('The webhook signature does not match the body and secret', WEBHOOK_SIGNATURE, 'MISMATCH')


def webhook_sign(config, payload, raw_config=None):
    if raw_config is not None:
        check_secret_bindings('webhook_sign', raw_config, WEBHOOK_CONFIGURATION)
    profile = _choice(config.get('webhookProfile'), WEBHOOK_PROFILES, 'standard', 'webhookProfile', WEBHOOK_CONFIGURATION)
    secret = _webhook_secret(config, 'signingSecret', profile)
    header, algorithm, encoding, prefix, timestamp_header, rule = _profile_settings(config, profile)
    body = config.get('body', payload)
    if isinstance(body, (bytes, bytearray)):
        data = bytes(body)
    elif isinstance(body, str):
        data = body.encode('utf-8')
    elif body is None:
        data = b''
    else:
        try:
            data = dumps_exact(body, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')
        except (TypeError, ValueError) as error:
            raise _fault(f'body cannot be serialized as JSON: {error}', WEBHOOK_CONFIGURATION, 'NOT_JSON') from None
    if len(data) > MAX_WEBHOOK_BYTES:
        raise _fault('Webhook body exceeds the 16 MiB limit', WEBHOOK_CONFIGURATION, 'TOO_LARGE', size=len(data))
    timestamp = _epoch(config.get('timestamp'), 'timestamp', WEBHOOK_CONFIGURATION)
    if timestamp < 0:
        raise _fault('timestamp must not be negative', WEBHOOK_CONFIGURATION, 'INVALID_TIME')
    webhook_id = config.get('webhookId')
    if profile == 'standard' and webhook_id in (None, ''):
        webhook_id = 'msg_' + uuid.uuid4().hex
    webhook_id = None if webhook_id in (None, '') else str(webhook_id)
    if webhook_id is not None and (any(character in webhook_id for character in '\r\n.') or len(webhook_id) > 256):
        raise _fault('webhookId cannot contain dots or line breaks and is limited to 256 characters',
                     WEBHOOK_CONFIGURATION, 'INVALID_ID')
    digest = hmac.new(secret, _signed_content(rule, webhook_id, str(timestamp), data), _HASHES[algorithm]).digest()
    signature = _encode_signature(digest, encoding)
    headers = {
        'standard': lambda: {'webhook-id': webhook_id, 'webhook-timestamp': str(timestamp), 'webhook-signature': f'v1,{signature}'},
        'github': lambda: {'X-Hub-Signature-256': f'sha256={signature}'},
        'stripe': lambda: {'Stripe-Signature': f't={timestamp},v1={signature}'},
        'slack': lambda: {'X-Slack-Request-Timestamp': str(timestamp), 'X-Slack-Signature': f'v0={signature}'},
        'shopify': lambda: {'X-Shopify-Hmac-Sha256': signature},
        'hmac': lambda: {str(config.get('signatureHeader') or 'X-Signature').strip(): prefix + signature,
                         **({str(config.get('timestampHeader')).strip(): str(timestamp)} if timestamp_header else {})},
    }[profile]()
    if profile == 'github' and webhook_id:
        headers['X-GitHub-Delivery'] = webhook_id
    if profile == 'shopify' and webhook_id:
        headers['X-Shopify-Webhook-Id'] = webhook_id
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        text = None
    return {'headers': headers, 'signature': signature, 'body': text, 'bodyBase64': None if text is not None
            else base64.b64encode(data).decode('ascii'), 'timestamp': timestamp, 'webhookId': webhook_id, 'profile': profile}


# ------------------------------------------------------------------- hashing

HASH_CONFIGURATION = 'HASH_CONFIGURATION'
HASH_ALGORITHMS = ('SHA-256', 'SHA-384', 'SHA-512', 'SHA3-256', 'BLAKE2b-256', 'SHA-1', 'MD5', 'CRC32')


def _digest(algorithm, data):
    if algorithm == 'CRC32':
        return (zlib.crc32(data) & 0xFFFFFFFF).to_bytes(4, 'big')
    if algorithm == 'BLAKE2b-256':
        return hashlib.blake2b(data, digest_size=32).digest()
    name = {'SHA-256': 'sha256', 'SHA-384': 'sha384', 'SHA-512': 'sha512', 'SHA3-256': 'sha3_256',
            'SHA-1': 'sha1', 'MD5': 'md5'}[algorithm]
    if name == 'md5':
        try:
            return hashlib.md5(data, usedforsecurity=False).digest()
        except TypeError:  # pragma: no cover - builds without the keyword
            return hashlib.md5(data).digest()  # noqa: S324 - checksum compatibility only
    return hashlib.new(name, data).digest()


def hash_payload(config, payload):
    algorithm = _choice(config.get('hashAlgorithm'), HASH_ALGORITHMS, 'SHA-256', 'hashAlgorithm', HASH_CONFIGURATION)
    encoding = _choice(config.get('digestEncoding'), ('hex', 'base64', 'base64url'), 'hex', 'digestEncoding',
                       HASH_CONFIGURATION)
    fail = _flag(config.get('failOnMismatch'), True, 'failOnMismatch', HASH_CONFIGURATION)
    fields = _split_list(config.get('keyFields'))
    value = config.get('payload', payload)
    if fields:
        document = _json_value(value, 'payload')
        if not isinstance(document, dict):
            raise _fault('Key fields need an object payload', code='NOT_OBJECT')
        selected = []
        for field in fields:
            found = lookup(document, path_parts(field, 'Key field', HASH_CONFIGURATION))
            if found is _MISSING:
                raise _fault(f'Key field {field} is missing from the payload', code='MISSING_FIELD', field=field)
            selected.append(found)
        data, kind = canonical_bytes(selected)
        kind = 'key'
    else:
        data, kind = canonical_bytes(value, config.get('contentBase64'), mapped='contentBase64' in (config.get('inputMappings') or {}))
    raw = _digest(algorithm, data)
    digest = raw.hex() if encoding == 'hex' else base64.b64encode(raw).decode('ascii')
    if encoding == 'base64url':
        digest = digest.replace('+', '-').replace('/', '_').rstrip('=')
    result = {'digest': digest, 'algorithm': algorithm, 'encoding': encoding, 'contentType': kind,
              'byteCount': len(data), 'matches': None}
    expected = config.get('expectedDigest')
    if expected not in (None, ''):
        presented = re.sub(r'\s+', '', str(expected))
        if encoding == 'hex':
            presented = presented.lower()
        elif encoding == 'base64url':
            presented = presented.rstrip('=')
        matches = hmac.compare_digest(presented.encode('utf-8', 'replace'), digest.encode('ascii'))
        result['matches'] = matches
        if not matches and fail:
            raise _fault(f'{algorithm} digest does not match the expected value', 'CHECKSUM_MISMATCH', 'MISMATCH',
                         algorithm=algorithm, actual=digest)
    return result


# ---------------------------------------------------------- schedule windows

SCHEDULE_CONFIGURATION = 'SCHEDULE_CONFIGURATION'
_FULL_DAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')
_WINDOW = re.compile(r'(?P<days>[A-Za-z*][A-Za-z,\- *]*?)\s+(?P<start>\d{1,2}:\d{2})\s*-\s*(?P<end>\d{1,2}:\d{2})')


def _zone(name):
    text = str(name or 'UTC').strip() or 'UTC'
    if text.upper() == 'UTC':
        return timezone.utc, 'UTC'
    try:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    except ImportError:  # pragma: no cover
        raise _fault('Time zones need the zoneinfo module', SCHEDULE_CONFIGURATION, 'TIMEZONE') from None
    if not re.fullmatch(r'[A-Za-z0-9_+\-]+(?:/[A-Za-z0-9_+\-]+){0,2}', text):
        raise _fault(f'Unknown time zone {text[:60]}', SCHEDULE_CONFIGURATION, 'TIMEZONE')
    try:
        return ZoneInfo(text), text
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise _fault(f'Unknown time zone {text[:60]}. Use an IANA name such as Europe/London; on Windows the '
                     'tzdata package supplies the zone database', SCHEDULE_CONFIGURATION, 'TIMEZONE') from None


def _minutes(text, label, allow_24=False):
    hours, minutes = (int(part) for part in text.split(':'))
    if minutes > 59 or hours > 24 or hours == 24 and (minutes or not allow_24):
        raise _fault(f'{label} {text} is not a valid time', SCHEDULE_CONFIGURATION, 'INVALID_WINDOW')
    return hours * 60 + minutes


def _weekday(name, part):
    """Mon, Monday or an unambiguous prefix such as Tues; anything else is a configuration fault."""
    name = name.strip().lower()
    for index, full in enumerate(_FULL_DAYS):
        if len(name) >= 3 and full.startswith(name):
            return index
    raise _fault(f'Unknown day {part!r}; use Mon..Sun, Weekdays, Weekends or Daily', SCHEDULE_CONFIGURATION,
                 'INVALID_WINDOW')


def _day_set(text):
    text = text.strip().lower()
    if text in ('*', 'daily', 'every day', 'everyday', 'all'):
        return set(range(7)), 'Daily'
    if text in ('weekdays', 'weekday'):
        return set(range(5)), 'Weekdays'
    if text in ('weekends', 'weekend'):
        return {5, 6}, 'Weekends'
    days = set()
    for part in text.replace(' ', '').split(','):
        first, _, last = part.partition('-')
        start, end = _weekday(first, part), _weekday(last, part) if last else None
        end = start if end is None else end
        day = start
        while True:
            days.add(day)
            if day == end:
                break
            day = (day + 1) % 7
    return days, text


def parse_windows(text):
    windows = []
    # A comment runs to the end of its line, whatever it contains.
    lines = [(number, part) for number, line in enumerate(str(text or '').splitlines(), 1)
             for part in line.split('#', 1)[0].split(';')]
    for number, line in lines:
        line = line.strip()
        if not line:
            continue
        match = _WINDOW.fullmatch(line)
        if not match:
            raise _fault(f'Window line {number} "{line[:80]}" must look like Mon-Fri 08:00-18:00',
                         SCHEDULE_CONFIGURATION, 'INVALID_WINDOW', line=number)
        days, _ = _day_set(match['days'])
        start = _minutes(match['start'], 'Start')
        end = _minutes(match['end'], 'End', allow_24=True)
        if end == start:
            raise _fault(f'Window line {number} has the same start and end', SCHEDULE_CONFIGURATION, 'INVALID_WINDOW',
                         line=number)
        windows.append((days, start, end, line))
    if not windows:
        raise _fault('Enter at least one window, for example Mon-Fri 08:00-18:00', SCHEDULE_CONFIGURATION,
                     'NO_WINDOWS')
    if len(windows) > 200:
        raise _fault('At most 200 windows are supported', SCHEDULE_CONFIGURATION, 'TOO_MANY_WINDOWS')
    return windows


def parse_holidays(text):
    holidays = {}
    for item in (part for line in str(text or '').splitlines() for part in re.split('[,;]', line.split('#', 1)[0])):
        item = item.strip()
        if not item:
            continue
        day, _, name = item.partition(' ')
        try:
            holidays[date.fromisoformat(day)] = name.strip() or 'Holiday'
        except ValueError:
            raise _fault(f'Holiday {item[:40]!r} must start with a YYYY-MM-DD date', SCHEDULE_CONFIGURATION,
                         'INVALID_HOLIDAY') from None
    if len(holidays) > 5000:
        raise _fault('At most 5000 holidays are supported', SCHEDULE_CONFIGURATION, 'TOO_MANY_HOLIDAYS')
    return holidays


def _local(day, minutes, zone):
    # Wall-clock arithmetic on the naive local value; the zone resolves DST (fold=0 in repeated hours).
    return (datetime(day.year, day.month, day.day) + timedelta(minutes=minutes)).replace(tzinfo=zone)


def schedule_window(config, payload=None):
    zone, zone_name = _zone(config.get('timezone'))
    windows = parse_windows(config.get('windows'))
    holidays = parse_holidays(config.get('holidays'))
    action = _choice(config.get('outsideAction'), ('route', 'fault'), 'route', 'outsideAction', SCHEDULE_CONFIGURATION)
    at = config.get('at')
    if at in (None, ''):
        moment = datetime.now(timezone.utc)
    elif isinstance(at, datetime):
        moment = at if at.tzinfo else at.replace(tzinfo=zone)
    else:
        text = str(at).strip()
        if re.fullmatch(r'-?\d+(?:\.\d+)?', text):
            try:
                moment = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=float(text))
            except OverflowError:
                raise _fault('at is outside the supported dates; epoch time is in seconds, not milliseconds',
                             code='INVALID_TIME') from None
        else:
            try:
                moment = datetime.fromisoformat(text.replace('Z', '+00:00').replace('z', '+00:00'))
            except ValueError:
                raise _fault('at must be an ISO 8601 date-time or epoch seconds', code='INVALID_TIME') from None
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=zone)
    try:
        local = moment.astimezone(zone)
        local.date() - timedelta(days=2), local.date() + timedelta(days=402)
    except OverflowError:
        raise _fault('at is outside the supported dates', code='INVALID_TIME') from None
    # Open intervals from the day before (overnight windows) up to 400 days ahead.
    intervals = []
    for offset in range(-1, 401):
        day = local.date() + timedelta(days=offset)
        if day in holidays:
            continue
        for days, start, end, line in windows:
            if day.weekday() not in days:
                continue
            finish_day = day + timedelta(days=1) if end <= start else day
            intervals.append((_local(day, start, zone).astimezone(timezone.utc),
                              _local(finish_day, end, zone).astimezone(timezone.utc), line))
    intervals.sort(key=lambda item: item[0])
    merged = []
    for start, end, line in intervals:
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1][1] = end
            continue
        merged.append([start, end, line])
    instant = moment.astimezone(timezone.utc)
    current = next((item for item in merged if item[0] <= instant < item[1]), None)
    upcoming = next((item for item in merged if item[0] > instant), None)
    matched = next((line for start, end, line in intervals if start <= instant < end), None)
    holiday = holidays.get(local.date())
    # Open for the whole search: there is no closing time to report.
    endless = current is not None and current[1] > _local(local.date() + timedelta(days=400), 0, zone).astimezone(timezone.utc)

    def iso(value):
        return value.astimezone(zone).isoformat() if value else None

    result = {'open': current is not None, 'at': local.isoformat(), 'timezone': zone_name,
              'dayOfWeek': local.strftime('%A'), 'matchedWindow': matched, 'holiday': holiday,
              'nextOpen': None if current else iso(upcoming[0] if upcoming else None),
              'nextClose': iso(current[1]) if current and not endless else None,
              'secondsUntilOpen': 0 if current else (int((upcoming[0] - instant).total_seconds()) if upcoming else None),
              'secondsUntilClose': None if endless else int((current[1] - instant).total_seconds()) if current else 0,
              'payload': payload}
    if not current and action == 'fault':
        raise _fault(f'{local.isoformat()} is outside the schedule window' +
                     (f'; next opening {result["nextOpen"]}' if result['nextOpen'] else ''),
                     'OUTSIDE_SCHEDULE_WINDOW', 'CLOSED', nextOpen=result['nextOpen'], holiday=holiday)
    return result


# ------------------------------------------------------------------ templates

TEMPLATE_SYNTAX = 'TEMPLATE_SYNTAX'
TEMPLATE_RENDER = 'TEMPLATE_RENDER'
MAX_TEMPLATE_CHARS = 512 * 1024
MAX_OUTPUT_CHARS = 16 * 1024 * 1024
MAX_NESTING = 32
MAX_ITERATIONS = 1_000_000
_TAG = re.compile(r'\{\{\{\s*(.*?)\s*\}\}\}|\{\{(.*?)\}\}', re.S)
_FILTERS = ('upper', 'lower', 'trim', 'json', 'xml', 'html', 'url', 'base64', 'default', 'truncate', 'number')


def _template_value_text(value):
    if value is None or value is _MISSING:
        return ''
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, Decimal):
        return format(value, 'f') if value.is_finite() else decimal_text(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise _fault('Templates cannot render NaN or infinite numbers', TEMPLATE_RENDER, 'NOT_FINITE')
        return repr(value) if not value.is_integer() else str(int(value)) if abs(value) < 1e16 else repr(value)
    if isinstance(value, (dict, list)):
        return dumps_exact(value, separators=(',', ':'), ensure_ascii=False)
    text = scalar_text(value)  # dates and binary values of a database row
    return str(value) if text is None else text


def _escape(text, mode):
    if mode == 'html':
        return (text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
                .replace('"', '&quot;').replace("'", '&#x27;'))
    if mode == 'xml':
        return (text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
                .replace('"', '&quot;').replace("'", '&apos;'))
    if mode == 'json':
        return json.dumps(text, ensure_ascii=False)[1:-1]
    return text


def _parse_filter(text, line):
    name, _, argument = text.strip().partition(':')
    name = name.strip()
    if name not in _FILTERS:
        raise _fault(f'Line {line}: unknown filter {name!r}; use {", ".join(_FILTERS)}', TEMPLATE_SYNTAX,
                     'UNKNOWN_FILTER', line=line)
    argument = argument.strip()
    if len(argument) >= 2 and argument[0] == argument[-1] and argument[0] in '"\'':
        argument = argument[1:-1]
    if name in ('truncate', 'number'):
        if not re.fullmatch(r'\d{1,6}', argument or ''):
            raise _fault(f'Line {line}: {name} needs a whole number argument, for example {name}:2', TEMPLATE_SYNTAX,
                         'FILTER_ARGUMENT', line=line)
        argument = int(argument)
    elif name != 'default' and argument:
        raise _fault(f'Line {line}: filter {name} takes no argument', TEMPLATE_SYNTAX, 'FILTER_ARGUMENT', line=line)
    return name, argument


def _split_pipes(text):
    """Split on | outside quoted filter arguments."""
    parts, current, quote = [], [], ''
    for character in text:
        if quote:
            quote = '' if character == quote else quote
        elif character in '"\'':
            quote = character
        elif character == '|':
            parts.append(''.join(current))
            current = []
            continue
        current.append(character)
    parts.append(''.join(current))
    return parts


def _expression(text, line):
    parts = _split_pipes(text)
    reference = parts[0].strip()
    if not reference:
        raise _fault(f'Line {line}: empty tag', TEMPLATE_SYNTAX, 'EMPTY_TAG', line=line)
    if reference not in ('this', '.', '@index', '@number', '@first', '@last', '@key') and not reference.startswith('$root'):
        path_parts(reference, 'Template path', TEMPLATE_SYNTAX)
    elif reference.startswith('$root') and reference not in ('$root',):
        path_parts(reference[6:], 'Template path', TEMPLATE_SYNTAX)
    return reference, [_parse_filter(item, line) for item in parts[1:]]


def compile_template(source):
    if not isinstance(source, str) or not source:
        raise _fault('Enter a template', TEMPLATE_SYNTAX, 'EMPTY_TEMPLATE')
    if len(source) > MAX_TEMPLATE_CHARS:
        raise _fault('Templates are limited to 512 KiB', TEMPLATE_SYNTAX, 'TOO_LARGE')
    root = []
    stack = [('root', None, root, None, 1)]
    position = 0
    for match in _TAG.finditer(source):
        line = source.count('\n', 0, match.start()) + 1
        if match.start() > position:
            stack[-1][2].append(('text', source[position:match.start()]))
        position = match.end()
        if match.group(1) is not None:
            stack[-1][2].append(('var', *_expression(match.group(1), line), True, line))
            continue
        tag = match.group(2).strip()
        if tag.startswith('!'):
            continue
        if tag[:1] == '#':
            kind, _, argument = tag[1:].partition(' ')
            if kind not in ('each', 'if', 'unless', 'with'):
                raise _fault(f'Line {line}: unknown block #{kind}; use #each, #if, #unless or #with', TEMPLATE_SYNTAX,
                             'UNKNOWN_BLOCK', line=line)
            reference, filters = _expression(argument, line)
            if filters:
                raise _fault(f'Line {line}: block tags take a path without filters', TEMPLATE_SYNTAX, 'BLOCK_FILTER',
                             line=line)
            if len(stack) > MAX_NESTING:
                raise _fault(f'Line {line}: blocks are nested more than {MAX_NESTING} levels', TEMPLATE_SYNTAX,
                             'TOO_DEEP', line=line)
            node = ['block', kind, reference, [], None, line]
            stack[-1][2].append(node)
            stack.append((kind, node, node[3], reference, line))
            continue
        if tag == 'else':
            if stack[-1][0] not in ('if', 'unless', 'each') or stack[-1][1][4] is not None:
                raise _fault(f'Line {line}: else must be inside #if, #unless or #each', TEMPLATE_SYNTAX,
                             'UNEXPECTED_ELSE', line=line)
            node = stack[-1][1]
            node[4] = []
            stack[-1] = (stack[-1][0], node, node[4], stack[-1][3], stack[-1][4])
            continue
        if tag[:1] == '/':
            kind = tag[1:].strip()
            if stack[-1][0] != kind:
                expected = f'/{stack[-1][0]}' if stack[-1][0] != 'root' else 'no closing tag'
                raise _fault(f'Line {line}: {{{{/{kind}}}}} does not close the open block (expected {expected})',
                             TEMPLATE_SYNTAX, 'UNBALANCED_BLOCK', line=line)
            stack.pop()
            continue
        stack[-1][2].append(('var', *_expression(tag, line), False, line))
    if len(stack) > 1:
        raise _fault(f'Line {stack[-1][4]}: #{stack[-1][0]} is never closed', TEMPLATE_SYNTAX, 'UNCLOSED_BLOCK',
                     line=stack[-1][4])
    if position < len(source):
        root.append(('text', source[position:]))
    return root


class _Renderer:
    def __init__(self, data, escape, strict):
        self.root, self.escape, self.strict = data, escape, strict
        self.size = 0
        self.iterations = 0
        self.out = []

    def resolve(self, reference, scopes, line):
        if reference in ('this', '.'):
            return scopes[-1][0]
        if reference.startswith('@'):
            meta = scopes[-1][1]
            if reference[1:] not in meta:
                raise _fault(f'Line {line}: {reference} is only available inside #each', TEMPLATE_RENDER,
                             'NOT_IN_LOOP', line=line)
            return meta[reference[1:]]
        if reference == '$root':
            return self.root
        if reference.startswith('$root.'):
            return lookup(self.root, path_parts(reference[6:]))
        parts = path_parts(reference)
        for value, _ in reversed(scopes):
            found = lookup(value, parts)
            if found is not _MISSING:
                return found
        return _MISSING

    def write(self, text):
        self.size += len(text)
        if self.size > MAX_OUTPUT_CHARS:
            raise _fault('Rendered output exceeds 16 MiB', TEMPLATE_RENDER, 'TOO_LARGE')
        self.out.append(text)

    def apply(self, value, filters, line):
        text = None
        for name, argument in filters:
            if name == 'default':
                if value is _MISSING or value is None or value == '' or text == '':
                    value, text = argument, None
                continue
            if value is _MISSING:
                continue  # A later default can still supply the value.
            current = text if text is not None else _template_value_text(value)
            if name == 'json':
                current = dumps_exact(value if text is None else text, separators=(',', ':'), ensure_ascii=False)
            elif name == 'upper':
                current = current.upper()
            elif name == 'lower':
                current = current.lower()
            elif name == 'trim':
                current = current.strip()
            elif name in ('xml', 'html'):
                current = _escape(current, name)
            elif name == 'url':
                current = urllib.parse.quote(current, safe='')
            elif name == 'base64':
                current = base64.b64encode(current.encode('utf-8')).decode('ascii')
            elif name == 'truncate':
                current = current[:argument]
            elif name == 'number':
                try:
                    number = Decimal(current if text is not None or not isinstance(value, (int, float, Decimal))
                                     else str(value))
                    if not number.is_finite() or number.adjusted() + argument > 1000:
                        raise InvalidOperation
                    with localcontext() as context:
                        context.prec = max(28, number.adjusted() + argument + 2)
                        current = format(number.quantize(Decimal(1).scaleb(-argument)), 'f')
                except (InvalidOperation, ValueError):
                    raise _fault(f'Line {line}: number filter needs a numeric value', TEMPLATE_RENDER, 'NOT_NUMBER',
                                 line=line) from None
            text = current
        return value, text

    def render(self, nodes, scopes):
        for node in nodes:
            if node[0] == 'text':
                self.write(node[1])
                continue
            if node[0] == 'var':
                _, reference, filters, raw, line = node
                value = self.resolve(reference, scopes, line)
                value, text = self.apply(value, filters, line)
                if value is _MISSING:
                    if self.strict:
                        raise _fault(f'Line {line}: template value {reference} is missing from the data',
                                     TEMPLATE_RENDER, 'MISSING_VALUE', path=reference, line=line)
                    continue
                if text is None:
                    text = _template_value_text(value)
                if not raw and not any(name in ('json', 'xml', 'html') for name, _ in filters):
                    text = _escape(text, self.escape)
                self.write(text)
                continue
            _, kind, reference, body, otherwise, line = node
            value = self.resolve(reference, scopes, line)
            if value is _MISSING and self.strict and kind in ('each', 'with'):
                raise _fault(f'Line {line}: {reference} is missing from the data', TEMPLATE_RENDER, 'MISSING_VALUE',
                             path=reference, line=line)
            truthy = value not in (_MISSING, None, False, '', 0) and not (isinstance(value, (list, dict)) and not value)
            if kind == 'if' or kind == 'unless':
                chosen = body if truthy == (kind == 'if') else otherwise or []
                self.render(chosen, scopes)
            elif kind == 'with':
                if truthy:
                    # @index, @first and @last still mean the #each around this block.
                    self.render(body, scopes + [(value, scopes[-1][1])])
            else:
                if value in (_MISSING, None):
                    items = []
                elif isinstance(value, list):
                    items = [(index, item, None) for index, item in enumerate(value)]
                elif isinstance(value, dict):
                    items = [(index, item, key) for index, (key, item) in enumerate(value.items())]
                else:
                    raise _fault(f'Line {line}: #each needs a list or object at {reference}', TEMPLATE_RENDER,
                                 'NOT_ITERABLE', path=reference, line=line)
                if not items:
                    self.render(otherwise or [], scopes)
                for index, item, key in items:
                    self.iterations += 1
                    if self.iterations > MAX_ITERATIONS:
                        raise _fault('Template loops exceed one million iterations', TEMPLATE_RENDER, 'TOO_MANY_ITERATIONS')
                    meta = {'index': index, 'number': index + 1, 'first': index == 0, 'last': index == len(items) - 1}
                    if key is not None:
                        meta['key'] = key
                    self.render(body, scopes + [(item, meta)])


def render_template(config, payload):
    escape = _choice(config.get('escapeMode'), ('none', 'html', 'xml', 'json'), 'none', 'escapeMode', TEMPLATE_SYNTAX)
    output = _choice(config.get('outputFormat'), ('text', 'json'), 'text', 'outputFormat', TEMPLATE_SYNTAX)
    strict = _choice(config.get('missingValues'), ('fail', 'empty'), 'fail', 'missingValues', TEMPLATE_SYNTAX) == 'fail'
    nodes = compile_template(config.get('template'))
    data = _json_value(config.get('data', payload), 'data')
    renderer = _Renderer(data, 'json' if output == 'json' and escape == 'none' else escape, strict)
    renderer.render(nodes, [(data, {})])
    text = ''.join(renderer.out)
    value = text
    if output == 'json':
        try:
            value = loads_exact(text)
        except ValueError as error:
            raise _fault(f'The rendered text is not valid JSON: {error}', TEMPLATE_RENDER, 'INVALID_JSON_OUTPUT') from None
    return {'text': text, 'value': value, 'length': len(text), 'outputFormat': output}


# ------------------------------------------------------------------ JSON Patch

PATCH_INVALID = 'JSON_PATCH_INVALID'
PATCH_TEST = 'JSON_PATCH_TEST_FAILED'
MAX_DEPTH = 200


def _pointer(path, index):
    if not isinstance(path, str) or (path and not path.startswith('/')):
        raise _fault(f'Operation {index}: path must be a JSON Pointer such as /items/0', PATCH_INVALID, 'INVALID_POINTER',
                     index=index)
    if not path:
        return []
    tokens = path[1:].split('/')
    for token in tokens:
        if re.search(r'~(?![01])', token):
            raise _fault(f'Operation {index}: invalid ~ escape in {path}', PATCH_INVALID, 'INVALID_POINTER', index=index)
    return [token.replace('~1', '/').replace('~0', '~') for token in tokens]


def _escape_token(token):
    return str(token).replace('~', '~0').replace('/', '~1')


def _array_index(token, length, index, allow_end):
    if allow_end and token == '-':
        return length
    if not re.fullmatch(r'0|[1-9]\d*', token):
        raise _fault(f'Operation {index}: {token!r} is not an array index', PATCH_INVALID, 'INVALID_INDEX', index=index)
    if len(token) > 18:
        raise _fault(f'Operation {index}: the array index is out of range', PATCH_INVALID, 'INVALID_INDEX', index=index)
    position = int(token)
    if position > length or (position == length and not allow_end):
        raise _fault(f'Operation {index}: array index {position} is out of range', PATCH_INVALID, 'INVALID_INDEX',
                     index=index)
    return position


def _parent(document, tokens, index, path):
    target = document
    for token in tokens[:-1]:
        if isinstance(target, dict) and token in target:
            target = target[token]
        elif isinstance(target, list):
            target = target[_array_index(token, len(target), index, False)]
        else:
            raise _fault(f'Operation {index}: {path} does not exist', PATCH_INVALID, 'PATH_NOT_FOUND', index=index, path=path)
    return target


def _get(document, tokens, index, path):
    target = document
    for token in tokens:
        if isinstance(target, dict) and token in target:
            target = target[token]
        elif isinstance(target, list):
            target = target[_array_index(token, len(target), index, False)]
        else:
            raise _fault(f'Operation {index}: {path} does not exist', PATCH_INVALID, 'PATH_NOT_FOUND', index=index, path=path)
    return target


def json_equal(left, right):
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if isinstance(left, (int, float, Decimal)) and isinstance(right, (int, float, Decimal)):
        try:
            return Decimal(str(left)) == Decimal(str(right))
        except InvalidOperation:
            return False
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(json_equal(left[key], right[key]) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(json_equal(a, b) for a, b in zip(left, right))
    return type(left) is type(right) and left == right


def _add(document, tokens, value, index, path):
    if not tokens:
        return value
    parent = _parent(document, tokens, index, path)
    if isinstance(parent, dict):
        parent[tokens[-1]] = value
    elif isinstance(parent, list):
        parent.insert(_array_index(tokens[-1], len(parent), index, True), value)
    else:
        raise _fault(f'Operation {index}: the parent of {path} is not an object or array', PATCH_INVALID,
                     'PATH_NOT_FOUND', index=index, path=path)
    return document


def _remove(document, tokens, index, path):
    if not tokens:
        raise _fault(f'Operation {index}: the document root cannot be removed', PATCH_INVALID, 'INVALID_POINTER',
                     index=index)
    parent = _parent(document, tokens, index, path)
    if isinstance(parent, dict) and tokens[-1] in parent:
        return parent.pop(tokens[-1])
    if isinstance(parent, list):
        return parent.pop(_array_index(tokens[-1], len(parent), index, False))
    raise _fault(f'Operation {index}: {path} does not exist', PATCH_INVALID, 'PATH_NOT_FOUND', index=index, path=path)


def apply_patch(document, patch):
    if not isinstance(patch, list):
        raise _fault('A JSON Patch must be an array of operations', PATCH_INVALID, 'NOT_ARRAY')
    if len(patch) > 100000:
        raise _fault('A JSON Patch is limited to 100000 operations', PATCH_INVALID, 'TOO_MANY_OPERATIONS')
    result = copy.deepcopy(document)
    for index, operation in enumerate(patch):
        if not isinstance(operation, dict):
            raise _fault(f'Operation {index} must be an object', PATCH_INVALID, 'INVALID_OPERATION', index=index)
        op = operation.get('op')
        path = operation.get('path')
        tokens = _pointer(path, index)
        if op in ('add', 'replace', 'test') and 'value' not in operation:
            raise _fault(f'Operation {index}: {op} needs a value', PATCH_INVALID, 'MISSING_VALUE', index=index)
        if op == 'add':
            result = _add(result, tokens, copy.deepcopy(operation['value']), index, path)
        elif op == 'remove':
            _remove(result, tokens, index, path)
        elif op == 'replace':
            if not tokens:
                result = copy.deepcopy(operation['value'])
            else:
                _get(result, tokens, index, path)
                _remove(result, tokens, index, path)
                result = _add(result, tokens, copy.deepcopy(operation['value']), index, path)
        elif op in ('move', 'copy'):
            source = operation.get('from')
            source_tokens = _pointer(source, index)
            if op == 'move' and tokens[:len(source_tokens)] == source_tokens and len(tokens) > len(source_tokens):
                raise _fault(f'Operation {index}: cannot move {source} into its own child', PATCH_INVALID,
                             'INVALID_MOVE', index=index)
            value = _get(result, source_tokens, index, source)
            if op == 'move':
                if source_tokens == tokens:
                    continue
                _remove(result, source_tokens, index, source)
            else:
                value = copy.deepcopy(value)
            result = _add(result, tokens, value, index, path)
        elif op == 'test':
            actual = _get(result, tokens, index, path)
            if not json_equal(actual, operation['value']):
                raise _fault(f'Operation {index}: test failed at {path or "/"}', PATCH_TEST, 'TEST_FAILED',
                             index=index, path=path)
        else:
            raise _fault(f'Operation {index}: op must be add, remove, replace, move, copy or test', PATCH_INVALID,
                         'INVALID_OPERATION', index=index)
    return result


def merge_patch(document, patch, depth=0):
    if depth > MAX_DEPTH:
        raise _fault('The merge patch is nested too deeply', PATCH_INVALID, 'TOO_DEEP')
    if not isinstance(patch, dict):
        return copy.deepcopy(patch)
    result = copy.deepcopy(document) if isinstance(document, dict) else {}
    for key, value in patch.items():
        if value is None:
            result.pop(key, None)
        else:
            result[key] = merge_patch(result.get(key), value, depth + 1)
    return result


def diff(source, target, path='', depth=0):
    if depth > MAX_DEPTH:
        raise _fault('The documents are nested too deeply to compare', PATCH_INVALID, 'TOO_DEEP')
    if json_equal(source, target):
        return []
    if isinstance(source, dict) and isinstance(target, dict):
        operations = []
        for key in source:
            if key not in target:
                operations.append({'op': 'remove', 'path': f'{path}/{_escape_token(key)}'})
        for key, value in target.items():
            child = f'{path}/{_escape_token(key)}'
            if key not in source:
                operations.append({'op': 'add', 'path': child, 'value': copy.deepcopy(value)})
            else:
                operations.extend(diff(source[key], value, child, depth + 1))
        return operations
    if isinstance(source, list) and isinstance(target, list):
        operations = []
        common = min(len(source), len(target))
        for position in range(common):
            operations.extend(diff(source[position], target[position], f'{path}/{position}', depth + 1))
        for position in range(len(source) - 1, common - 1, -1):
            operations.append({'op': 'remove', 'path': f'{path}/{position}'})
        for position in range(common, len(target)):
            operations.append({'op': 'add', 'path': f'{path}/{position}', 'value': copy.deepcopy(target[position])})
        return operations
    return [{'op': 'replace', 'path': path, 'value': copy.deepcopy(target)}]


def json_patch(config, payload):
    mode = _choice(config.get('patchMode'), ('apply', 'merge', 'diff'), 'apply', 'patchMode', PATCH_INVALID)
    document = _json_value(config.get('document', payload), 'document', PATCH_INVALID)
    if mode == 'diff':
        if 'target' not in config:
            raise _fault('Map the target document to compare with', PATCH_INVALID, 'MISSING_TARGET')
        target = _json_value(config.get('target'), 'target', PATCH_INVALID)
        operations = diff(document, target)
        return {'patch': operations, 'document': target, 'operationCount': len(operations),
                'changed': bool(operations), 'patchMode': mode}
    if 'patch' not in config or config.get('patch') in (None, ''):
        raise _fault('Map the patch to apply', PATCH_INVALID, 'MISSING_PATCH')
    patch = _json_value(config.get('patch'), 'patch', PATCH_INVALID)
    if mode == 'merge':
        result = merge_patch(document, patch)
        count = len(patch) if isinstance(patch, dict) else 1
    else:
        result = apply_patch(document, patch)
        count = len(patch)
    return {'document': result, 'patch': patch, 'operationCount': count, 'changed': not json_equal(document, result),
            'patchMode': mode}


# ---------------------------------------------------------------- record query

QUERY_CONFIGURATION = 'QUERY_CONFIGURATION'
MAX_RECORDS = 1_000_000
_CONDITION = re.compile(
    r'(?P<path>[^\s!=<>]+)\s+(?P<op>not\s+in|in|contains|startsWith|endsWith|exists|missing|isEmpty|notEmpty)\b\s*(?P<value>.*)'
    r'|(?P<path2>[^\s!=<>]+)\s*(?P<op2>==|=|!=|<>|>=|<=|>|<)\s*(?P<value2>.+)', re.I)


def _literal(text, line):
    text = text.strip()
    if not text:
        raise _fault(f'Filter line {line} needs a value', QUERY_CONFIGURATION, 'MISSING_VALUE', line=line)
    if len(text) >= 2 and text[0] == text[-1] and text[0] in '"\'':
        return text[1:-1]
    lowered = text.lower()
    if lowered in ('true', 'false'):
        return lowered == 'true'
    if lowered == 'null':
        return None
    if re.fullmatch(r'-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?', text):
        return Decimal(text)
    return text


def _list_literal(text, line):
    text = text.strip()
    if text.startswith('[') and text.endswith(']'):
        text = text[1:-1]
    items = (match[0] for match in re.finditer(r'\s*(?:"[^"]*"|\'[^\']*\')\s*(?=,|$)|[^,]+', text))
    values = [_literal(item, line) for item in items if item.strip()]
    if not values:
        raise _fault(f'Filter line {line}: in needs a list such as [US, CA]', QUERY_CONFIGURATION, 'MISSING_VALUE',
                     line=line)
    return values


def parse_filters(text):
    conditions = []
    for line, raw in enumerate(str(text or '').splitlines(), 1):
        raw = raw.strip()
        if not raw or raw.startswith('#'):
            continue
        match = _CONDITION.fullmatch(raw)
        if not match:
            raise _fault(f'Filter line {line} "{raw[:80]}" must look like status = shipped or amount >= 100',
                         QUERY_CONFIGURATION, 'INVALID_FILTER', line=line)
        if match['path']:
            path, op, value = match['path'], re.sub(r'\s+', ' ', match['op'].lower()), match['value']
            if op in ('exists', 'missing', 'isempty', 'notempty'):
                if value.strip():
                    raise _fault(f'Filter line {line}: {op} takes no value', QUERY_CONFIGURATION, 'INVALID_FILTER',
                                 line=line)
                value = None
            elif op in ('in', 'not in'):
                value = _list_literal(value, line)
            else:
                value = _literal(value, line)
                if not isinstance(value, str):
                    value = _template_value_text(value)
        else:
            path, op, value = match['path2'], match['op2'], _literal(match['value2'], line)
            op = {'==': '=', '<>': '!='}.get(op, op)
        conditions.append((path_parts(path, f'Filter line {line} path', QUERY_CONFIGURATION), op, value, raw))
    if len(conditions) > 200:
        raise _fault('At most 200 filter conditions are supported', QUERY_CONFIGURATION, 'TOO_MANY_FILTERS')
    return conditions


def _number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, Decimal)):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(repr(value)) if math.isfinite(value) else None
    if isinstance(value, str) and re.fullmatch(r'\s*-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?\s*', value):
        return Decimal(value.strip())
    return None


def _compare(actual, op, expected):
    if op == 'exists':
        return actual is not _MISSING
    if op == 'missing':
        return actual is _MISSING
    if op in ('isempty', 'notempty'):
        empty = actual in (_MISSING, None, '') or isinstance(actual, (list, dict)) and not actual
        return empty if op == 'isempty' else not empty
    if actual is _MISSING:
        return op in ('!=', 'not in')
    if op in ('in', 'not in'):
        found = any(_compare(actual, '=', item) for item in expected)
        return found if op == 'in' else not found
    if op in ('contains', 'startswith', 'endswith'):
        if isinstance(actual, list):
            # A list contains an element equal to the value (numbers compare numerically).
            item_value = Decimal(expected) if _number(expected) is not None else expected
            return op == 'contains' and any(_compare(item, '=', item_value) for item in actual)
        text = _template_value_text(actual) if actual is not None else ''
        return (expected in text if op == 'contains' else text.startswith(expected) if op == 'startswith'
                else text.endswith(expected))
    actual = jsonable(actual)
    # Unquoted numbers compare numerically with numbers and numeric text; quoted values compare as text.
    left = _number(actual)
    right = expected if isinstance(expected, Decimal) else None
    if left is not None and right is not None and not isinstance(actual, bool):
        outcome = (left > right) - (left < right)
    elif op in ('=', '!='):
        if expected is None or actual is None or isinstance(expected, bool) or isinstance(actual, bool):
            equal = actual is expected if expected is None or actual is None else (
                isinstance(actual, bool) and isinstance(expected, bool) and actual == expected)
        else:
            equal = _template_value_text(actual) == _template_value_text(expected)
        return equal if op == '=' else not equal
    elif isinstance(actual, str) and isinstance(expected, str):
        outcome = (actual > expected) - (actual < expected)
    else:
        return False
    return {'=': outcome == 0, '!=': outcome != 0, '>': outcome > 0, '>=': outcome >= 0,
            '<': outcome < 0, '<=': outcome <= 0}[op]


def _sort_key(value):
    if value is _MISSING or value is None:
        return (3, '')
    number = _number(value)  # Numbers and numeric text sort numerically, like filters compare them.
    if number is not None:
        return (0, number)
    if isinstance(value, bool):
        return (2, int(value))
    if isinstance(value, str):
        return (1, value)
    return (1, _template_value_text(value))


def parse_sort(text):
    keys = []
    for item in _split_list(text):
        match = re.fullmatch(r'(\S+)(?:\s+(asc|desc|ascending|descending))?', item, re.I)
        if not match:
            raise _fault(f'Sort key "{item[:60]}" must look like amount desc', QUERY_CONFIGURATION, 'INVALID_SORT')
        keys.append((path_parts(match[1], 'Sort path', QUERY_CONFIGURATION),
                     (match[2] or 'asc').lower().startswith('desc')))
    return keys


def _json_number(number):
    """A Decimal result as the number JSON would carry: an int, or an exact float
    that keeps every digit. Run, Debug and the exported engine then agree."""
    if number is None:
        return None
    if number == number.to_integral_value() and abs(number) < Decimal(2) ** 63:
        return int(number)
    return exact_float(decimal_text(number))


def parse_aggregates(text):
    aggregates = []
    for item in _split_list(text) or ['count']:
        match = re.fullmatch(r'(count|sum|min|max|avg)(?:\(\s*([^)]*?)\s*\))?', item, re.I)
        if not match or (match[1].lower() != 'count' and not match[2]):
            raise _fault(f'Aggregate "{item[:60]}" must be count, sum(path), min(path), max(path) or avg(path)',
                         QUERY_CONFIGURATION, 'INVALID_AGGREGATE')
        function = match[1].lower()
        path = match[2] or ''
        name = function if not path else f'{function}_{re.sub(r"[^0-9A-Za-z]+", "_", path).strip("_")}'
        aggregates.append((function, path_parts(path, 'Aggregate path', QUERY_CONFIGURATION) if path else None, name))
    return aggregates


def _projection(text):
    fields = []
    for item in _split_list(text):
        match = re.fullmatch(r'(\S+)(?:\s+as\s+([A-Za-z_][\w-]*))?', item, re.I)
        if not match:
            raise _fault(f'Field "{item[:60]}" must look like customer.name as customerName', QUERY_CONFIGURATION,
                         'INVALID_FIELD')
        parts = path_parts(match[1], 'Field path', QUERY_CONFIGURATION)
        name = match[2] or next((part for part in reversed(parts) if isinstance(part, str)), match[1])
        fields.append((parts, name))
    return fields


def query_records(config, payload):
    records = _json_value(config.get('records', payload), 'records')
    if not isinstance(records, list):
        raise _fault('records must be an array of objects', code='NOT_ARRAY')
    if len(records) > MAX_RECORDS:
        raise _fault('Query Records is limited to 1,000,000 records', code='TOO_MANY_RECORDS')
    conditions = parse_filters(config.get('filter'))
    mode = _choice(config.get('matchMode'), ('all', 'any'), 'all', 'matchMode', QUERY_CONFIGURATION)
    sort = parse_sort(config.get('sortBy'))
    distinct = [path_parts(item, 'Distinct path', QUERY_CONFIGURATION) for item in _split_list(config.get('distinctBy'))]
    group = _split_list(config.get('groupBy'))
    group_paths = [path_parts(item, 'Group path', QUERY_CONFIGURATION) for item in group]
    aggregates = parse_aggregates(config.get('aggregates')) if group else []
    fields = _projection(config.get('selectFields'))
    offset = _integer(config.get('offset'), 0, 0, MAX_RECORDS, 'offset', QUERY_CONFIGURATION)
    limit = _integer(config.get('limit'), 0, 0, MAX_RECORDS, 'limit', QUERY_CONFIGURATION)
    matched = []
    for index, record in enumerate(records):
        if conditions:
            results = (_compare(lookup(record, parts), op, value) for parts, op, value, _ in conditions)
            if not (all(results) if mode == 'all' else any(results)):
                continue
        matched.append(record)
    if distinct:
        seen, unique = set(), []
        for record in matched:
            key = dumps_exact(same_numbers([None if (value := lookup(record, parts)) is _MISSING else value
                                            for parts in distinct]), sort_keys=True, default=str)
            if key not in seen:
                seen.add(key)
                unique.append(record)
        matched = unique
    for parts, descending in reversed(sort):
        present = [record for record in matched if lookup(record, parts) not in (_MISSING, None)]
        absent = [record for record in matched if lookup(record, parts) in (_MISSING, None)]
        present.sort(key=lambda record: _sort_key(lookup(record, parts)), reverse=descending)
        matched = present + absent  # Missing values always sort last.
    total = len(matched)
    page = matched[offset:offset + limit if limit else None]
    result = {'totalMatched': total, 'groups': []}
    if group:
        buckets = {}
        for record in matched:
            values = [lookup(record, parts) for parts in group_paths]
            values = [None if value is _MISSING else value for value in values]
            key = dumps_exact(same_numbers(values), sort_keys=True, default=str)
            bucket = buckets.setdefault(key, {'values': values, 'records': []})
            bucket['records'].append(record)
        groups = []
        for bucket in buckets.values():
            row = {name: value for name, value in zip(group, bucket['values'])}
            for function, parts, name in aggregates:
                if function == 'count':
                    row[name] = len(bucket['records'])
                    continue
                numbers = [_number(lookup(record, parts)) for record in bucket['records']]
                numbers = [number for number in numbers if number is not None]
                if function == 'sum':
                    total = sum(numbers, Decimal(0))
                elif function == 'avg':
                    total = (sum(numbers, Decimal(0)) / len(numbers)) if numbers else None
                else:
                    total = (min(numbers) if function == 'min' else max(numbers)) if numbers else None
                row[name] = _json_number(total)
            groups.append(row)
        result['groups'] = groups[offset:offset + limit if limit else None]
        result['groupCount'] = len(groups)
    if fields:
        page = [{name: (None if (value := lookup(record, parts)) is _MISSING else value) for parts, name in fields}
                for record in page]
    result.update(records=page, count=len(page))
    return result


# ------------------------------------------------------------------ dispatch

def execute(operation, config, payload=None, raw_config=None):
    if operation == 'webhook_verify':
        return webhook_verify(config, payload, raw_config)
    if operation == 'webhook_sign':
        return webhook_sign(config, payload, raw_config)
    if operation == 'hash_payload':
        return hash_payload(config, payload)
    if operation == 'schedule_window':
        return schedule_window(config, payload)
    if operation == 'render_template':
        return render_template(config, payload)
    if operation == 'json_patch':
        return json_patch(config, payload)
    if operation == 'query_records':
        return query_records(config, payload)
    raise _fault(f'Unsupported integration toolkit operation {operation}', code='UNSUPPORTED')
