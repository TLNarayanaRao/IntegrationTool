"""LDAP / Active Directory search and modify activities (ldap3).

Faults: VALIDATION for invalid activity input, LDAP_AUTHENTICATION when the
directory rejects the bind, LDAP_ERROR for connection, TLS, timeout and
operation failures (the fault code is the LDAP result description, for
example noSuchObject). The bind password never appears in output or faults.
"""
from __future__ import annotations

import base64
import binascii
import re
import ssl
import urllib.parse
from datetime import date, datetime

import ldap3
from ldap3.core import exceptions as ldap_errors
from ldap3.utils.conv import escape_filter_chars
from ldap3.utils.dn import parse_dn

from .faults import RuntimeFault
from .ldap_tls import ldap_tls

LDAP_RESOURCE = 'ldap'
PAGED_RESULTS = '1.2.840.113556.1.4.319'
# Replaced in tests by ldap3.MOCK_SYNC; production always uses a real socket.
_STRATEGY = ldap3.SYNC
_AUTH_RESULTS = {7, 8, 48, 49}  # authMethodNotSupported, strongerAuthRequired, inappropriateAuthentication, invalidCredentials
_PLACEHOLDER = re.compile(r'\{([A-Za-z_][A-Za-z0-9_]*)\}')
_ATTRIBUTE = re.compile(r'^(?:[A-Za-z][A-Za-z0-9-]*|\d+(?:\.\d+)+)(?:;[A-Za-z0-9-]+)*$|^[*+]$')
_SCOPES = {'base': ldap3.BASE, 'one': ldap3.LEVEL, 'level': ldap3.LEVEL, 'subtree': ldap3.SUBTREE}
_ACTIONS = {'replace': ldap3.MODIFY_REPLACE, 'add': ldap3.MODIFY_ADD, 'delete': ldap3.MODIFY_DELETE}


def _invalid(message, code='INVALID_INPUT'):
    return RuntimeFault(message, fault_type='VALIDATION', code=code)


def _error(message, code='', details=None, cause=None):
    return RuntimeFault(message, fault_type='LDAP_ERROR', code=code, details=details or {}, cause=cause)


def _flag(value, default):
    if value is None or value == '':
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ('true', '1', 'yes', 'on'):
        return True
    if text in ('false', '0', 'no', 'off'):
        return False
    raise _invalid(f'Expected true or false, received {value!r}')


def _integer(cfg, key, default, minimum, maximum):
    raw = cfg.get(key)
    if raw is None or raw == '':
        return default
    if isinstance(raw, bool) or isinstance(raw, float) and not raw.is_integer():
        raise _invalid(f'{key} must be a whole number')
    try:
        value = int(str(raw).strip()) if isinstance(raw, str) else int(raw)
    except (TypeError, ValueError):
        raise _invalid(f'{key} must be a whole number') from None
    if not minimum <= value <= maximum:
        raise _invalid(f'{key} must be between {minimum} and {maximum}')
    return value


def _dn(value, label='DN'):
    if not isinstance(value, str) or not value.strip():
        raise _invalid(f'{label} is required', 'MISSING_DN')
    if any(character in value for character in '\r\n\x00'):
        raise _invalid(f'{label} cannot contain line breaks', 'INVALID_DN')
    try:
        parse_dn(value.strip())
    except (ldap_errors.LDAPInvalidDnError, ValueError, IndexError):
        raise _invalid(f'{label} is not a valid distinguished name', 'INVALID_DN') from None
    return value.strip()


def _settings(resource_type, connection, cfg):
    if resource_type is None and not connection:
        raise _invalid('Select a shared LDAP connection', 'CONNECTION_REQUIRED')
    if resource_type != LDAP_RESOURCE:
        raise _invalid('This activity requires a shared LDAP connection', 'CONNECTION_TYPE')
    settings = dict(connection or {})
    if cfg.get('timeoutSeconds') not in (None, ''):
        settings['timeoutSeconds'] = cfg['timeoutSeconds']
    url = urllib.parse.urlsplit(str(settings.get('url') or '').strip())
    if url.scheme not in ('ldap', 'ldaps') or not url.hostname:
        raise _invalid('The LDAP connection URL must start with ldaps:// or ldap://', 'CONNECTION_URL')
    settings['_url'] = url
    settings['_startTls'] = url.scheme == 'ldap' and _flag(settings.get('startTls'), True)
    if url.scheme == 'ldap' and not settings['_startTls']:
        raise _invalid('Use LDAPS or StartTLS; plain LDAP would expose the bind password', 'PLAINTEXT_LDAP')
    return settings


