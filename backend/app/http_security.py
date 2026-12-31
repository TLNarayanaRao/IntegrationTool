"""API keys, AWS Signature Version 4 and WS-Security UsernameToken for HTTP, REST and SOAP."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import urllib.parse
from datetime import datetime, timedelta, timezone

WSSE = 'http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd'
WSU = 'http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd'
TOKEN_PROFILE = 'http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#'
MESSAGE_SECURITY = 'http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#'
SOAP_NAMESPACES = ('http://schemas.xmlsoap.org/soap/envelope/', 'http://www.w3.org/2003/05/soap-envelope')
RESERVED_KEY_HEADERS = {'host', 'content-length', 'content-type', 'transfer-encoding', 'connection'}


def _fault(message, kind='HTTP_CONFIGURATION', status=400):
    from .http_transport import HTTPFault
    return HTTPFault(message, kind, status)


# API key ---------------------------------------------------------------------

def api_key(cfg):
    """(location, name, value) of the configured API key."""
    location = str(cfg.get('apiKeyLocation') or 'header').lower()
    name = str(cfg.get('apiKeyName') or 'X-API-Key').strip()
    value = str(cfg.get('apiKeySecret') or '')
    if location not in ('header', 'query', 'cookie'):
        raise _fault('The API key location must be header, query or cookie')
    if not value:
        raise _fault('API key is required')
    if location != 'query' and not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name) or not name:
        raise _fault('The API key name is not valid')
    if location == 'header' and name.lower() in RESERVED_KEY_HEADERS:
        raise _fault('Choose another header name for the API key')
    if location != 'query' and (not value.isascii() or not value.isprintable() or location == 'cookie' and re.search(r'[\s";,\\]', value)):
        raise _fault('The API key contains characters that cannot be sent')
    return location, name, value


def apply_api_key(cfg, headers, url, query):
    """Add the key to the outgoing request; returns the changed query (or URL)."""
    location, name, value = api_key(cfg)
    if location == 'header':
        headers[name.lower()] = value
    elif location == 'cookie':
        existing = headers.get('cookie')
        existing = '; '.join(existing) if isinstance(existing, list) else existing
        headers['cookie'] = f'{existing}; {name}={value}' if existing else f'{name}={value}'
    elif query is not None:
        query = query.set(name, value)
    else:
        parts = urllib.parse.urlsplit(url)
        kept = [item for item in parts.query.split('&') if item and urllib.parse.unquote_plus(item.split('=', 1)[0]) != name]
        kept.append(urllib.parse.quote(name, safe='') + '=' + urllib.parse.quote(value, safe=''))
        url = urllib.parse.urlunsplit(parts._replace(query='&'.join(kept)))
    return url, query


def supplied_api_keys(cfg, target, headers):
    """Every value the caller sent under the configured key name."""
    location, name, _ = api_key(cfg)
    if location == 'header':
        value = headers.get(name.lower())
        return value if isinstance(value, list) else [] if value is None else [str(value)]
    if location == 'query':
        pairs = urllib.parse.parse_qsl(target.partition('?')[2], keep_blank_values=True)
        return [value for key, value in pairs if key == name]
    pairs = (item.strip().partition('=') for item in str(headers.get('cookie') or '').split(';'))
    return [value for key, _, value in pairs if key == name]


# AWS Signature Version 4 -----------------------------------------------------

def validate_aws(cfg):
    for key, label in (('awsAccessKeyId', 'AWS access key ID'), ('awsSecretAccessKey', 'AWS secret access key'),
                       ('awsRegion', 'AWS region'), ('awsService', 'AWS service name')):
        if not cfg.get(key):
            raise _fault(label + ' is required')


def sign_aws(cfg, method, url, headers, payload_hash, now=None):
    """Return the headers that sign one request. ``url`` is the exact URL to send."""
    validate_aws(cfg)
    region, service = str(cfg['awsRegion']), str(cfg['awsService'])
    now = now or datetime.now(timezone.utc)
    stamp, day = now.strftime('%Y%m%dT%H%M%SZ'), now.strftime('%Y%m%d')
    parts = urllib.parse.urlsplit(url)
    signed = {str(key).lower(): ' '.join(str(value).split()) for key, value in headers.items()
              if str(key).lower() in ('host', 'content-type') or str(key).lower().startswith('x-amz-')}
    signed['x-amz-date'] = stamp
    added = {'x-amz-date': stamp}
    if cfg.get('awsSessionToken'):
        signed['x-amz-security-token'] = added['x-amz-security-token'] = str(cfg['awsSessionToken'])
    path = parts.path or '/'
    if service == 's3':
        signed['x-amz-content-sha256'] = added['x-amz-content-sha256'] = payload_hash
        path = urllib.parse.quote(urllib.parse.unquote_to_bytes(path), safe='/-_.~')
    else:
        segments = []
        for segment in path.split('/'):
            if segment == '..':
                segments = segments[:-1]
            elif segment not in ('', '.'):
                segments.append(segment)
        path = '/' + '/'.join(segments) + ('/' if segments and path.endswith('/') else '')
        path = urllib.parse.quote(path, safe='/-_.~')  # the already encoded path is encoded once more
    def encode(value):
        return urllib.parse.quote(urllib.parse.unquote_to_bytes(value), safe='-_.~')
    query = sorted((encode(name), encode(value)) for name, _, value in (item.partition('=') for item in parts.query.split('&') if item))
    names = ';'.join(sorted(signed))
    canonical = '\n'.join((method.upper(), path, '&'.join(f'{name}={value}' for name, value in query),
                           ''.join(f'{name}:{signed[name]}\n' for name in sorted(signed)), names, payload_hash))
    scope = f'{day}/{region}/{service}/aws4_request'
    text = '\n'.join(('AWS4-HMAC-SHA256', stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()))
    key = ('AWS4' + str(cfg['awsSecretAccessKey'])).encode()
    for item in (day, region, service, 'aws4_request'):
        key = hmac.new(key, item.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, text.encode(), hashlib.sha256).hexdigest()
    added['Authorization'] = (f'AWS4-HMAC-SHA256 Credential={cfg["awsAccessKeyId"]}/{scope}, '
                              f'SignedHeaders={names}, Signature={signature}')
    return added


# WS-Security UsernameToken ---------------------------------------------------

def ws_security_mode(cfg):
    mode = str(cfg.get('wsSecurity') or 'none')
    if mode.lower() == 'none':
        return None
    if mode not in ('PasswordText', 'PasswordDigest'):
        raise _fault('WS-Security must be none, PasswordText or PasswordDigest')
    if not cfg.get('wsUsername') or not cfg.get('wsPassword'):
        raise _fault('WS-Security requires a user name and password')
    return mode


def _window(cfg):
    from .http_transport import number
    return int(number(cfg, 'wsTimestampSeconds', 300, 1, 86400))


def _digest(nonce, created, password):
    return base64.b64encode(hashlib.sha1(nonce + created.encode() + password.encode()).digest()).decode()


def _envelope(value):
    from lxml import etree
    from .data_formats import DataFormats
    try:
        root = etree.fromstring(DataFormats.safe_xml(value), etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True))
    except (etree.XMLSyntaxError, ValueError, TypeError):
        return None, None
    namespace = etree.QName(root).namespace
    if etree.QName(root).localname != 'Envelope' or namespace not in SOAP_NAMESPACES:
        return None, None
    return root, namespace


def add_ws_security(cfg, envelope, now=None):
    """Return the envelope with a Timestamp and UsernameToken; unchanged when WS-Security is off."""
    mode = ws_security_mode(cfg)
    if mode is None:
        return envelope
    from lxml import etree
    root, soap = _envelope(envelope)
    if root is None:
        raise _fault('WS-Security requires a SOAP envelope')
    now = now or datetime.now(timezone.utc)
    created = now.strftime('%Y-%m-%dT%H:%M:%SZ')
    header = root.find(f'{{{soap}}}Header')
    if header is None:
        header = etree.Element(f'{{{soap}}}Header')
        root.insert(0, header)
    for old in header.findall(f'{{{WSSE}}}Security'):
        if old.get(f'{{{soap}}}actor') is None and old.get(f'{{{soap}}}role') is None:
            header.remove(old)
    security = etree.SubElement(header, f'{{{WSSE}}}Security', nsmap={'wsse': WSSE, 'wsu': WSU})
    security.set(f'{{{soap}}}mustUnderstand', '1')
    stamp = etree.SubElement(security, f'{{{WSU}}}Timestamp')
    etree.SubElement(stamp, f'{{{WSU}}}Created').text = created
    etree.SubElement(stamp, f'{{{WSU}}}Expires').text = (now + timedelta(seconds=_window(cfg))).strftime('%Y-%m-%dT%H:%M:%SZ')
    token = etree.SubElement(security, f'{{{WSSE}}}UsernameToken')
    etree.SubElement(token, f'{{{WSSE}}}Username').text = str(cfg['wsUsername'])
    password = etree.SubElement(token, f'{{{WSSE}}}Password', Type=TOKEN_PROFILE + mode)
    nonce = os.urandom(16)
    password.text = _digest(nonce, created, str(cfg['wsPassword'])) if mode == 'PasswordDigest' else str(cfg['wsPassword'])
    encoded = etree.SubElement(token, f'{{{WSSE}}}Nonce', EncodingType=MESSAGE_SECURITY + 'Base64Binary')
    encoded.text = base64.b64encode(nonce).decode()
    etree.SubElement(token, f'{{{WSU}}}Created').text = created
    return etree.tostring(root, encoding='unicode')


def _time(text):
    try:
        value = datetime.fromisoformat(str(text or '').strip().replace('Z', '+00:00'))
    except ValueError:
        raise _fault('WS-Security authentication failed', 'HTTP_SECURITY', 403) from None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def check_ws_security(cfg, envelope, now=None):
    """Verify the token of an incoming envelope. Returns (envelope without the token, user name)."""
    mode = ws_security_mode(cfg)
    if mode is None:
        return envelope, None
    from lxml import etree
    from .http_transport import _same_secret, claim_once
    refused = _fault('WS-Security authentication failed', 'HTTP_SECURITY', 403)
    root, soap = _envelope(envelope)
    headers = root.findall(f'{{{soap}}}Header') if root is not None else []
    tokens = [item for header in headers for security in header.findall(f'{{{WSSE}}}Security')
              for item in security.findall(f'{{{WSSE}}}UsernameToken')]
    if len(headers) != 1 or len(tokens) != 1:
        raise refused
    [token] = tokens
    def text(name, namespace=WSSE):
        found = token.findall(f'{{{namespace}}}{name}')
        if len(found) > 1:
            raise refused
        return (found[0].text or '') if found else ''
    now, window = now or datetime.now(timezone.utc), _window(cfg)
    skew = timedelta(seconds=min(window, 300))
    password = token.find(f'{{{WSSE}}}Password')
    kind = str(password.get('Type') or TOKEN_PROFILE + 'PasswordText') if password is not None else ''
    if kind != TOKEN_PROFILE + mode:
        raise refused
    known_user = _same_secret(text('Username').strip(), str(cfg['wsUsername']))
    created = text('Created', WSU).strip()
    if mode == 'PasswordDigest':
        try:
            nonce = base64.b64decode(text('Nonce').strip(), validate=True)
        except ValueError:
            raise refused from None
        if not nonce or not created:
            raise refused
        expected = _digest(nonce, created, str(cfg['wsPassword']))
        supplied = text('Password').strip()
    else:
        expected, supplied = str(cfg['wsPassword']), text('Password')
    if not _same_secret(supplied, expected) or not known_user:
        raise refused
    if created and not now - timedelta(seconds=window) <= _time(created) <= now + skew:
        raise refused
    for stamp in token.getparent().findall(f'{{{WSU}}}Timestamp'):
        begins, ends = stamp.findtext(f'{{{WSU}}}Created'), stamp.findtext(f'{{{WSU}}}Expires')
        if begins and _time(begins) > now + skew or ends and _time(ends) <= now:
            raise refused
    if mode == 'PasswordDigest':  # a captured digest token works only once
        claim_once(cfg, 'wsse:' + str(cfg['wsPassword']), base64.b64encode(nonce).decode(), 2 * window)
    # The flow and its log get the message without the password.
    for security in headers[0].findall(f'{{{WSSE}}}Security'):
        for item in security.findall(f'{{{WSSE}}}UsernameToken'):
            security.remove(item)
        if not any(child.tag != f'{{{WSU}}}Timestamp' for child in security):
            headers[0].remove(security)
    return etree.tostring(root, encoding='unicode'), str(cfg['wsUsername'])
