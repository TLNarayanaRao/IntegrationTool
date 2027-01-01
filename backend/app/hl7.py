"""HL7 v2 parse, render and acknowledgement, plus an MLLP client.

Standard library only. Parsing reads the separators from MSH-1/MSH-2, accepts
CR, LF or CRLF segment terminators, strips MLLP framing and a BOM, and decodes
field values into strings, component lists, subcomponent lists and
``{"repetitions": [...]}`` with HL7 escape sequences resolved. Rendering is the
inverse and escapes reserved characters. ``hl7_ack`` builds an original-mode
(AA/AE/AR) or enhanced-mode (CA/CE/CR) ACK. ``mllp_send`` frames a message
with <VT> ... <FS><CR>, sends it over TCP (optionally TLS) and reads one framed
response.
"""
from __future__ import annotations

import re
import socket
import ssl
import time
import uuid
from datetime import datetime

from .faults import RuntimeFault

OPERATIONS = frozenset({'hl7_parse', 'hl7_render', 'hl7_ack', 'mllp_send'})

MAX_BYTES = 20 * 1024 * 1024
MAX_SEGMENTS = 200000
MLLP_START = b'\x0b'
MLLP_END = b'\x1c\r'
ACCEPT_CODES = frozenset({'AA', 'CA'})
REJECT_CODES = frozenset({'AE', 'AR', 'CE', 'CR'})
ACK_CODES = ACCEPT_CODES | REJECT_CODES
DEFAULT_SEPARATORS = {'field': '|', 'component': '^', 'repetition': '~', 'escape': '\\', 'subcomponent': '&'}
_SEGMENT_ID = re.compile(r'[A-Z0-9]{3}')
_SEGMENT_BREAK = re.compile(r'\r\n|\r|\n')
_HEX = re.compile(r'(?:[0-9A-Fa-f]{2})+')
# HL7 table 0357 message error condition codes.
ERROR_CODES = {
    '0': 'Message accepted', '100': 'Segment sequence error', '101': 'Required field missing',
    '102': 'Data type error', '103': 'Table value not found', '104': 'Value too long',
    '200': 'Unsupported message type', '201': 'Unsupported event code', '202': 'Unsupported processing id',
    '203': 'Unsupported version id', '204': 'Unknown key identifier', '205': 'Duplicate key identifier',
    '206': 'Application record locked', '207': 'Application internal error',
}

# HL7 table 0211: the character set a message declares in MSH-18.
CHARSETS = {'ASCII': 'ascii', 'UNICODE': 'utf-8', 'UNICODE UTF-8': 'utf-8', 'UTF-8': 'utf-8',
            **{f'8859/{part}': f'iso8859-{part}' for part in (1, 2, 3, 4, 5, 6, 7, 8, 9, 15)}}


class HL7Fault(RuntimeFault):
    def __init__(self, message, *, fault_type='HL7_PARSE', details=None, cause=None):
        super().__init__(message, fault_type=fault_type, code=fault_type, details=details, cause=cause)


def execute(operation: str, cfg: dict, payload=None):
    cfg = cfg or {}
    if operation == 'hl7_parse':
        return parse(_message(cfg, payload, 'hl7Message'), decode=_bool(cfg.get('hl7DecodeValues'), True))
    if operation == 'hl7_render':
        return render_config(cfg, payload)
    if operation == 'hl7_ack':
        return ack(cfg, payload)
    if operation == 'mllp_send':
        return mllp_send(cfg, payload)
    raise HL7Fault(f'Unsupported HL7 operation {operation!r}', fault_type='HL7_CONFIGURATION')


# ---------------------------------------------------------------- helpers

def _bool(value, default):
    if value is None or value == '':
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ('true', 'yes', '1', 'on'):
        return True
    if text in ('false', 'no', '0', 'off'):
        return False
    return default


