"""Email activities: SMTP send, IMAP receive and offline MIME parsing.

Faults use the documented activity types: VALIDATION for invalid activity
input, EMAIL_AUTHENTICATION for rejected credentials, EMAIL_SEND and
EMAIL_RECEIVE for transport, TLS, timeout and server failures. Connection
credentials are never copied into outputs, fault messages or fault details.
"""
from __future__ import annotations

import base64
import binascii
import email
import email.policy
import imaplib
import mimetypes
import re
import smtplib
import socket
import ssl
from datetime import date, datetime, timezone
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import format_datetime, getaddresses, make_msgid
from pathlib import Path

from .faults import RuntimeFault
from .text_safety import decode_received

MiB = 1024 * 1024
SMTP_RESOURCE, IMAP_RESOURCE = 'smtp', 'imap'
_HEADER_NAME = re.compile(r'^[!-9;-~]+$')
# Structural headers are owned by the activity; custom headers cannot replace them.
_RESERVED_HEADERS = {'from', 'to', 'cc', 'bcc', 'subject', 'message-id', 'date', 'mime-version', 'reply-to',
                     'content-type', 'content-transfer-encoding', 'content-disposition', 'sender'}
_ADDRESS = re.compile(r'^[^@\s<>()\[\]\\,;:"]+@[^@\s<>()\[\]\\,;:"]+$')
_IMAP_MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')


def _fault(message, fault_type, code='', details=None, cause=None):
    return RuntimeFault(message, fault_type=fault_type, code=code, details=details or {}, cause=cause)


def _invalid(message, code='INVALID_INPUT'):
    return _fault(message, 'VALIDATION', code)


def _flag(value, default=False):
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


def _text(value, label, *, allow_newlines=False):
    if value is None:
        return ''
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise _invalid(f'{label} must be text')
    text = str(value)
    if not allow_newlines and any(character in text for character in '\r\n\x00'):
        raise _invalid(f'{label} cannot contain line breaks', 'HEADER_INJECTION')
    return text


def _settings(resource_type, connection, expected, cfg):
    if resource_type is None and not connection:
        raise _invalid(f'Select a shared {expected.upper()} connection', 'CONNECTION_REQUIRED')
    if resource_type != expected:
        raise _invalid(f'This activity requires a shared {expected.upper()} connection', 'CONNECTION_TYPE')
    settings = dict(connection or {})
    if cfg.get('timeoutSeconds') not in (None, ''):
        settings['timeoutSeconds'] = cfg['timeoutSeconds']
    host = str(settings.get('host') or '').strip()
    if not host or any(character in host for character in '\r\n\x00 /'):
        raise _invalid(f'The {expected.upper()} connection needs a valid host', 'CONNECTION_HOST')
    settings['host'] = host
    return settings


def _tls_context(settings):
    context = ssl.create_default_context(cafile=str(settings['caFile']) if settings.get('caFile') else None)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    if not _flag(settings.get('verifyTls'), True):
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


def _security(settings, allowed, default):
    value = str(settings.get('security') or default).strip().lower()
    if value not in allowed:
        raise _invalid(f'Security must be one of: {", ".join(allowed)}', 'CONNECTION_SECURITY')
    return value


def _transport_fault(error, fault_type):
    """Translate socket, TLS and timeout failures without leaking settings."""
    if isinstance(error, (socket.timeout, TimeoutError)):
        return _fault('The mail server did not respond before the timeout', fault_type, 'TIMEOUT', cause=error)
    if isinstance(error, ssl.SSLCertVerificationError):
        return _fault('The mail server certificate could not be verified', fault_type, 'TLS_VERIFICATION', cause=error)
    if isinstance(error, ssl.SSLError):
        return _fault('The TLS handshake with the mail server failed', fault_type, 'TLS', cause=error)
    if isinstance(error, socket.gaierror):
        return _fault('The mail server host name could not be resolved', fault_type, 'DNS', cause=error)
    return _fault(f'The mail server connection failed: {type(error).__name__}', fault_type, 'CONNECTION', cause=error)


# --------------------------------------------------------------------- send

