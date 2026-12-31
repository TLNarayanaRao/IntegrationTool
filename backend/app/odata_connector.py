"""OData Query over the shared MINA HTTP transport.

Builds an OData v4 (or v2) query from Configuration, follows server-driven
paging links and returns the entity records. HTTP behaviour (authentication,
TLS, OAuth, proxies, retries, redirects, limits and HTTP_* faults) is
delegated unchanged to ``http_transport.request``.

Filter values are never concatenated into the URL as typed text: ``{name}``
placeholders in the filter are replaced by OData literals built from the
``filterParameters`` input, with quotes escaped, so a value cannot change the
filter. Paging links must stay on the origin of the first request, so a
server cannot redirect the connection credentials elsewhere.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from datetime import date, datetime
from decimal import Decimal

from .faults import RuntimeFault
from .json_exact import decimal_text, loads_exact
from .http_transport import http_status_fault, request as http_request
from .text_safety import decode_received

ODATA_ERROR = 'ODATA_ERROR'
_PLACEHOLDER = re.compile(r'\{([A-Za-z_][\w]*)\}')
_IDENTIFIER_LIST = re.compile(r"[\w./*$@:,()=; '-]*")
# Activity keys that belong to OData or cannot apply to a paged GET.
_ODATA_KEYS = {'entitySet', 'select', 'filter', 'orderBy', 'expand', 'top', 'skip', 'search', 'includeCount',
               'followNextLinks', 'maxPages', 'maxRecords', 'odataVersion', 'filterParameters', 'operation', 'payload',
               'inputMappings', 'body', 'method', 'bodyType', 'contentType', 'responseFile', 'responseBodyMode',
               'sendBodyMode', 'streamRequest', 'requestModel', 'RestInputRequest', '_mimeEnvelope', 'resourceId',
               'raiseForStatus', 'successStatusCodes', 'openApiDocument', 'query', 'url'}


def _invalid(message, code='INVALID_INPUT'):
    return RuntimeFault(message, fault_type='VALIDATION', code=code)


def _whole(value, default, minimum, maximum, label):
    if value in (None, ''):
        return default
    try:
        if isinstance(value, bool):
            raise ValueError
        number = int(Decimal(str(value).strip()))
        if Decimal(str(value).strip()) != number:
            raise ValueError
    except (ValueError, ArithmeticError):
        raise _invalid(f'{label} must be a whole number from {minimum} to {maximum}', 'INVALID_SETTING') from None
    if not minimum <= number <= maximum:
        raise _invalid(f'{label} must be a whole number from {minimum} to {maximum}', 'INVALID_SETTING')
    return number


def _flag(value, default):
    if value in (None, ''):
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('true', '1', 'yes', 'on')


def literal(value, version='4.0'):
    """An OData literal for a filter parameter value."""
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, int):
        return str(value)
    if isinstance(value, Decimal):
        return decimal_text(value) + ('m' if version == '2.0' else '')
    if isinstance(value, float):
        if value != value or value in (float('inf'), float('-inf')):
            raise _invalid('Filter parameters cannot be NaN or infinite', 'INVALID_PARAMETER')
        return repr(value)
    if isinstance(value, datetime):
        text = value.isoformat()
        return f"datetime'{text}'" if version == '2.0' else text
    if isinstance(value, date):
        return f"datetime'{value.isoformat()}T00:00:00'" if version == '2.0' else value.isoformat()
    if isinstance(value, (list, tuple)):
        return '(' + ','.join(literal(item, version) for item in value) + ')'
    if isinstance(value, dict):
        raise _invalid('Filter parameters must be text, numbers, booleans, null or lists', 'INVALID_PARAMETER')
    return "'" + str(value).replace("'", "''") + "'"


def build_filter(template, parameters, version='4.0'):
    if template in (None, ''):
        return ''
    if isinstance(parameters, str):
        try:
            parameters = json.loads(parameters) if parameters.strip() else {}
        except ValueError:
            raise _invalid('Filter parameters must be a JSON object', 'INVALID_PARAMETER') from None
    parameters = parameters or {}
    if not isinstance(parameters, dict):
        raise _invalid('Filter parameters must be an object of names and values', 'INVALID_PARAMETER')

    def replace(match):
        name = match.group(1)
        if name not in parameters:
            raise _invalid(f'Filter placeholder {{{name}}} has no value in Filter parameters', 'MISSING_PARAMETER')
        return literal(parameters[name], version)

    return _PLACEHOLDER.sub(replace, str(template))


def _option(value, label):
    text = str(value or '').strip()
    if any(character in text for character in '\r\n\x00&#') or not _IDENTIFIER_LIST.fullmatch(text):
        raise _invalid(f'{label} contains characters that are not allowed in an OData option', 'INVALID_OPTION')
    return text


def query_options(cfg):
    version = '2.0' if str(cfg.get('odataVersion') or '4.0').strip() in ('2', '2.0') else '4.0'
    options = {}
    for key, name in (('select', '$select'), ('orderBy', '$orderby'), ('expand', '$expand')):
        text = _option(cfg.get(key), key)
        if text:
            options[name] = text
    query_filter = build_filter(cfg.get('filter'), cfg.get('filterParameters'), version)
    if any(character in query_filter for character in '\r\n\x00'):
        raise _invalid('The filter cannot contain line breaks', 'INVALID_OPTION')
    if query_filter:
        options['$filter'] = query_filter
    top = _whole(cfg.get('top'), None, 1, 1000000, 'top')
    skip = _whole(cfg.get('skip'), None, 0, 100000000, 'skip')
    if top is not None:
        options['$top'] = str(top)
    if skip:
        options['$skip'] = str(skip)
    search = str(cfg.get('search') or '').strip()
    if search:
        if version == '2.0':
            raise _invalid('$search needs OData v4', 'INVALID_OPTION')
        if any(character in search for character in '\r\n\x00'):
            raise _invalid('search cannot contain line breaks', 'INVALID_OPTION')
        options['$search'] = search
    if _flag(cfg.get('includeCount'), False):
        if version == '2.0':
            options['$inlinecount'] = 'allpages'
        else:
            options['$count'] = 'true'
    if version == '2.0':
        options['$format'] = 'json'
    return options, version


def _origin(url):
    parts = urllib.parse.urlsplit(url)
    scheme = parts.scheme.lower()
    return scheme, (parts.hostname or '').lower(), parts.port or (443 if scheme == 'https' else 80)


def _base(cfg, connection):
    """The absolute URL of the first request, when it can be known, for paging-link checks."""
    merged = {**(connection or {}), **{key: value for key, value in cfg.items() if value not in (None, '')}}
    url = str(cfg.get('url') or '')
    if urllib.parse.urlsplit(url).scheme:
        return url
    base = str(merged.get('baseUrl') or '')
    if not base and merged.get('host'):
        scheme = 'https' if _flag(merged.get('tlsEnabled'), False) else str(merged.get('scheme') or 'http')
        base = f'{scheme}://{merged["host"]}:{merged.get("port") or (443 if scheme == "https" else 80)}'
    return urllib.parse.urljoin(base.rstrip('/') + '/', url.lstrip('/')) if base else ''


def _records(payload, version):
    """records, count, next link from a v4 or v2 JSON body."""
    if not isinstance(payload, dict):
        return None
    if 'value' in payload and isinstance(payload['value'], list):
        return payload['value'], payload.get('@odata.count', payload.get('odata.count')), \
            payload.get('@odata.nextLink', payload.get('odata.nextLink'))
    data = payload.get('d')
    if isinstance(data, dict) and isinstance(data.get('results'), list):
        count = data.get('__count')
        return data['results'], int(count) if isinstance(count, str) and count.isdigit() else count, data.get('__next')
    if isinstance(data, list):
        return data, None, None
    if isinstance(data, dict):
        return [data], None, None
    if version == '4.0' and '@odata.context' in payload:
        single = {key: value for key, value in payload.items() if not key.startswith('@odata.')}
        return [single], None, None
    return None


def _odata_error(payload):
    if isinstance(payload, dict) and isinstance(payload.get('error'), dict):
        error = payload['error']
        message = error.get('message')
        if isinstance(message, dict):
            message = message.get('value')
        return str(error.get('code') or ''), str(message or 'OData error')[:500], error
    return None


def query(cfg, resource_type=None, connection=None):
    if connection is not None and resource_type != 'http':
        raise _invalid('OData Query requires a shared HTTP client connection', 'CONNECTION_TYPE')
    entity_set = str(cfg.get('entitySet') or '').strip().strip('/')
    if entity_set and any(part.split('(')[0].strip('.') == '' for part in entity_set.split('/')):
        raise _invalid('Entity set must not contain empty, "." or ".." path segments', 'INVALID_ENTITY_SET')
    if entity_set and not re.fullmatch(r"[\w.\-]+(?:\([^/?#\r\n]*\))?(?:/[\w.\-]+(?:\([^/?#\r\n]*\))?)*", entity_set):
        raise _invalid('Entity set must be a resource path such as Products or Orders(10248)/Order_Details',
                       'INVALID_ENTITY_SET')
    url = str(cfg.get('url') or '').strip()
    if not url and not (connection or {}).get('baseUrl') and not (connection or {}).get('host'):
        raise _invalid('Enter the OData service URL or select an HTTP connection with a base URL', 'MISSING_URL')
    if entity_set:
        url = (url.rstrip('/') + '/' + entity_set) if url else entity_set
    options, version = query_options(cfg)
    follow = _flag(cfg.get('followNextLinks'), True)
    max_pages = _whole(cfg.get('maxPages'), 10, 1, 1000, 'maxPages')
    max_records = _whole(cfg.get('maxRecords'), 10000, 1, 1000000, 'maxRecords')
    headers = cfg.get('headers') or {}
    if isinstance(headers, str):
        try:
            headers = json.loads(headers) if headers.strip() else {}
        except ValueError:
            raise _invalid('Headers must be a JSON object', 'INVALID_HEADERS') from None
    if not isinstance(headers, dict):
        raise _invalid('Headers must be a name/value object', 'INVALID_HEADERS')
    headers = {key: value for key, value in headers.items() if str(key).lower() not in ('accept',)}
    if version == '4.0':
        headers.setdefault('OData-MaxVersion', '4.0')
    settings = {key: value for key, value in cfg.items()
                if key not in _ODATA_KEYS and (not key.startswith('_') or key == '_httpScope')}
    settings.update(operation='request', method='GET', headers=headers, raiseForStatus=False,
                    accept='application/json;odata.metadata=minimal, application/json;q=0.9' if version == '4.0'
                    else 'application/json')
    base = _base({**cfg, 'url': url}, connection)
    origin = _origin(base) if base else None
    records, count, pages, link, truncated = [], None, 0, None, False
    target, params = url, options
    while True:
        response = http_request({**settings, 'url': target, 'query': params}, connection)
        pages += 1
        status = response.get('statusCode')
        if response.get('endpoint'):  # a backup endpoint answered: its paging links lead back to it
            base = _base({**cfg, 'url': url, 'baseUrl': response['endpoint']}, connection)
            origin = _origin(base)
        payload = response.get('body')
        if isinstance(payload, (bytes, bytearray)):
            payload = decode_received(payload)
        if isinstance(payload, str):
            try:
                payload = loads_exact(payload) if payload.strip() else None
            except ValueError:
                payload = None
        succeeded = isinstance(status, int) and 200 <= status <= 299
        if not succeeded:
            error = _odata_error(payload)
            if error and isinstance(status, int) and 400 <= status < 500 and status != 429:
                code, message, details = error
                raise RuntimeFault(f'OData request failed: {message}', fault_type=ODATA_ERROR, code=code,
                                   details={'statusCode': status, 'error': details})
            raise http_status_fault(status, response.get('headers') or {})
        page = _records(payload, version)
        if page is None:
            raise RuntimeFault('The endpoint did not return an OData JSON response', fault_type=ODATA_ERROR,
                               code='INVALID_RESPONSE', details={'statusCode': status})
        values, page_count, link = page
        if count is None and isinstance(page_count, (int, Decimal)) and not isinstance(page_count, bool):
            count = int(page_count)
        room = max_records - len(records)
        records.extend(values[:room])
        if len(values) > room:
            truncated = True
            break
        if not link or not follow:
            break
        if pages >= max_pages:
            truncated = True
            break
        if not isinstance(link, str):
            raise RuntimeFault('The paging link is not text', fault_type=ODATA_ERROR, code='INVALID_NEXT_LINK')
        absolute = urllib.parse.urljoin(base, link) if base else link
        if urllib.parse.urlsplit(absolute).scheme:
            if origin is None or _origin(absolute) != origin:
                raise RuntimeFault('The paging link points to another host; it was not followed', fault_type=ODATA_ERROR,
                                   code='UNTRUSTED_NEXT_LINK')
        target, params, link = absolute, {}, absolute
    return {'records': records, 'count': count, 'recordCount': len(records), 'pages': pages,
            'nextLink': link if truncated or not follow else None, 'truncated': truncated, 'statusCode': status}


def execute(operation, cfg, resource_type=None, connection=None):
    if operation != 'odata_query':
        raise _invalid(f'Unsupported OData operation {operation}')
    return query(cfg, resource_type, connection)