def _number(value, default, label, fault_type, minimum=None, maximum=None, kind=float):
    if value is None or value == '':
        return default
    try:
        number = kind(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else kind(str(value).strip())
    except (TypeError, ValueError):
        raise HL7Fault(f'{label} must be a number, got {str(value)[:40]!r}', fault_type=fault_type) from None
    if (minimum is not None and number < minimum) or (maximum is not None and number > maximum):
        raise HL7Fault(f'{label} must be between {minimum} and {maximum}', fault_type=fault_type)
    return number


def _declared_charset(header):
    """Python codec of MSH-18, or None when it is blank or not a known name."""
    header = _SEGMENT_BREAK.split(header.lstrip('\ufeff\x0b \t\r\n'), maxsplit=1)[0]
    if not header.startswith('MSH') or len(header) < 5:
        return None
    fields = header.split(header[3])
    name = re.split(r'[~^]', fields[17])[0] if len(fields) > 17 else ''
    return CHARSETS.get(name.strip().upper().replace('ISO-8859-', '8859/').replace('ISO ', ''))


def _decode(data):
    """Message bytes as text: by MSH-18, else UTF-8, else Latin-1."""
    for codec in (_declared_charset(data[:4096].decode('latin-1')), 'utf-8'):
        try:
            if codec:
                return data.decode(codec)
        except UnicodeDecodeError:
            pass
    return data.decode('latin-1')


def _to_text(value, fault_type='HL7_PARSE'):
    if isinstance(value, dict):
        value = value.get('message', value.get('hl7Message'))
    if isinstance(value, (bytes, bytearray, memoryview)):
        data = bytes(value)
        if len(data) > MAX_BYTES:
            raise HL7Fault(f'HL7 message exceeds the {MAX_BYTES // (1024 * 1024)} MB limit', fault_type=fault_type)
        if data.startswith(b'\xef\xbb\xbf'):
            data = data[3:]
        return _decode(data)
    if value is None:
        return ''
    if not isinstance(value, str):
        raise HL7Fault(f'HL7 message must be text, got {type(value).__name__}', fault_type=fault_type)
    if len(value) > MAX_BYTES:
        raise HL7Fault(f'HL7 message exceeds the {MAX_BYTES // (1024 * 1024)} MB limit', fault_type=fault_type)
    return value


def _message(cfg, payload, key, fault_type='HL7_PARSE'):
    value = cfg.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        value = payload
    return _to_text(value, fault_type)


def _strip_framing(text):
    text = text.lstrip('\ufeff')
    stripped = text.strip(' \t\r\n')
    if stripped.startswith('\x0b'):
        stripped = stripped[1:]
        end = stripped.rfind('\x1c')
        if end >= 0:
            stripped = stripped[:end]
    return stripped.lstrip('\ufeff')


# ---------------------------------------------------------------- escapes

def _unescape(value, sep):
    escape = sep['escape']
    if not escape or escape not in value:
        return value
    out, index, length = [], 0, len(value)
    while index < length:
        char = value[index]
        if char != escape:
            out.append(char)
            index += 1
            continue
        end = value.find(escape, index + 1)
        if end < 0:
            out.append(value[index:])
            break
        token = value[index + 1:end]
        replacement = _escape_token(token, sep)
        if replacement is None:
            out.append(value[index:end + 1])
        else:
            out.append(replacement)
        index = end + 1
    return ''.join(out)


def _escape_token(token, sep):
    simple = {'F': sep['field'], 'S': sep['component'], 'T': sep['subcomponent'],
              'R': sep['repetition'], 'E': sep['escape']}
    if token in simple:
        return simple[token]
    if token.lower() == '.br':
        return '\n'
    if token[:1] in ('X', 'x') and _HEX.fullmatch(token[1:]):
        data = bytes.fromhex(token[1:])
        try:
            return data.decode('utf-8')
        except UnicodeDecodeError:
            return data.decode('latin-1')
    return None  # \H\, \N\, \Cxxyy\, \.sp\ and others are kept verbatim


def _escape(value, sep):
    escape = sep['escape']
    table = {escape: f'{escape}E{escape}', sep['field']: f'{escape}F{escape}',
             sep['component']: f'{escape}S{escape}', sep['subcomponent']: f'{escape}T{escape}',
             sep['repetition']: f'{escape}R{escape}', '\n': f'{escape}.br{escape}', '\r': f'{escape}X0D{escape}'}
    if not any(char in value for char in table):
        return value
    return ''.join(table.get(char, char) for char in value)


# ---------------------------------------------------------------- parse

def _separators(line, number=1):
    if len(line) < 8 or not line.startswith('MSH'):
        raise HL7Fault(f'Segment {number}: message must start with an MSH segment', fault_type='HL7_PARSE')
    field = line[3]
    end = line.find(field, 4)
    encoding = line[4:] if end < 0 else line[4:end]
    if len(encoding) not in (4, 5):
        raise HL7Fault(f'Segment {number} MSH-2: encoding characters must be 4 or 5 characters, got {encoding[:10]!r}',
                       fault_type='HL7_PARSE')
    marks = [field, *encoding]
    if len(set(marks)) != len(marks) or any(char.isalnum() or char in '\r\n \t' for char in marks):
        raise HL7Fault(f'Segment {number} MSH-1/MSH-2: separators must be distinct non-alphanumeric characters',
                       fault_type='HL7_PARSE')
    sep = {'field': field, 'component': encoding[0], 'repetition': encoding[1],
           'escape': encoding[2], 'subcomponent': encoding[3]}
    if len(encoding) == 5:
        sep['truncation'] = encoding[4]
    return sep


def _decode_component(text, sep):
    if sep['subcomponent'] in text:
        return [_unescape(part, sep) for part in text.split(sep['subcomponent'])]
    return _unescape(text, sep)


def _decode_repetition(text, sep):
    if sep['component'] in text:
        return [_decode_component(part, sep) for part in text.split(sep['component'])]
    return _decode_component(text, sep)


def decode_field(raw, sep):
    if sep['repetition'] in raw:
        return {'repetitions': [_decode_repetition(part, sep) for part in raw.split(sep['repetition'])]}
    return _decode_repetition(raw, sep)


def _raw_segments(text):
    if not text or not text.strip():
        raise HL7Fault('HL7 message is empty', fault_type='HL7_PARSE')
    lines = [line for line in _SEGMENT_BREAK.split(text) if line.strip()]
    if len(lines) > MAX_SEGMENTS:
        raise HL7Fault(f'HL7 message has more than {MAX_SEGMENTS} segments', fault_type='HL7_PARSE')
    return lines


def _split_segment(line, number, sep):
    segment_id = line[:3]
    if not _SEGMENT_ID.fullmatch(segment_id):
        raise HL7Fault(f'Segment {number}: invalid segment id {line[:10]!r}', fault_type='HL7_PARSE')
    if len(line) > 3 and line[3] != sep['field']:
        raise HL7Fault(f'Segment {number} {segment_id}: expected field separator {sep["field"]!r} after the segment id',
                       fault_type='HL7_PARSE')
    if segment_id == 'MSH':
        # MSH-1 is the field separator itself, so MSH numbering matches the standard.
        return segment_id, [sep['field'], *line.split(sep['field'])[1:]]
    return segment_id, (line.split(sep['field'])[1:] if len(line) > 3 else [])


def _first(raw, sep, component=1):
    first = raw.split(sep['repetition'])[0]
    parts = first.split(sep['component'])
    if component > len(parts):
        return ''
    return _unescape(parts[component - 1].split(sep['subcomponent'])[0], sep)


def parse(message, decode=True):
    text = _strip_framing(_to_text(message))
    lines = _raw_segments(text)
    sep = _separators(lines[0].lstrip(), 1)
    lines[0] = lines[0].lstrip()
    segments, values, raw_rows, seen = [], {}, [], set()
    for number, line in enumerate(lines, 1):
        segment_id, fields = _split_segment(line, number, sep)
        raw_rows.append((segment_id, fields))
        is_msh = segment_id == 'MSH'
        decoded = []
        for index, raw in enumerate(fields):
            if is_msh and index < 2 or not decode:
                decoded.append(raw)
            else:
                decoded.append(decode_field(raw, sep))
        segments.append({'id': segment_id, 'fields': decoded})
        if segment_id not in seen:
            seen.add(segment_id)
            _collect_values(values, segment_id, fields, sep)
    msh = raw_rows[0][1]

    def field(position, component=1):
        return _first(msh[position - 1], sep, component) if len(msh) >= position else ''

    return {
        'messageType': field(9, 1), 'triggerEvent': field(9, 2), 'messageStructure': field(9, 3),
        'controlId': field(10), 'processingId': field(11), 'version': field(12),
        'sendingApplication': field(3), 'sendingFacility': field(4),
        'receivingApplication': field(5), 'receivingFacility': field(6), 'timestamp': field(7),
        'separators': dict(sep), 'segmentCount': len(segments), 'segments': segments, 'values': values,
    }


def _collect_values(values, segment_id, fields, sep):
    """First occurrence wins: SEG-n (first component), SEG-n.c and SEG-n.c.s of the first repetition."""
    for index, raw in enumerate(fields, 1):
        key = f'{segment_id}-{index}'
        if segment_id == 'MSH' and index <= 2:
            values[key] = raw
            continue
        first = raw.split(sep['repetition'])[0]
        components = first.split(sep['component'])
        values[key] = _unescape(components[0].split(sep['subcomponent'])[0], sep)
        if len(components) > 1 or sep['subcomponent'] in first:
            for c_index, component in enumerate(components, 1):
                subs = component.split(sep['subcomponent'])
                values[f'{key}.{c_index}'] = _unescape(subs[0], sep)
                if len(subs) > 1:
                    for s_index, sub in enumerate(subs, 1):
                        values[f'{key}.{c_index}.{s_index}'] = _unescape(sub, sep)


# ---------------------------------------------------------------- render

def _render_separators(value, segments):
    sep = None
    if isinstance(value, dict) and value:
        sep = {**DEFAULT_SEPARATORS, **{k: v for k, v in value.items() if v not in (None, '')}}
    elif segments and isinstance(segments[0], dict) and segments[0].get('id') == 'MSH':
        fields = segments[0].get('fields') or []
        if len(fields) >= 2 and isinstance(fields[0], str) and isinstance(fields[1], str) and len(fields[0]) == 1:
            sep = {'field': fields[0]}
            encoding = fields[1]
            if len(encoding) in (4, 5):
                sep.update(component=encoding[0], repetition=encoding[1], escape=encoding[2], subcomponent=encoding[3])
                if len(encoding) == 5:
                    sep['truncation'] = encoding[4]
            else:
                sep = None
    sep = sep or dict(DEFAULT_SEPARATORS)
    marks = [sep[key] for key in ('field', 'component', 'repetition', 'escape', 'subcomponent')]
    if sep.get('truncation'):
        marks.append(sep['truncation'])
    if (any(not isinstance(mark, str) or len(mark) != 1 or mark.isalnum() or mark in '\r\n \t' for mark in marks)
            or len(set(marks)) != len(marks)):
        raise HL7Fault('hl7Separators must be distinct single non-alphanumeric characters', fault_type='HL7_RENDER')
    return sep


def _scalar(value, sep, escape, where):
    if value is None:
        return ''
    if isinstance(value, bool):
        value = 'Y' if value else 'N'
    elif isinstance(value, (int, float)):
        value = str(value)
    if not isinstance(value, str):
        raise HL7Fault(f'{where}: expected a text value, got {type(value).__name__}', fault_type='HL7_RENDER')
    return _escape(value, sep) if escape else value


def _encode_component(value, sep, escape, where):
    if isinstance(value, list):
        return sep['subcomponent'].join(_scalar(item, sep, escape, f'{where} subcomponent') for item in value)
    return _scalar(value, sep, escape, where)


def _encode_repetition(value, sep, escape, where):
    if isinstance(value, list):
        return sep['component'].join(_encode_component(item, sep, escape, f'{where}.{i}') for i, item in enumerate(value, 1))
    return _scalar(value, sep, escape, where)


def encode_field(value, sep, escape=True, where='field'):
    if isinstance(value, dict):
        repetitions = value.get('repetitions')
        if not isinstance(repetitions, list) or set(value) - {'repetitions'}:
            raise HL7Fault(f'{where}: an object field must be {{"repetitions": [...]}}', fault_type='HL7_RENDER')
        return sep['repetition'].join(_encode_repetition(item, sep, escape, where) for item in repetitions)
    return _encode_repetition(value, sep, escape, where)


def render(segments, separators=None, terminator='\r', escape=True):
    if isinstance(segments, dict):
        separators = separators or segments.get('separators')
        segments = segments.get('segments')
    if not isinstance(segments, list) or not segments:
        raise HL7Fault('hl7Segments must be a non-empty list of {id, fields} segments', fault_type='HL7_RENDER')
    if len(segments) > MAX_SEGMENTS:
        raise HL7Fault(f'HL7 message has more than {MAX_SEGMENTS} segments', fault_type='HL7_RENDER')
    if terminator not in ('\r', '\n', '\r\n'):
        raise HL7Fault('hl7Terminator must be \\r, \\n or \\r\\n', fault_type='HL7_RENDER')
    sep = _render_separators(separators, segments)
    encoding = sep['component'] + sep['repetition'] + sep['escape'] + sep['subcomponent'] + (sep.get('truncation') or '')
    lines, control_id, message_type = [], '', ''
    for number, segment in enumerate(segments, 1):
        if not isinstance(segment, dict):
            raise HL7Fault(f'Segment {number}: expected an object with id and fields', fault_type='HL7_RENDER')
        segment_id = segment.get('id')
        if not isinstance(segment_id, str) or not _SEGMENT_ID.fullmatch(segment_id):
            raise HL7Fault(f'Segment {number}: id must be 3 uppercase letters or digits, got {str(segment_id)[:10]!r}',
                           fault_type='HL7_RENDER')
        fields = segment.get('fields') or []
        if not isinstance(fields, list):
            raise HL7Fault(f'Segment {number} {segment_id}: fields must be a list', fault_type='HL7_RENDER')
        if number == 1 and segment_id != 'MSH':
            raise HL7Fault('Segment 1: an HL7 message must start with MSH', fault_type='HL7_RENDER')
        if segment_id == 'MSH':
            rest = [encode_field(value, sep, escape, f'Segment {number} MSH-{index}')
                    for index, value in enumerate(fields[2:], 3)]
            lines.append('MSH' + sep['field'] + encoding + ''.join(sep['field'] + item for item in rest))
            if number == 1:
                control_id = _value_text(fields[9] if len(fields) > 9 else '')
                message_type = _value_text(fields[8] if len(fields) > 8 else '')
        else:
            encoded = [encode_field(value, sep, escape, f'Segment {number} {segment_id}-{index}')
                       for index, value in enumerate(fields, 1)]
            lines.append(segment_id + ''.join(sep['field'] + item for item in encoded))
    message = terminator.join(lines) + terminator
    if len(message) > MAX_BYTES:
        raise HL7Fault(f'Rendered HL7 message exceeds the {MAX_BYTES // (1024 * 1024)} MB limit', fault_type='HL7_RENDER')
    return {'message': message, 'segmentCount': len(lines), 'controlId': control_id, 'messageType': message_type}


def _value_text(value):
    """First repetition, first component, first subcomponent of a decoded value; raw strings are cut at '^'."""
    while True:
        if isinstance(value, dict):
            value = (value.get('repetitions') or [''])[0]
        elif isinstance(value, list):
            value = value[0] if value else ''
        else:
            break
    text = '' if value is None else str(value)
    return re.split(r'[\^~&|]', text, maxsplit=1)[0]


def render_config(cfg, payload):
    segments = cfg.get('hl7Segments')
    separators = cfg.get('hl7Separators')
    if segments in (None, '', []):
        segments = payload
    if isinstance(segments, dict):
        separators = separators or segments.get('separators')
        segments = segments.get('segments')
    terminator = cfg.get('hl7Terminator') or '\r'
    terminator = {'CR': '\r', 'LF': '\n', 'CRLF': '\r\n', '\\r': '\r', '\\n': '\n', '\\r\\n': '\r\n'}.get(
        terminator, terminator)
    return render(segments, separators if isinstance(separators, dict) else None, terminator,
                  escape=_bool(cfg.get('hl7EscapeValues'), True))


# ---------------------------------------------------------------- ack

def _control_id():
    return 'ACK' + uuid.uuid4().hex[:17].upper()


def ack(cfg, payload):
    code = str(cfg.get('ackCode') or 'AA').strip().upper()
    if code not in ACK_CODES:
        raise HL7Fault(f'ackCode must be one of {", ".join(sorted(ACK_CODES))}, got {code[:10]!r}', fault_type='HL7_ACK')
    original = parse(_message(cfg, payload, 'hl7Message'), decode=False)
    sep = {k: v for k, v in original['separators'].items() if k != 'truncation'}
    msh = original['segments'][0]['fields']

    def raw(position):
        return msh[position - 1] if len(msh) >= position else ''

    control_id = str(cfg.get('ackControlId') or _control_id())
    version = cfg.get('ackVersion')
    version = _escape(str(version), sep) if version not in (None, '') else raw(12)
    trigger = original['triggerEvent']
    message_type = sep['component'].join(['ACK', _escape(trigger, sep), 'ACK']) if trigger else 'ACK'
    timestamp = datetime.now().astimezone().strftime('%Y%m%d%H%M%S%z')
    fs = sep['field']
    encoding = ''.join(original['separators'][k] for k in ('component', 'repetition', 'escape', 'subcomponent'))
    header = ['MSH', encoding, raw(5), raw(6), raw(3), raw(4), timestamp, '', message_type,
              _escape(control_id, sep), raw(11), version]
    if raw(18):  # the answer uses, and declares, the character set of the message
        header += ['', '', '', '', '', raw(18)]
    lines = [fs.join(header)]
    text = cfg.get('ackText')
    msa = ['MSA', code, raw(10)]
    if text not in (None, ''):
        msa.append(_escape(str(text), sep))
    lines.append(fs.join(msa))
    if code in REJECT_CODES:
        error_code = str(cfg.get('errorCode') or '207').strip()
        if not re.fullmatch(r'\d{1,5}', error_code):
            raise HL7Fault(f'errorCode must be an HL7 table 0357 numeric code, got {error_code[:10]!r}',
                           fault_type='HL7_ACK')
        location = ''
        segment = str(cfg.get('errorSegment') or '').strip().upper()
        if segment:
            if not _SEGMENT_ID.fullmatch(segment):
                raise HL7Fault(f'errorSegment must be a 3-character segment id, got {segment[:10]!r}', fault_type='HL7_ACK')
            location = segment + sep['component'] + '1'
            field = cfg.get('errorField')
            if field not in (None, ''):
                position = int(_number(field, 0, 'errorField', 'HL7_ACK', 1, 999, int))
                location += sep['component'] + str(position)
        description = _escape(ERROR_CODES.get(error_code, 'Application error'), sep)
        err = ['ERR', '', location, sep['component'].join([error_code, description, 'HL70357']), 'E']
        if text not in (None, ''):
            err += ['', '', '', _escape(str(text), sep)]
        lines.append(fs.join(err))
    message = '\r'.join(lines) + '\r'
    return {'message': message, 'ackCode': code, 'controlId': control_id,
            'acknowledgedControlId': original['controlId']}


# ---------------------------------------------------------------- MLLP

def _frame(text):
    body = _strip_framing(text)
    body = _SEGMENT_BREAK.sub('\r', body)
    if not body.endswith('\r'):
        body += '\r'
    try:
        # ASCII is a subset of UTF-8; senders that declare it and still use other letters mean UTF-8.
        codec = _declared_charset(body) or 'utf-8'
        data = body.encode('utf-8' if codec == 'ascii' else codec)
    except UnicodeEncodeError as exc:
        raise HL7Fault(f'The character {body[exc.start]!r} does not exist in the character set that MSH-18 declares. '
                       'Set MSH-18 to UNICODE UTF-8 or replace the character.', fault_type='MLLP_PROTOCOL') from None
    return MLLP_START + data + MLLP_END


def _read_frame(sock, deadline):
    buffer = bytearray()
    started = False
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise socket.timeout()
        sock.settimeout(remaining)
        chunk = sock.recv(65536)
        if not chunk:
            if started and buffer.endswith(b'\x1c'):
                return bytes(buffer[:-1])
            raise HL7Fault('MLLP connection closed before a complete framed response was received',
                           fault_type='MLLP_PROTOCOL')
        if not started:
            chunk = chunk.lstrip(b' \t\r\n')
            if not chunk:
                continue
            if chunk[:1] != MLLP_START:
                raise HL7Fault('MLLP response does not start with the <VT> (0x0B) start block',
                               fault_type='MLLP_PROTOCOL')
            started = True
            chunk = chunk[1:]
        buffer.extend(chunk)
        if len(buffer) > MAX_BYTES:
            raise HL7Fault(f'MLLP response exceeds the {MAX_BYTES // (1024 * 1024)} MB limit', fault_type='MLLP_PROTOCOL')
        end = buffer.find(b'\x1c')
        if end >= 0:
            if end + 1 < len(buffer):
                if buffer[end + 1:end + 2] != b'\r':
                    raise HL7Fault('MLLP end block <FS> is not followed by <CR>', fault_type='MLLP_PROTOCOL')
                return bytes(buffer[:end])
            # <FS> arrived without <CR> yet; read once more (EOF is accepted by the branch above).


def _ack_fields(text):
    try:
        parsed = parse(text, decode=False)
    except HL7Fault as exc:
        raise HL7Fault(f'MLLP response is not a valid HL7 message: {exc}', fault_type='MLLP_PROTOCOL') from None
    values = parsed['values']
    code = values.get('MSA-1') or None
    if code is None:
        raise HL7Fault('MLLP response has no acknowledgement (MSA-1), so the delivery is not confirmed',
                       fault_type='MLLP_PROTOCOL', details={'ack': text})
    message = values.get('MSA-3') or values.get('ERR-8') or values.get('ERR-3.2') or ''
    return code, values.get('MSA-2') or None, message


def mllp_send(cfg, payload):
    host = str(cfg.get('host') or '').strip()
    if not host:
        raise HL7Fault('MLLP host is required', fault_type='MLLP_CONNECTION')
    port = int(_number(cfg.get('port'), 0, 'port', 'MLLP_CONNECTION', 1, 65535, int))
    if not port:
        raise HL7Fault('MLLP Send needs a port, usually 2575', fault_type='MLLP_CONNECTION')
    timeout = _number(cfg.get('timeoutSeconds'), 30.0, 'timeoutSeconds', 'MLLP_CONNECTION', 0.01, 3600)
    use_tls = _bool(cfg.get('tls'), False)
    verify = _bool(cfg.get('tlsVerify'), True)
    wait = _bool(cfg.get('waitForAck'), True)
    text = _message(cfg, payload, 'message', 'MLLP_PROTOCOL')
    if not text.strip():
        raise HL7Fault('MLLP message is empty', fault_type='MLLP_PROTOCOL')
    frame = _frame(text)
    deadline = time.monotonic() + timeout
    details = {'host': host, 'port': port, 'tls': use_tls}
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except socket.timeout:
        raise HL7Fault(f'Timed out connecting to MLLP endpoint {host}:{port}', fault_type='MLLP_TIMEOUT',
                       details=details) from None
    except OSError as exc:
        raise HL7Fault(f'Cannot connect to MLLP endpoint {host}:{port}: {exc}', fault_type='MLLP_CONNECTION',
                       details=details) from None
    try:
        if use_tls:
            context = ssl.create_default_context()
            if not verify:
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
            try:
                sock = context.wrap_socket(sock, server_hostname=host)
            except socket.timeout:
                raise HL7Fault(f'TLS handshake with {host}:{port} timed out', fault_type='MLLP_TIMEOUT',
                               details=details) from None
            except (ssl.SSLError, OSError) as exc:
                raise HL7Fault(f'TLS handshake with {host}:{port} failed: {exc}', fault_type='MLLP_CONNECTION',
                               details=details) from None
        try:
            sock.settimeout(max(deadline - time.monotonic(), 0.001))
            sock.sendall(frame)
            if not wait:
                return {'bytesSent': len(frame), 'ack': None, 'ackCode': None, 'acknowledgedControlId': None}
            response = _read_frame(sock, deadline)
        except socket.timeout:
            raise HL7Fault(f'MLLP endpoint {host}:{port} did not respond within {timeout:g} seconds',
                           fault_type='MLLP_TIMEOUT', details=details) from None
        except HL7Fault:
            raise
        except OSError as exc:
            raise HL7Fault(f'MLLP connection to {host}:{port} failed: {exc}', fault_type='MLLP_CONNECTION',
                           details=details) from None
    finally:
        try:
            sock.close()
        except OSError:
            pass
    ack_text = _decode(response)
    code, acknowledged, message = _ack_fields(ack_text)
    result = {'bytesSent': len(frame), 'ack': ack_text, 'ackCode': code, 'acknowledgedControlId': acknowledged}
    if code and code.upper() in REJECT_CODES:
        raise HL7Fault(f'MLLP endpoint rejected the message with {code}' + (f': {message}' if message else ''),
                       fault_type='HL7_NACK',
                       details={'ackCode': code, 'text': message, 'acknowledgedControlId': acknowledged, 'ack': ack_text})
    header = _SEGMENT_BREAK.split(_strip_framing(text), maxsplit=1)[0]
    sent = header.split(header[3]) if header.startswith('MSH') and len(header) > 3 else []
    if acknowledged and len(sent) > 9 and sent[9] and acknowledged != sent[9]:
        raise HL7Fault(f'MLLP endpoint acknowledged message {acknowledged[:64]!r}, not {sent[9][:64]!r}',
                       fault_type='MLLP_PROTOCOL',
                       details={'ackCode': code, 'acknowledgedControlId': acknowledged, 'ack': ack_text})
    return result