def _addresses(value, label, *, required=False):
    """Accept text, a list of text or {name, address} objects."""
    if value is None or value == '':
        items = []
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        items = [value]
    result = []
    for item in items:
        if isinstance(item, dict):
            name = _text(item.get('name') or '', f'{label} name')
            pairs = [(name, _text(item.get('address') or item.get('email') or '', f'{label} address'))]
        else:
            text = _text(item, label)
            if not text.strip():
                continue
            pairs = getaddresses([text])
            if not pairs or any(not address and not name for name, address in pairs):
                raise _invalid(f'{label} contains an invalid address', 'INVALID_ADDRESS')
        for name, address in pairs:
            address = address.strip()
            if not _ADDRESS.match(address):
                raise _invalid(f'{label} contains an invalid address: {address or name!r}', 'INVALID_ADDRESS')
            try:
                local, domain = address.rsplit('@', 1)
                result.append(Address(display_name=name.strip(), username=local, domain=domain))
            except (ValueError, TypeError, IndexError) as error:
                raise _invalid(f'{label} contains an invalid address: {address!r}', 'INVALID_ADDRESS') from error
    if required and not result:
        raise _invalid(f'{label} requires at least one address', 'MISSING_RECIPIENT')
    return result


def _attachment_bytes(item, index, limit):
    label = f'Attachment {index}'
    if not isinstance(item, dict):
        raise _invalid(f'{label} must be an object with name and content')
    encoded, path = item.get('contentBase64'), item.get('filePath')
    if (encoded not in (None, '')) == (path not in (None, '')):
        raise _invalid(f'{label} needs exactly one of contentBase64 or filePath', 'ATTACHMENT_SOURCE')
    if path not in (None, ''):
        source = Path(str(path)).expanduser()
        try:
            size = source.stat().st_size
            if not source.is_file():
                raise OSError
        except OSError:
            raise _invalid(f'{label} file is not readable: {source.name}', 'ATTACHMENT_FILE') from None
        if size > limit:
            raise _invalid(f'{label} exceeds the attachment size limit', 'ATTACHMENT_TOO_LARGE')
        return source.read_bytes(), source.name
    if not isinstance(encoded, str):
        raise _invalid(f'{label} contentBase64 must be Base64 text')
    if len(encoded) > 4 * ((limit + 2) // 3) + 4:
        raise _invalid(f'{label} exceeds the attachment size limit', 'ATTACHMENT_TOO_LARGE')
    try:
        data = base64.b64decode(''.join(encoded.split()), validate=True)
    except (binascii.Error, ValueError):
        raise _invalid(f'{label} contentBase64 is not valid Base64', 'INVALID_BASE64') from None
    if len(data) > limit:
        raise _invalid(f'{label} exceeds the attachment size limit', 'ATTACHMENT_TOO_LARGE')
    return data, ''


def build_message(cfg, settings=None):
    """Return (EmailMessage, envelope sender, envelope recipients)."""
    settings = settings or {}
    sender = _addresses(cfg.get('from') or settings.get('fromAddress'), 'From', required=True)
    if len(sender) != 1:
        raise _invalid('From must contain exactly one address', 'INVALID_ADDRESS')
    to, cc = _addresses(cfg.get('to'), 'To'), _addresses(cfg.get('cc'), 'Cc')
    bcc, reply_to = _addresses(cfg.get('bcc'), 'Bcc'), _addresses(cfg.get('replyTo'), 'Reply-To')
    if not (to or cc or bcc):
        raise _invalid('Add at least one To, Cc or Bcc recipient', 'MISSING_RECIPIENT')
    subject = _text(cfg.get('subject'), 'Subject')
    text_body = _text(cfg.get('textBody'), 'Text body', allow_newlines=True)
    html_body = _text(cfg.get('htmlBody'), 'HTML body', allow_newlines=True)
    message = EmailMessage(policy=email.policy.SMTP)
    message['From'] = sender[0]
    if to:
        message['To'] = to
    if cc:
        message['Cc'] = cc
    if reply_to:
        message['Reply-To'] = reply_to
    message['Subject'] = subject
    message['Date'] = format_datetime(datetime.now(timezone.utc))
    domain = sender[0].domain if sender[0].domain.isascii() else 'mina.local'
    message['Message-ID'] = make_msgid(domain=domain)
    headers = cfg.get('headers') or {}
    if not isinstance(headers, dict):
        raise _invalid('Custom headers must be a name/value object')
    for name, value in headers.items():
        if not isinstance(name, str) or not _HEADER_NAME.match(name):
            raise _invalid(f'Invalid custom header name: {name!r}', 'HEADER_INJECTION')
        if name.lower() in _RESERVED_HEADERS:
            raise _invalid(f'{name} is set by the activity and cannot be a custom header', 'RESERVED_HEADER')
        for item in value if isinstance(value, list) else [value]:
            message[name] = _text(item, f'Header {name}')
    if text_body or not html_body:
        message.set_content(text_body)
        if html_body:
            message.add_alternative(html_body, subtype='html')
    else:
        message.set_content(html_body, subtype='html')
    limit = _integer(cfg, 'maxAttachmentBytes', 10 * MiB, 1, 100 * MiB)
    attachments = cfg.get('attachments') or []
    if not isinstance(attachments, list):
        raise _invalid('Attachments must be a list')
    for index, item in enumerate(attachments, 1):
        data, file_name = _attachment_bytes(item, index, limit)
        name = _text(item.get('name') or file_name, f'Attachment {index} name')
        name = name.replace('\\', '/').rsplit('/', 1)[-1].strip()
        if not name:
            raise _invalid(f'Attachment {index} needs a file name', 'ATTACHMENT_NAME')
        content_type = _text(item.get('contentType') or mimetypes.guess_type(name)[0] or 'application/octet-stream',
                             f'Attachment {index} content type').strip().lower()
        if not re.fullmatch(r'[a-z0-9!#$&^_.+-]+/[a-z0-9!#$&^_.+-]+', content_type):
            raise _invalid(f'Attachment {index} content type is invalid', 'ATTACHMENT_TYPE')
        maintype, subtype = content_type.split('/', 1)
        if maintype in ('text', 'multipart', 'message'):
            # Keep attachment bytes exact: never re-encode text or nest MIME trees.
            maintype, subtype = ('application', 'octet-stream') if maintype != 'text' else (maintype, subtype)
        message.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    recipients = [address.addr_spec for address in (*to, *cc, *bcc)]
    return message, sender[0].addr_spec, list(dict.fromkeys(recipients))


def send(cfg, resource_type, connection):
    settings = _settings(resource_type, connection, SMTP_RESOURCE, cfg)
    message, envelope_from, recipients = build_message(cfg, settings)
    international = not all(address.isascii() for address in (envelope_from, *recipients))
    try:
        wire = message.as_bytes(policy=message.policy.clone(utf8=True)) if international else message.as_bytes()
    except (ValueError, TypeError, UnicodeError) as error:
        raise _invalid(f'The message could not be encoded: {error}', 'ENCODING') from None
    maximum = _integer(cfg, 'maxMessageBytes', 25 * MiB, 1024, 200 * MiB)
    if len(wire) > maximum:
        raise _invalid('The message exceeds the configured size limit', 'MESSAGE_TOO_LARGE')
    security = _security(settings, ('starttls', 'ssl', 'none'), 'starttls')
    port = _integer(settings, 'port', {'ssl': 465, 'starttls': 587, 'none': 25}[security], 1, 65535)
    timeout = _integer(settings, 'timeoutSeconds', 30, 1, 600)
    username, password = str(settings.get('username') or ''), str(settings.get('password') or '')
    if username and security == 'none':
        raise _invalid('Credentials require SMTPS or STARTTLS', 'PLAINTEXT_CREDENTIALS')
    local_name = str(settings.get('localHostname') or socket.gethostname() or 'localhost')
    client = None
    try:
        if security == 'ssl':
            client = smtplib.SMTP_SSL(settings['host'], port, local_hostname=local_name, timeout=timeout,
                                      context=_tls_context(settings))
        else:
            client = smtplib.SMTP(settings['host'], port, local_hostname=local_name, timeout=timeout)
        client.ehlo()
        if security == 'starttls':
            if not client.has_extn('starttls'):
                raise _fault('The SMTP server does not offer STARTTLS', 'EMAIL_SEND', 'STARTTLS_UNAVAILABLE')
            client.starttls(context=_tls_context(settings))
            client.ehlo()
        if username:
            try:
                client.login(username, password)
            except smtplib.SMTPAuthenticationError as error:
                raise _fault('The SMTP server rejected the credentials', 'EMAIL_AUTHENTICATION',
                             str(error.smtp_code), cause=error) from None
            except smtplib.SMTPNotSupportedError as error:
                raise _fault('The SMTP server does not support authentication on this connection',
                             'EMAIL_AUTHENTICATION', 'AUTH_UNSUPPORTED', cause=error) from None
        try:
            refused = client.send_message(message, envelope_from, recipients)
        except smtplib.SMTPRecipientsRefused as error:
            rejected = _rejections(error.recipients)
            raise _fault('The SMTP server rejected every recipient', 'EMAIL_SEND', 'RECIPIENTS_REFUSED',
                         {'rejected': rejected}, cause=error) from None
        except smtplib.SMTPNotSupportedError as error:
            raise _fault('The SMTP server does not support internationalized addresses', 'EMAIL_SEND',
                         'SMTPUTF8_UNSUPPORTED', cause=error) from None
        rejected = _rejections(refused or {})
        refused_addresses = {item['address'] for item in rejected}
        return {'messageId': message['Message-ID'], 'accepted': [item for item in recipients if item not in refused_addresses],
                'rejected': rejected, 'recipientCount': len(recipients), 'sizeBytes': len(wire)}
    except RuntimeFault:
        raise
    except smtplib.SMTPSenderRefused as error:
        raise _fault('The SMTP server rejected the sender', 'EMAIL_SEND', str(error.smtp_code), cause=error) from None
    except smtplib.SMTPResponseException as error:
        raise _fault(f'The SMTP server returned {error.smtp_code}', 'EMAIL_SEND', str(error.smtp_code), cause=error) from None
    except smtplib.SMTPServerDisconnected as error:
        # smtplib reports read timeouts and resets as a disconnect; keep the real cause.
        if isinstance(error.__context__, (OSError, ssl.SSLError)):
            raise _transport_fault(error.__context__, 'EMAIL_SEND') from None
        raise _fault('The SMTP server closed the connection', 'EMAIL_SEND', 'DISCONNECTED', cause=error) from None
    except smtplib.SMTPException as error:
        raise _fault(f'SMTP delivery failed: {type(error).__name__}', 'EMAIL_SEND', 'SMTP', cause=error) from None
    except (OSError, ssl.SSLError) as error:
        raise _transport_fault(error, 'EMAIL_SEND') from None
    finally:
        if client is not None:
            try:
                client.quit()
            except (smtplib.SMTPException, OSError):
                client.close()


def _rejections(refused):
    result = []
    for address, response in refused.items():
        code, text = (response if isinstance(response, tuple) and len(response) == 2 else (0, response))
        text = decode_received(text) if isinstance(text, bytes) else str(text)
        result.append({'address': address, 'code': code, 'message': text})
    return result


# -------------------------------------------------------------------- parse

def _address_list(header):
    if header is None:
        return []
    try:
        return [{'name': item.display_name, 'address': item.addr_spec} for item in header.addresses]
    except (AttributeError, ValueError, TypeError, IndexError):
        return [{'name': name, 'address': address} for name, address in getaddresses([str(header)]) if address]


def _header_text(message, name):
    try:
        value = message[name]
    except (ValueError, TypeError, IndexError, AttributeError):
        values = [value for key, value in message.raw_items() if key.lower() == name.lower()]
        return str(values[0]) if values else None
    return None if value is None else str(value)


def _content(part):
    try:
        if part.get_content_maintype() == 'text':
            # get_content would replace every byte that the declared (or absent) character set does not have.
            return decode_received(part.get_payload(decode=True) or b'', part.get_param('charset'))
        content = part.get_content()
    except (LookupError, ValueError, AssertionError, KeyError):
        raw = part.get_payload(decode=True) or b''
        content = decode_received(raw)
    return content if isinstance(content, str) else decode_received(content)


def _leaves(message, limit):
    """Yield leaf parts; an attached message/rfc822 is a single leaf."""
    stack, count = [message], 0
    while stack:
        part = stack.pop(0)
        count += 1
        if count > limit:
            raise _invalid('The message has too many MIME parts', 'TOO_MANY_PARTS')
        if part.get_content_type() == 'message/rfc822' and part is not message:
            yield part
        elif part.is_multipart():
            payload = part.get_payload()
            stack[0:0] = payload if isinstance(payload, list) else []
        else:
            yield part


_SURROGATE_ESCAPE = re.compile('[\udc80-\udcff]')


def _readable(value):
    """Turn undecoded 8-bit header bytes (surrogate escapes) back into text.

    ``email.policy.default`` keeps raw UTF-8/Latin-1 header bytes, such as an
    RFC 6532 display name, as lone surrogates that cannot be serialized.
    """
    if isinstance(value, str):
        if not _SURROGATE_ESCAPE.search(value):
            return value
        data = value.encode('utf-8', 'surrogateescape')
        try:
            return data.decode('utf-8')
        except UnicodeDecodeError:
            return decode_received(data, 'utf-8')
    if isinstance(value, dict):
        return {key: _readable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_readable(item) for item in value]
    return value


def _part_value(part, reader, default=None):
    # Malformed MIME parameters (bad RFC 2231 charsets, NUL bytes) make the
    # standard library raise; one bad part must not fail the whole message.
    try:
        return reader(part)
    except (ValueError, LookupError, TypeError, IndexError, AttributeError, AssertionError):
        return default


def parse_message(raw, cfg=None):
    try:
        return _readable(_parse_message(raw, cfg))
    except RuntimeFault:
        raise
    except (ValueError, LookupError, TypeError, IndexError, AttributeError, AssertionError, RecursionError) as error:
        raise _fault(f'The message MIME structure could not be parsed: {error}', 'VALIDATION', 'MALFORMED_MESSAGE',
                     cause=type(error).__name__) from None


def _parse_message(raw, cfg=None):
    cfg = cfg or {}
    if isinstance(raw, str):
        raw = raw.encode('utf-8', 'surrogateescape')
    # A byte order mark from a text editor precedes the first header line.
    raw = raw.removeprefix(b'\xef\xbb\xbf')
    maximum = _integer(cfg, 'maxMessageBytes', 25 * MiB, 1, 200 * MiB)
    if len(raw) > maximum:
        raise _invalid('The message exceeds the configured size limit', 'MESSAGE_TOO_LARGE')
    if not raw.strip():
        raise _invalid('The message is empty', 'EMPTY_MESSAGE')
    attachment_limit = _integer(cfg, 'maxAttachmentBytes', 10 * MiB, 0, 200 * MiB)
    include = _flag(cfg.get('includeAttachmentContent'), True)
    message = email.message_from_bytes(raw, policy=email.policy.default)
    if not message.keys():
        raise _invalid('The content is not an RFC 5322 message', 'NOT_A_MESSAGE')
    text_part = html_part = None
    try:
        text_part = message.get_body(('plain',))
        html_part = message.get_body(('html',))
    except (KeyError, ValueError, AttributeError):
        pass
    headers = {}
    for name, value in message.raw_items():
        try:
            decoded = str(message.policy.header_factory(name, value))
        except (ValueError, TypeError, IndexError, AttributeError):
            decoded = str(value)
        decoded = decoded.replace('\r', '').replace('\n', '')
        if name in headers:
            headers[name] = [*headers[name], decoded] if isinstance(headers[name], list) else [headers[name], decoded]
        else:
            headers[name] = decoded
    attachments = []
    for part in _leaves(message, _integer(cfg, 'maxParts', 500, 1, 10000)):
        if part is text_part or part is html_part:
            continue
        filename = _part_value(part, lambda item: item.get_filename())
        disposition = _part_value(part, lambda item: item.get_content_disposition())
        if part.get_content_type() == 'message/rfc822':
            inner = part.get_payload()
            inner = inner[0] if isinstance(inner, list) and inner else inner
            # utf8=True keeps raw 8-bit header bytes instead of re-encoding them as unknown-8bit.
            data = inner.as_bytes(policy=inner.policy.clone(utf8=True)) if inner else b''
        else:
            if disposition is None and part.get_content_maintype() == 'text' and not filename:
                continue  # An extra unnamed text alternative is body content, not an attachment.
            data = part.get_payload(decode=True) or b''
        entry = {'name': filename or '', 'contentType': part.get_content_type(), 'size': len(data),
                 'disposition': disposition or 'attachment',
                 'contentId': (_part_value(part, lambda item: str(item.get('Content-ID') or '')) or '').strip('<> ') or None}
        if not include:
            entry['omitted'] = True
        elif len(data) > attachment_limit:
            entry['omitted'] = True
            entry['reason'] = 'size limit'
        else:
            entry['contentBase64'] = base64.b64encode(data).decode('ascii')
        attachments.append(entry)
    when = None
    try:
        date_header = message['Date']
        when = date_header.datetime.isoformat() if date_header is not None and date_header.datetime else None
    except (ValueError, TypeError, AttributeError, IndexError):
        pass
    senders = _address_list(_safe(message, 'From'))
    return {
        'messageId': (_header_text(message, 'Message-ID') or '').strip() or None,
        'subject': _header_text(message, 'Subject') or '',
        'from': senders[0] if senders else None,
        'to': _address_list(_safe(message, 'To')), 'cc': _address_list(_safe(message, 'Cc')),
        'replyTo': _address_list(_safe(message, 'Reply-To')),
        'date': when, 'inReplyTo': (_header_text(message, 'In-Reply-To') or '').strip() or None,
        'references': (_header_text(message, 'References') or '').split(),
        'headers': headers,
        'text': _content(text_part) if text_part is not None else '',
        'html': _content(html_part) if html_part is not None else '',
        'attachments': attachments, 'attachmentCount': len(attachments), 'sizeBytes': len(raw),
    }


def _safe(message, name):
    try:
        return message[name]
    except (ValueError, TypeError, IndexError, AttributeError):
        values = [value for key, value in message.raw_items() if key.lower() == name.lower()]
        return values[0] if values else None


def parse(cfg, payload):
    encoded = cfg.get('contentBase64')
    if isinstance(payload, dict) and encoded in (None, ''):
        # Read File / HTTP outputs carry the .eml text; a parsed message/rfc822
        # attachment carries its bytes as contentBase64.
        text = next((payload[key] for key in ('content', 'raw', 'body')
                     if isinstance(payload.get(key), (str, bytes, bytearray))), None)
        if text is not None:
            payload = text
        elif isinstance(payload.get('contentBase64'), str):
            encoded = payload['contentBase64']
    if encoded not in (None, ''):
        if not isinstance(encoded, str):
            raise _invalid('contentBase64 must be Base64 text')
        try:
            raw = base64.b64decode(''.join(encoded.split()), validate=True)
        except (binascii.Error, ValueError):
            raise _invalid('contentBase64 is not valid Base64', 'INVALID_BASE64') from None
    elif isinstance(payload, (bytes, bytearray, memoryview)):
        raw = bytes(payload)
    elif isinstance(payload, str):
        raw = payload
    else:
        raise _invalid('Map the .eml text to payload or its bytes to contentBase64', 'MISSING_MESSAGE')
    return parse_message(raw, cfg)


# ------------------------------------------------------------------ receive

def _quote(value, label):
    """IMAP quoted string; returns (token, literal bytes or None)."""
    text = _text(value, label)
    if not text.isascii():
        return None, text.encode('utf-8')
    return '"' + text.replace('\\', '\\\\').replace('"', '\\"') + '"', None


def _mailbox_name(value):
    """RFC 3501 modified UTF-7 for non-ASCII mailbox names, then quoted."""
    text = _text(value or 'INBOX', 'Mailbox').strip()
    if not text:
        raise _invalid('Mailbox is required')
    encoded, pending = [], []

    def flush():
        if pending:
            chunk = base64.b64encode(''.join(pending).encode('utf-16-be')).decode('ascii').rstrip('=').replace('/', ',')
            encoded.append('&' + chunk + '-')
            pending.clear()
    for character in text:
        if 0x20 <= ord(character) <= 0x7e:
            flush()
            encoded.append('&-' if character == '&' else character)
        else:
            pending.append(character)
    flush()
    return '"' + ''.join(encoded).replace('\\', '\\\\').replace('"', '\\"') + '"'


def _criteria(cfg):
    tokens, literal = [], None
    if _flag(cfg.get('unseenOnly'), True):
        tokens.append('UNSEEN')
    since = cfg.get('since')
    if since not in (None, ''):
        try:
            day = since if isinstance(since, date) else date.fromisoformat(str(since).strip()[:10])
        except ValueError:
            raise _invalid('since must be a date such as 2026-01-31', 'INVALID_DATE') from None
        tokens += ['SINCE', f'{day.day:02d}-{_IMAP_MONTHS[day.month - 1]}-{day.year}']
    for key, keyword in (('fromFilter', 'FROM'), ('subjectFilter', 'SUBJECT')):
        if cfg.get(key) in (None, ''):
            continue
        token, raw = _quote(cfg[key], key)
        if raw is None:
            tokens += [keyword, token]
        elif literal is not None:
            raise _invalid('Only one non-ASCII search value is supported per receive', 'SEARCH_CHARSET')
        else:
            literal = (keyword, raw)
    if literal is not None:
        tokens = ['CHARSET', 'UTF-8', *tokens, literal[0]]
    return tokens or ['ALL'], literal[1] if literal else None


def _ok(response, action, code):
    status, data = response
    if status != 'OK':
        detail = b' '.join(item for item in data if isinstance(item, bytes)).decode('utf-8', 'replace')[:300]
        raise _fault(f'IMAP {action} failed: {detail}'.strip(), 'EMAIL_RECEIVE', code)
    return data


def _fetch_bytes(data):
    for item in data or ():
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray)):
            return bytes(item[1])
    return None