def _server(settings):
    url = settings['_url']
    verify = _flag(settings.get('verifyTls'), True)
    tls = ldap_tls(url.hostname, validate=ssl.CERT_REQUIRED if verify else ssl.CERT_NONE,
                   ca_certs_file=settings.get('caFile') or None, version=ssl.PROTOCOL_TLS_CLIENT)
    return ldap3.Server(url.hostname, port=url.port or (636 if url.scheme == 'ldaps' else 389),
                        use_ssl=url.scheme == 'ldaps', tls=tls, get_info=ldap3.NONE,
                        connect_timeout=_integer(settings, 'timeoutSeconds', 10, 1, 300))


def _result(connection):
    result = connection.result or {}
    return (int(result.get('result') or 0), str(result.get('description') or ''), str(result.get('message') or ''))


def _connect(settings):
    timeout = _integer(settings, 'timeoutSeconds', 10, 1, 300)
    user = str(settings.get('bindDn') or '').strip() or None
    if user:
        _dn(user, 'Bind DN')
    connection = ldap3.Connection(_server(settings), user=user, password=str(settings.get('bindPassword') or '') or None,
                                  client_strategy=_STRATEGY, raise_exceptions=False, receive_timeout=timeout,
                                  auto_referrals=False, read_only=False)
    try:
        connection.open()
        if settings['_startTls'] and not connection.start_tls():
            raise _error('The directory refused StartTLS', 'TLS')
        if not connection.bind():
            code, description, _ = _result(connection)
            if code in _AUTH_RESULTS or not code:
                raise RuntimeFault('The directory rejected the bind credentials', fault_type='LDAP_AUTHENTICATION',
                                   code=description or 'invalidCredentials', details={'resultCode': code})
            raise _error('The directory bind failed', description, {'resultCode': code})
        return connection
    except BaseException:
        _close(connection)
        raise


def _close(connection):
    try:
        connection.unbind()
    except (ldap_errors.LDAPException, OSError):
        pass


def _filter(cfg):
    template = cfg.get('filter')
    if template in (None, ''):
        template = '(objectClass=*)'
    if not isinstance(template, str) or any(character in template for character in '\r\n\x00'):
        raise _invalid('The search filter must be one line of text', 'INVALID_FILTER')
    parameters = cfg.get('filterParameters') or {}
    if not isinstance(parameters, dict):
        raise _invalid('Filter parameters must be a name/value object', 'INVALID_FILTER')

    def substitute(match):
        name = match[1]
        if name not in parameters or parameters[name] is None:
            raise _invalid(f'Filter parameter {name} is not mapped', 'MISSING_FILTER_PARAMETER')
        value = parameters[name]
        if isinstance(value, (dict, list)):
            raise _invalid(f'Filter parameter {name} must be a single value', 'INVALID_FILTER')
        # Values are data, never filter syntax: escape *, (, ), \ and NUL.
        return escape_filter_chars(str(value).lower() if isinstance(value, bool) else str(value))
    text = _PLACEHOLDER.sub(substitute, template.strip())
    if not (text.startswith('(') and text.endswith(')')) or text.count('(') != text.count(')'):
        raise _invalid('The search filter must be a parenthesized LDAP filter', 'INVALID_FILTER')
    return text


def _attributes(value):
    if value in (None, '', []):
        return [ldap3.ALL_ATTRIBUTES]
    items = value if isinstance(value, list) else str(value).split(',')
    names = [str(item).strip() for item in items if str(item).strip()]
    for name in names:
        if not _ATTRIBUTE.match(name):
            raise _invalid(f'Invalid attribute name: {name!r}', 'INVALID_ATTRIBUTE')
    return names or [ldap3.ALL_ATTRIBUTES]


