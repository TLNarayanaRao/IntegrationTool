"""GraphQL Invoke over the shared MINA HTTP transport.

HTTP behaviour (authentication, TLS, OAuth, proxies, retries, redirects,
header checks, limits and HTTP_* faults) is delegated unchanged to
``http_transport.request``. This module only builds the GraphQL request body
and interprets the GraphQL response envelope.
"""
from __future__ import annotations

import json
import re

from .faults import RuntimeFault
from .json_exact import loads_exact
from .http_transport import http_status_fault, request as http_request
from .text_safety import decode_received

_OPERATION_NAME = re.compile(r'^[_A-Za-z][_0-9A-Za-z]*$')
# Activity keys that belong to GraphQL or to HTTP features that cannot apply.
_GRAPHQL_KEYS = {'query', 'variables', 'operationName', 'allowPartialData', 'operation', 'payload', 'inputMappings',
                 'body', 'method', 'bodyType', 'contentType', 'responseFile', 'responseBodyMode', 'sendBodyMode',
                 'streamRequest', 'requestModel', 'RestInputRequest', '_mimeEnvelope', 'resourceId', 'raiseForStatus',
                 'successStatusCodes', 'openApiDocument'}
MAX_REPORTED_ERRORS = 50


def _invalid(message, code='INVALID_INPUT'):
    return RuntimeFault(message, fault_type='VALIDATION', code=code)


def _flag(value):
    if isinstance(value, bool):
        return value
    text = str(value if value is not None else '').strip().lower()
    if text in ('', 'false', '0', 'no', 'off'):
        return False
    if text in ('true', '1', 'yes', 'on'):
        return True
    raise _invalid('allowPartialData must be true or false')


def request_body(cfg):
    query = cfg.get('query')
    if not isinstance(query, str) or not query.strip():
        raise _invalid('Enter or map a GraphQL query or mutation', 'MISSING_QUERY')
    variables = cfg.get('variables')
    if isinstance(variables, str):
        try:
            variables = loads_exact(variables) if variables.strip() else None
        except ValueError:
            raise _invalid('GraphQL variables must be a JSON object', 'INVALID_VARIABLES') from None
    if variables is not None and not isinstance(variables, dict):
        raise _invalid('GraphQL variables must be a JSON object', 'INVALID_VARIABLES')
    body = {'query': query}
    if variables:
        body['variables'] = variables
    name = cfg.get('operationName')
    if name not in (None, ''):
        if not isinstance(name, str) or not _OPERATION_NAME.match(name):
            raise _invalid('operationName must be a GraphQL name such as GetOrders', 'INVALID_OPERATION_NAME')
        body['operationName'] = name
    return body


def invoke(cfg, resource_type=None, connection=None):
    if connection is not None and resource_type != 'http':
        raise _invalid('GraphQL Invoke requires a shared HTTP client connection', 'CONNECTION_TYPE')
    body = request_body(cfg)
    partial = _flag(cfg.get('allowPartialData'))
    settings = {key: value for key, value in cfg.items() if key not in _GRAPHQL_KEYS}
    headers = settings.get('headers') or {}
    if isinstance(headers, str):
        try:
            headers = json.loads(headers) if headers.strip() else {}
        except ValueError:
            raise _invalid('Headers must be a JSON object', 'INVALID_HEADERS') from None
    if not isinstance(headers, dict):
        raise _invalid('Headers must be a name/value object', 'INVALID_HEADERS')
    headers = {key: value for key, value in headers.items() if str(key).lower() not in ('content-type', 'accept')}
    settings.update(operation='request', method='POST', body=body, bodyType='json', headers=headers,
                    contentType='application/json', accept='application/graphql-response+json, application/json;q=0.9',
                    raiseForStatus=False)
    # GraphQL-over-HTTP servers answer request errors (parse, validation) with
    # HTTP 4xx and a GraphQL errors body. Read that body first so the fault
    # carries the server's messages; other failures keep their HTTP_* fault.
    response = http_request(settings, connection)
    status = response.get('statusCode')
    succeeded = isinstance(status, int) and 200 <= status <= 299
    if not succeeded and (not isinstance(status, int) or status == 429 or status >= 500):
        raise http_status_fault(status, response.get('headers') or {})
    payload = response.get('body')
    if isinstance(payload, (bytes, bytearray)):
        payload = decode_received(payload)
    if isinstance(payload, str):
        try:
            # application/graphql-response+json arrives as text; keep numbers exact
            # (a float would round 12345678901234567.89).
            payload = loads_exact(payload)
        except ValueError:
            payload = None
    if not succeeded and not (isinstance(payload, dict) and payload.get('errors')):
        raise http_status_fault(status, response.get('headers') or {})
    if not isinstance(payload, dict) or not ({'data', 'errors'} & payload.keys()):
        raise RuntimeFault('The endpoint did not return a GraphQL response', fault_type='GRAPHQL_ERROR',
                           code='INVALID_RESPONSE', details={'statusCode': response.get('statusCode')})
    errors = payload.get('errors') or []
    if not isinstance(errors, list):
        errors = [errors]
    data = payload.get('data')
    result = {'data': data, 'errors': errors, 'hasErrors': bool(errors), 'extensions': payload.get('extensions') or {},
              'statusCode': response.get('statusCode')}
    if errors and not (partial and data is not None and succeeded):
        first = errors[0] if isinstance(errors[0], dict) else {'message': str(errors[0])}
        extensions = first.get('extensions') if isinstance(first.get('extensions'), dict) else {}
        message = str(first.get('message') or 'GraphQL error')[:500]
        suffix = f' (+{len(errors) - 1} more)' if len(errors) > 1 else ''
        raise RuntimeFault(f'GraphQL request failed: {message}{suffix}', fault_type='GRAPHQL_ERROR',
                           code=str(extensions.get('code') or ''),
                           details={'errors': errors[:MAX_REPORTED_ERRORS], 'errorCount': len(errors), 'data': data,
                                    'statusCode': response.get('statusCode')})
    return result


def execute(operation, cfg, resource_type=None, connection=None):
    if operation != 'graphql_invoke':
        raise _invalid(f'Unsupported GraphQL operation {operation}')
    return invoke(cfg, resource_type, connection)