def _capabilities(client):
    return {str(item).upper() for item in getattr(client, 'capabilities', ()) or ()}


def receive(cfg, resource_type, connection, stopping=None):
    settings = _settings(resource_type, connection, IMAP_RESOURCE, cfg)
    security = _security(settings, ('ssl', 'starttls'), 'ssl')
    port = _integer(settings, 'port', 993 if security == 'ssl' else 143, 1, 65535)
    timeout = _integer(settings, 'timeoutSeconds', 30, 1, 600)
    limit = _integer(cfg, 'maxMessages', 10, 1, 500)
    maximum = _integer(cfg, 'maxMessageBytes', 25 * MiB, 1024, 200 * MiB)
    action = str(cfg.get('postAction') or 'mark_seen').strip().lower()
    if action not in ('none', 'mark_seen', 'move', 'delete'):
        raise _invalid('postAction must be none, mark_seen, move or delete')
    target = _mailbox_name(cfg.get('moveToMailbox')) if action == 'move' else None
    if action == 'move' and not str(cfg.get('moveToMailbox') or '').strip():
        raise _invalid('Move requires a destination mailbox', 'MOVE_TARGET')
    mailbox = _mailbox_name(cfg.get('mailbox'))
    criteria, literal = _criteria(cfg)
    client = None
    try:
        if security == 'ssl':
            client = imaplib.IMAP4_SSL(settings['host'], port, ssl_context=_tls_context(settings), timeout=timeout)
        else:
            client = imaplib.IMAP4(settings['host'], port, timeout=timeout)
            client.starttls(ssl_context=_tls_context(settings))
        try:
            client.login(str(settings.get('username') or ''), str(settings.get('password') or ''))
        except imaplib.IMAP4.error as error:
            if isinstance(error, imaplib.IMAP4.abort):
                raise
            raise _fault('The IMAP server rejected the credentials', 'EMAIL_AUTHENTICATION', 'LOGIN', cause=error) from None
        _ok(client.select(mailbox, readonly=action == 'none'), 'mailbox selection', 'MAILBOX')
        if literal is not None:
            client.literal = literal
        found = _ok(client.uid('SEARCH', *criteria), 'search', 'SEARCH')
        uids = [item for item in b' '.join(part for part in found if isinstance(part, bytes)).split() if item.isdigit()]
        uids = sorted(uids, key=int)
        available = len(uids)
        messages, skipped = [], []
        capabilities = _capabilities(client)
        # Messages that cannot be received stay in the mailbox. They must not use up
        # the limit, or the same few would hide every later message for good.
        for uid in uids:
            if len(messages) >= limit or len(skipped) >= 1000:
                break
            text_uid = uid.decode('ascii')
            size_data = _ok(client.uid('FETCH', text_uid, '(RFC822.SIZE)'), 'size fetch', 'FETCH')
            size_text = b' '.join(part if isinstance(part, bytes) else part[0] for part in size_data if part)
            match = re.search(rb'RFC822\.SIZE (\d+)', size_text)
            size = int(match[1]) if match else None
            if size is not None and size > maximum:
                skipped.append({'uid': text_uid, 'sizeBytes': size, 'reason': 'size limit'})
                continue
            raw = _fetch_bytes(_ok(client.uid('FETCH', text_uid, '(BODY.PEEK[])'), 'message fetch', 'FETCH'))
            if raw is None:
                skipped.append({'uid': text_uid, 'sizeBytes': size, 'reason': 'not found'})
                continue
            if len(raw) > maximum:
                skipped.append({'uid': text_uid, 'sizeBytes': len(raw), 'reason': 'size limit'})
                continue
            try:
                parsed = parse_message(raw, {**cfg, 'maxMessageBytes': maximum})
            except RuntimeFault as error:
                if error.code not in ('MALFORMED_MESSAGE', 'NOT_A_MESSAGE', 'EMPTY_MESSAGE', 'TOO_MANY_PARTS'):
                    raise
                skipped.append({'uid': text_uid, 'sizeBytes': len(raw), 'reason': str(error)})
                continue
            parsed['uid'] = text_uid
            messages.append(parsed)
        # Only now change the mailbox: a failure above leaves every message there.
        for index, parsed in enumerate(messages):
            if stopping is not None and stopping.is_set():
                # The job was stopped and nobody gets these messages: they stay as they are for the next receive.
                raise _fault('The job was stopped while it received email', 'EMAIL_RECEIVE', 'STOPPED')
            try:
                parsed['postAction'] = _apply(client, parsed['uid'], action, target, capabilities)
            except (RuntimeFault, imaplib.IMAP4.error, OSError):
                if not index:
                    raise
                # Return what is already marked, moved or deleted; the rest is received next time.
                del messages[index:]
                break
        return {'mailbox': str(cfg.get('mailbox') or 'INBOX'), 'count': len(messages), 'available': available,
                'messages': messages, 'skipped': skipped}
    except RuntimeFault:
        raise
    except imaplib.IMAP4.error as error:
        raise _fault(f'The IMAP server failed the request: {type(error).__name__}', 'EMAIL_RECEIVE', 'IMAP', cause=error) from None
    except (OSError, ssl.SSLError) as error:
        raise _transport_fault(error, 'EMAIL_RECEIVE') from None
    finally:
        if client is not None:
            try:
                client.logout()
            except (imaplib.IMAP4.error, OSError):
                pass