def _plain(value):
    if isinstance(value, (bytes, bytearray)):
        return base64.b64encode(bytes(value)).decode('ascii')
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _raw(value):
    """Directory values without a schema: UTF-8 text stays text, anything else is Base64."""
    if isinstance(value, (bytes, bytearray)):
        try:
            text = bytes(value).decode('utf-8')
        except UnicodeDecodeError:
            return base64.b64encode(bytes(value)).decode('ascii')
        if any(ord(character) < 32 and character not in '\t\r\n' for character in text):
            return base64.b64encode(bytes(value)).decode('ascii')
        return text
    return _plain(value)


def _entry(item):
    attributes = {}
    raw = item.get('raw_attributes')
    for name, value in (raw if raw is not None else item.get('attributes') or {}).items():
        values = value if isinstance(value, (list, tuple)) else [value]
        attributes[name] = [_raw(entry) for entry in values]
    return {'dn': item.get('dn'), 'attributes': attributes}


def search(cfg, resource_type, connection_settings):
    settings = _settings(resource_type, connection_settings, cfg)
    base = _dn(cfg.get('baseDn'), 'Base DN') if cfg.get('baseDn') not in (None, '') else _dn(settings.get('baseDn'), 'Base DN')
    scope_name = str(cfg.get('scope') or 'subtree').strip().lower()
    if scope_name not in _SCOPES:
        raise _invalid('Scope must be base, one or subtree', 'INVALID_SCOPE')
    search_filter = _filter(cfg)
    attributes = _attributes(cfg.get('attributes'))
    limit = _integer(cfg, 'sizeLimit', 1000, 1, 100000)
    page_size = _integer(cfg, 'pageSize', 0, 0, 10000)
    time_limit = _integer(cfg, 'timeLimitSeconds', 0, 0, 3600)
    connection = None
    try:
        connection = _connect(settings)
        entries, truncated, cookie, pages = [], False, None, 0
        while True:
            # Ask for one entry more than the maximum so truncation is detected even
            # when a server (or the test double) does not report sizeLimitExceeded.
            request = {'search_base': base, 'search_filter': search_filter, 'search_scope': _SCOPES[scope_name],
                       'attributes': attributes, 'size_limit': 0 if page_size else limit + 1, 'time_limit': time_limit}
            if page_size:
                request.update(paged_size=min(page_size, limit + 1 - len(entries)), paged_cookie=cookie)
            connection.search(**request)
            pages += 1
            code, description, message = _result(connection)
            if code == 4:
                truncated = True
            elif code not in (0,):
                raise _error(f'LDAP search failed: {description or code}', description or str(code),
                             {'resultCode': code, 'description': description, 'message': message, 'baseDn': base})
            for item in connection.response or ():
                if item.get('type') != 'searchResEntry':
                    continue
                if len(entries) >= limit:
                    truncated = True
                    break
                entries.append(_entry(item))
            control = ((connection.result or {}).get('controls') or {}).get(PAGED_RESULTS) or {}
            cookie = (control.get('value') or {}).get('cookie')
            if not page_size or not cookie or truncated:
                break
            if len(entries) >= limit:
                truncated = True
                break
        return {'entries': entries, 'count': len(entries), 'truncated': truncated, 'pages': pages,
                'baseDn': base, 'filter': search_filter}
    except RuntimeFault:
        raise
    except ldap_errors.LDAPInvalidFilterError:
        raise _invalid('The search filter is not valid LDAP syntax', 'INVALID_FILTER') from None
    except ldap_errors.LDAPException as error:
        raise _transport_error(error) from None
    finally:
        if connection is not None:
            _close(connection)


def _transport_error(error):
    if isinstance(error, (ldap_errors.LDAPStartTLSError, ldap_errors.LDAPSSLConfigurationError)):
        return _error('The LDAP TLS negotiation failed', 'TLS', cause=error)
    if isinstance(error, ldap_errors.LDAPSocketReceiveError) and 'timed out' in str(error).lower():
        return _error('The directory did not respond before the timeout', 'TIMEOUT', cause=error)
    if isinstance(error, (ldap_errors.LDAPSocketOpenError, ldap_errors.LDAPCommunicationError)):
        return _error('The directory server could not be reached', 'CONNECTION', cause=error)
    return _error(f'LDAP operation failed: {type(error).__name__}', 'LDAP', cause=error)