def _apply(client, uid, action, target, capabilities):
    if action == 'none':
        return 'none'
    if action == 'mark_seen':
        _ok(client.uid('STORE', uid, '+FLAGS', '(\\Seen)'), 'mark seen', 'STORE')
        return 'marked_seen'
    if action == 'move' and 'MOVE' in capabilities:
        _ok(client.uid('MOVE', uid, target), 'move', 'MOVE')
        return 'moved'
    if action == 'move':
        _ok(client.uid('COPY', uid, target), 'copy', 'MOVE')
    _ok(client.uid('STORE', uid, '+FLAGS', '(\\Deleted)'), 'delete flag', 'STORE')
    if 'UIDPLUS' in capabilities:
        _ok(client.uid('EXPUNGE', uid), 'expunge', 'EXPUNGE')
        return 'moved' if action == 'move' else 'deleted'
    # Plain EXPUNGE would also remove other clients' \Deleted messages.
    return 'moved_flagged_deleted' if action == 'move' else 'flagged_deleted'


def check_connection(resource_type, connection):
    """Connect, negotiate TLS and authenticate without sending or reading mail."""
    try:
        if resource_type == SMTP_RESOURCE:
            settings = _settings(resource_type, connection, SMTP_RESOURCE, {})
            security = _security(settings, ('starttls', 'ssl', 'none'), 'starttls')
            port = _integer(settings, 'port', {'ssl': 465, 'starttls': 587, 'none': 25}[security], 1, 65535)
            timeout = _integer(settings, 'timeoutSeconds', 30, 1, 600)
            local_name = str(settings.get('localHostname') or socket.gethostname() or 'localhost')
            client = (smtplib.SMTP_SSL(settings['host'], port, local_hostname=local_name, timeout=timeout, context=_tls_context(settings))
                      if security == 'ssl' else smtplib.SMTP(settings['host'], port, local_hostname=local_name, timeout=timeout))
            try:
                client.ehlo()
                if security == 'starttls':
                    if not client.has_extn('starttls'):
                        return {'ok': False, 'message': 'The SMTP server does not offer STARTTLS'}
                    client.starttls(context=_tls_context(settings))
                    client.ehlo()
                if settings.get('username'):
                    if security == 'none':
                        return {'ok': False, 'message': 'Credentials require SMTPS or STARTTLS'}
                    client.login(str(settings['username']), str(settings.get('password') or ''))
            finally:
                try:
                    client.quit()
                except (smtplib.SMTPException, OSError):
                    client.close()
            return {'ok': True, 'message': f'SMTP connection to {settings["host"]}:{port} succeeded'}
        settings = _settings(resource_type, connection, IMAP_RESOURCE, {})
        security = _security(settings, ('ssl', 'starttls'), 'ssl')
        port = _integer(settings, 'port', 993 if security == 'ssl' else 143, 1, 65535)
        timeout = _integer(settings, 'timeoutSeconds', 30, 1, 600)
        if security == 'ssl':
            client = imaplib.IMAP4_SSL(settings['host'], port, ssl_context=_tls_context(settings), timeout=timeout)
        else:
            client = imaplib.IMAP4(settings['host'], port, timeout=timeout)
            client.starttls(ssl_context=_tls_context(settings))
        try:
            client.login(str(settings.get('username') or ''), str(settings.get('password') or ''))
        finally:
            try:
                client.logout()
            except (imaplib.IMAP4.error, OSError):
                pass
        return {'ok': True, 'message': f'IMAP connection to {settings["host"]}:{port} succeeded'}
    except RuntimeFault as error:
        return {'ok': False, 'message': str(error)}
    except smtplib.SMTPAuthenticationError:
        return {'ok': False, 'message': 'The SMTP server rejected the credentials'}
    except imaplib.IMAP4.error:
        return {'ok': False, 'message': 'The IMAP server rejected the login'}
    except (OSError, ssl.SSLError, smtplib.SMTPException) as error:
        return {'ok': False, 'message': str(_transport_fault(error, 'EMAIL_SEND'))}


def execute(operation, cfg, payload, resource_type=None, connection=None, stopping=None):
    if operation == 'email_send':
        return send(cfg, resource_type, connection)
    if operation == 'email_receive':
        return receive(cfg, resource_type, connection, stopping)
    if operation == 'email_parse':
        return parse(cfg, payload)
    raise _invalid(f'Unsupported email operation {operation}')