def _values(value, label):
    items = value if isinstance(value, list) else [value]
    result = []
    for item in items:
        if isinstance(item, dict) and set(item) == {'base64'}:
            try:
                result.append(base64.b64decode(str(item['base64']), validate=True))
            except (binascii.Error, ValueError):
                raise _invalid(f'{label} has an invalid Base64 value', 'INVALID_BASE64') from None
        elif isinstance(item, (str, int, float)) and not isinstance(item, bool):
            result.append(str(item))
        elif isinstance(item, bool):
            result.append('TRUE' if item else 'FALSE')
        else:
            raise _invalid(f'{label} values must be text, numbers, booleans or {{"base64": ...}}', 'INVALID_VALUE')
    return result


def _attribute_name(name):
    if not isinstance(name, str) or not _ATTRIBUTE.match(name) or name in ('*', '+'):
        raise _invalid(f'Invalid attribute name: {name!r}', 'INVALID_ATTRIBUTE')
    return name


def modify(cfg, resource_type, connection_settings):
    settings = _settings(resource_type, connection_settings, cfg)
    change = str(cfg.get('changeType') or 'modify').strip().lower()
    if change not in ('add', 'modify', 'delete'):
        raise _invalid('changeType must be add, modify or delete', 'INVALID_CHANGE_TYPE')
    dn = _dn(cfg.get('dn'))
    request = None
    if change == 'add':
        attributes = cfg.get('attributes')
        if not isinstance(attributes, dict) or not attributes:
            raise _invalid('Add requires an attributes object including objectClass', 'MISSING_ATTRIBUTES')
        request = {_attribute_name(name): _values(value, name) for name, value in attributes.items()}
        if not any(name.lower() == 'objectclass' for name in request):
            raise _invalid('Add requires objectClass', 'MISSING_OBJECT_CLASS')
    elif change == 'modify':
        changes = cfg.get('changes')
        if isinstance(changes, dict):
            changes = [changes]
        if not isinstance(changes, list) or not changes:
            raise _invalid('Modify requires a list of attribute changes', 'MISSING_CHANGES')
        request = {}
        for index, item in enumerate(changes, 1):
            if not isinstance(item, dict):
                raise _invalid(f'Change {index} must be an object', 'INVALID_CHANGE')
            name = _attribute_name(item.get('attribute'))
            action = str(item.get('action') or 'replace').strip().lower()
            if action not in _ACTIONS:
                raise _invalid(f'Change {index} action must be replace, add or delete', 'INVALID_CHANGE')
            raw = item.get('values', [])
            values = [] if raw in (None, []) else _values(raw, name)
            if action == 'add' and not values:
                raise _invalid(f'Change {index} adds no values', 'INVALID_CHANGE')
            request.setdefault(name, []).append((_ACTIONS[action], values))
    connection = None
    try:
        connection = _connect(settings)
        if change == 'add':
            connection.add(dn, attributes=request)
        elif change == 'modify':
            connection.modify(dn, request)
        else:
            connection.delete(dn)
        code, description, message = _result(connection)
        if code != 0:
            raise _error(f'LDAP {change} failed: {description or code}', description or str(code),
                         {'resultCode': code, 'description': description, 'message': message, 'dn': dn})
        return {'dn': dn, 'changeType': change, 'success': True, 'resultCode': code, 'description': description or 'success'}
    except RuntimeFault:
        raise
    except ldap_errors.LDAPException as error:
        raise _transport_error(error) from None
    finally:
        if connection is not None:
            _close(connection)


def check_connection(connection_settings):
    """Open the connection, negotiate TLS and bind with the configured identity."""
    try:
        connection = _connect(_settings(LDAP_RESOURCE, connection_settings, {}))
    except RuntimeFault as error:
        return {'ok': False, 'message': str(error)}
    except ldap_errors.LDAPException as error:
        return {'ok': False, 'message': str(_transport_error(error))}
    _close(connection)
    return {'ok': True, 'message': 'LDAP connection and bind succeeded'}


def execute(operation, cfg, resource_type=None, connection=None):
    if operation == 'ldap_search':
        return search(cfg, resource_type, connection)
    if operation == 'ldap_modify':
        return modify(cfg, resource_type, connection)
    raise _invalid(f'Unsupported LDAP operation {operation}')
