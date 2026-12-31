"""Bounded X12 and UN/EDIFACT envelope validation, rendering and interchange splitting."""
from collections import Counter
from decimal import Decimal
import math
import re

from .text_safety import utf8_bytes

MAX_BYTES = 8 * 1024 * 1024
MAX_SEGMENTS = 50000
MAX_INTERCHANGES = 10000
_X12_WIDTHS = (2, 10, 2, 10, 2, 15, 2, 15, 6, 4, 1, 5, 9, 1, 1, 1)
# ISA elements with fixed widths that a mapping commonly supplies unpadded (1-based ISA position -> width).
_ISA_PAD = {2: 10, 4: 10, 6: 15, 8: 15}
# Information separators IS4..IS1 delimit UN/EDIFACT syntax level B and are allowed as X12 delimiters.
_CONTROL_SEPARATORS = '\x1c\x1d\x1e\x1f'
_LINE_BREAKS = '\r\n'


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _delimiters(*values, terminator=None):
    """Delimiters are distinct ASCII punctuation or IS1-IS4; only a segment terminator may be a line break."""
    def valid(value, line_break):
        return isinstance(value, str) and len(value) == 1 and (
            32 < ord(value) < 127 and not value.isalnum() or value in _CONTROL_SEPARATORS
            or line_break and value in _LINE_BREAKS)
    marks = [*values, *([] if terminator is None else [terminator])]
    _need(all(valid(value, False) for value in values) and (terminator is None or valid(terminator, True))
          and len(set(marks)) == len(marks),
          'EDI separators must be distinct ASCII punctuation or information separators (IS1-IS4); '
          'a segment terminator may also be a line break')


_TOKENS = {}
_TAG = re.compile(r'[A-Z][A-Z0-9]{1,2}')
# Control characters are not data in EDI, except CR/LF; IS1-IS4 only where they are the interchange's delimiters.
_INVALID_CHARACTER = re.compile('[\x00-\x09\x0b\x0c\x0e-\x1b\ud800-\udfff\ufffe\uffff]')
# UNB01 names the character set of an EDIFACT interchange (ISO 9735); X12 agrees on it with the partner.
_EDIFACT_CHARSETS = {**{f'UNO{letter}': f'iso8859-{part}' for letter, part in zip('CDEFGHIJK', (1, 2, 5, 7, 3, 4, 6, 8, 9))},
                     'UNOW': 'utf-8', 'UNOY': 'utf-8'}
_SYNTAX_IDENTIFIER = re.compile(r'UNB.(UNO[A-Z])', re.S)


def _tokens(separator, release):
    key = (separator, release)
    if key not in _TOKENS:
        _TOKENS[key] = re.compile(re.escape(release) + r'(.|\Z)|' + re.escape(separator), re.S)
    return _TOKENS[key]


def _split(text, separator, release='', maximum=4096):
    if not release:
        parts = text.split(separator, maximum)
        _need(len(parts) <= maximum, 'EDI delimiter count exceeds the limit')
        return parts
    if release not in text:
        return _split(text, separator, '', maximum)
    # One regex scan instead of a per-character loop; a release character
    # escapes exactly the following character (including a separator).
    parts, start = [], 0
    for match in _tokens(separator, release).finditer(text):
        if match.group(1) is not None:
            _need(match.group(1),'EDI release character has no following character')
            continue
        parts.append(text[start:match.start()])
        _need(len(parts) < maximum, 'EDI delimiter count exceeds the limit')
        start = match.end()
    return [*parts, text[start:]]


def _at(position, tag=''):
    return f' (segment {position}{" " + tag if tag else ""})'


_COUNT = re.compile(r'[0-9]{1,10}')


def _count(expected, actual, label):
    if not (_COUNT.fullmatch(expected) and int(expected) == actual):
        raise ValueError(f'{label} count does not match its envelope: declared {expected[:12]!r}, found {actual}')


def _match(expected, actual, label):
    if not (expected.strip() and expected == actual):
        raise ValueError(f'{label} control reference does not match: expected {expected[:35]!r}, found {actual[:35]!r}')


def _validate_segment_fields(segments, kind, rules):
    rule = rules.get(kind)
    if rule is None:
        return
    _need(isinstance(rule, dict), 'A transaction rule must be an object')
    required = rule.get('requiredSegments', [])
    _need(isinstance(required, list) and all(isinstance(tag, str) for tag in required),
          'requiredSegments must be an array of segment tags')
    counts = Counter(segment['tag'] for segment in segments)
    missing = [tag for tag in required if not counts[tag]]
    _need(not missing, f'{kind} missing required segments: {", ".join(missing)}')
    required_elements = rule.get('requiredElements', {})
    _need(isinstance(required_elements, dict), 'requiredElements must be an object keyed by segment tag')
    for tag, values in required_elements.items():
        _need(isinstance(values, list) and all(type(index) is int and 1 <= index <= 99 for index in values),
              f'{tag} element positions must be integers from 1 to 99')
        for segment in segments:
            if segment['tag'] == tag:
                _need(all(len(segment['elements']) >= index and segment['elements'][index - 1].strip()
                          for index in values), f'{kind} {tag} is missing a required element')


def _charset(text):
    """The character set that the UNB segment declares, or None."""
    found = _SYNTAX_IDENTIFIER.search(text[:64])
    return _EDIFACT_CHARSETS.get(found[1]) if found else None


def decode(data):
    """Text of interchange bytes: the declared EDIFACT character set, else UTF-8 when the bytes are UTF-8, else Latin-1."""
    declared = _charset(data[:64].decode('latin-1'))
    if data.startswith(b'\xef\xbb\xbf'):
        data, declared = data[3:], 'utf-8'
    for name in (declared, 'utf-8'):
        try:
            if name:
                return data.decode(name)
        except UnicodeDecodeError:
            pass
    return data.decode('latin-1')


def encode(text):
    """Interchange bytes that :func:`decode` reads back: the declared character set, else Latin-1, else UTF-8."""
    declared = _charset(text)
    try:
        data = text.encode(declared or 'latin-1')
        if declared or decode(data) == text:
            return data
    except UnicodeEncodeError as error:
        if declared and declared != 'utf-8':
            raise ValueError(f'The EDIFACT interchange declares {_SYNTAX_IDENTIFIER.search(text)[1]} ({declared}), which has no character '
                             f'U+{ord(text[error.start]):04X} (position {error.start}). Use the syntax identifier UNOW for UTF-8') from None
        if declared:
            raise ValueError(f'EDI text has half of an emoji (U+{ord(text[error.start]):04X}) at position {error.start}') from None
    return utf8_bytes(text, 'EDI text')


def _text(payload):
    """Interchange text from str or bytes (a UTF-8 BOM is not data)."""
    if isinstance(payload, (bytes, bytearray, memoryview)):
        payload = decode(bytes(payload))
    elif isinstance(payload, str):
        payload = payload.removeprefix('\ufeff')
    else:
        raise ValueError('EDI input must be interchange text or bytes, not '
                         + ('an empty value' if payload is None else type(payload).__name__))
    _need(0 < len(payload) <= MAX_BYTES,
          'EDI requires a nonempty interchange of up to 8 MiB of text')
    invalid = _INVALID_CHARACTER.search(payload)
    if invalid:
        line = payload.count('\n', 0, invalid.start()) + 1
        raise ValueError(f'EDI text cannot contain control characters; character U+{ord(invalid.group()):04X} at offset '
                         f'{invalid.start()} (line {line}) is not allowed')
    return payload


def _detect(text):
    """Format and delimiters of the interchange at the start of ``text`` (ISA, UNA or UNB)."""
    release = repetition = advice = decimal = ''
    if text.startswith('ISA'):
        _need(len(text) >= 106, 'X12 ISA header must be 106 bytes including its terminator')
        element, component, segment = text[3], text[104], text[105]
        _delimiters(element, component, terminator=segment)
        values = text[:105].split(element)[1:]
        _need(tuple(map(len, values)) == _X12_WIDTHS, 'X12 ISA element widths are invalid')
        # From version 00402 ISA11 is the repetition separator (before it, the standards identifier U).
        if values[11] >= '00402' and not values[10].isalnum():
            _delimiters(element, component, values[10], terminator=segment)
            repetition = values[10]
        return {'format': 'x12', 'element': element, 'component': component, 'segment': segment,
                'release': '', 'repetition': repetition, 'advice': '', 'decimal': '', 'body': text}
    if text.startswith('UNA'):
        _need(len(text) >= 9, 'EDIFACT UNA must contain six service characters')
        advice, text = text[:9], text[9:].lstrip('\r\n')
        component, element, decimal, release, repeat, segment = advice[3:]
        # A space in UNA means "not used" for the release character and the repetition separator.
        release = '' if release == ' ' else release
        repetition = '' if repeat == ' ' else repeat
        _need(decimal in '.,', 'EDIFACT UNA decimal mark must be a point or a comma')
        _delimiters(component, element, decimal, *([release] if release else []), *([repetition] if repetition else []),
                    terminator=segment)
    elif text.startswith('UNB\x1d'):
        # Syntax level B without UNA (ISO 9735): IS3 element, IS1 component, IS4 segment, no release character.
        component, element, segment = '\x1f', '\x1d', '\x1c'
    else:
        component, element, segment, release = ':', '+', "'", '?'
        if re.match(r'UNB\+UNO[A-Z]:4', text):
            repetition = '*'  # syntax version 4 default
    _need(text.startswith('UNB' + element), 'Expected an X12 ISA or EDIFACT UNB interchange')
    return {'format': 'edifact', 'element': element, 'component': component, 'segment': segment,
            'release': release, 'repetition': repetition, 'advice': advice, 'decimal': decimal or '.', 'body': text}


def _check_controls(text, found):
    """IS1-IS4 are only allowed as this interchange's delimiters."""
    allowed = {found[key] for key in ('element', 'component', 'segment', 'repetition') if found[key]}
    for match in re.finditer(r'[\x1c-\x1f]', text):
        if match.group() not in allowed:
            line = text.count('\n', 0, match.start()) + 1
            raise ValueError(f'EDI text cannot contain control characters; character U+{ord(match.group()):04X} at offset '
                             f'{match.start()} (line {line}) is not allowed')


def _raw_segments(body, segment, release):
    """Split an interchange body into segment texts (line-break terminators tolerate CRLF and blank lines)."""
    if segment in _LINE_BREAKS:
        body = body.rstrip(' \t\r\n') + segment
    else:
        # Trailing line breaks or padding after the final terminator are not data.
        body = body.rstrip(' \t\r\n')
    raw = _split(body, segment, release, MAX_SEGMENTS + 1)
    _need(len(raw) <= MAX_SEGMENTS + 1, f'EDI interchange exceeds the {MAX_SEGMENTS} segment limit')
    _need(raw[-1] == '' and len(raw) >= 2, 'EDI segment terminator is missing after the final segment')
    lines = [line.lstrip('\r\n') for line in raw[:-1]]
    if segment in _LINE_BREAKS:
        lines = [line.rstrip('\r') for line in lines if line.strip('\r\n')]
    return lines


def parse(payload, expected_format='', rules=None, allowed_types=None):
    payload = _text(payload)
    _need(rules is None or isinstance(rules, dict), 'Transaction rules must be a JSON object')
    rules = rules or {}
    if isinstance(allowed_types, str):
        allowed_types = [value.strip() for value in allowed_types.split(',') if value.strip()]
    _need(allowed_types is None or isinstance(allowed_types, list) and all(isinstance(t, str) for t in allowed_types),
          'Allowed transaction types must be a list or comma-separated text')
    found = _detect(payload.lstrip('\r\n'))
    kind = found['format']
    element, component, segment, release = found['element'], found['component'], found['segment'], found['release']
    _check_controls(found['body'], found)
    _need(not expected_format or expected_format.lower() == kind, 'EDI format does not match the partner profile')
    segments = []
    for position, line in enumerate(_raw_segments(found['body'], segment, release), start=1):
        tag, *values = _split(line, element, release)
        if not _TAG.fullmatch(tag):
            raise ValueError(f'Invalid EDI segment tag {tag[:10]!r}' + _at(position))
        segments.append({'tag': tag, 'elements': values})
    interchange, interchange_end, group, group_end, txn, txn_end = (
        ('ISA', 'IEA', 'GS', 'GE', 'ST', 'SE') if kind == 'x12' else ('UNB', 'UNZ', 'UNG', 'UNE', 'UNH', 'UNT')
    )
    last = len(segments)
    _need(segments[0]['tag'] == interchange, f'Expected the interchange to start with {interchange}' + _at(1, segments[0]['tag']))
    _need(segments[-1]['tag'] == interchange_end,
          f'Expected the interchange to end with {interchange_end}' + _at(last, segments[-1]['tag']))
    header = segments[0]['elements']
    tail = segments[-1]['elements']
    _need(len(header) >= (16 if kind == 'x12' else 5), 'Incomplete EDI interchange control segment' + _at(1, interchange))
    _need(len(tail) >= 2, 'Incomplete EDI interchange control segment' + _at(last, interchange_end))
    control = header[12 if kind == 'x12' else 4]
    try:
        _envelope_syntax(kind, header)
    except ValueError as error:
        raise ValueError(str(error) + _at(1, interchange)) from None
    try:
        _match(control, tail[1], interchange_end)
    except ValueError as error:
        raise ValueError(str(error) + _at(last, interchange_end)) from None
    group_id, start, group_count, group_txns = None, None, 0, 0
    transactions, acknowledgements = [], []
    grouped = None
    controls = set()
    group_header = None
    for index, row in enumerate(segments[1:-1], start=1):
        if row['tag'] == group:
            group_header = row['elements']
        try:
            group_id, start, group_count, group_txns, grouped = _envelope_step(
                kind, row, index, segments, (interchange, interchange_end, group, group_end, txn, txn_end),
                (group_id, start, group_count, group_txns, grouped), component, release, controls,
                allowed_types, rules, transactions, acknowledgements, group_header)
        except ValueError as error:
            if '(segment ' in str(error):
                raise
            raise ValueError(str(error) + _at(index + 1, row['tag'])) from None
    _need(group_id is None and start is None and (transactions or acknowledgements),
          'Unclosed or empty EDI interchange' + _at(last, interchange_end))
    try:
        _count(tail[0], group_count if grouped else len(transactions), interchange_end)
    except ValueError as error:
        raise ValueError(str(error) + _at(last, interchange_end)) from None
    return {'format': kind, 'controlNumber': control, 'sender': header[5 if kind == 'x12' else 1].strip(),
            'receiver': header[7 if kind == 'x12' else 2].strip(), 'transactions': transactions, 'segments': segments,
            'separators': {'element': element, 'component': component, 'segment': segment, 'release': release,
                           'repetition': found['repetition']},
            'envelope': _envelope(kind, header, component, release, found),
            **({'interchangeAcknowledgements': acknowledgements} if acknowledgements else {}),
            **({'serviceAdvice': found['advice']} if found['advice'] else {})}


def _envelope_syntax(kind, header):
    """Control numbers and indicators whose format the envelope standards fix."""
    if kind == 'x12':
        _need(re.fullmatch(r'[0-9]{9}', header[12]), 'ISA13 interchange control number must be nine digits')
        _need(header[13] in ('0', '1'), 'ISA14 acknowledgement requested must be 0 or 1')
        _need(header[14] in ('P', 'T', 'I'), 'ISA15 usage indicator must be P, T or I')
    else:
        _need(0 < len(header[4]) <= 14, 'UNB interchange control reference must have 1 to 14 characters')


def _decode_text(value, release):
    if not release or release not in value:
        return value
    return re.sub(re.escape(release) + '(.)', r'\1', value, flags=re.S)


def _envelope(kind, header, component, release, found):
    """Interchange header details partners agree on (qualifiers, version, test indicator, acknowledgement request)."""
    if kind == 'x12':
        return {'version': header[11], 'senderQualifier': header[4].strip(), 'receiverQualifier': header[6].strip(),
                'date': header[8], 'time': header[9], 'acknowledgementRequested': header[13] == '1',
                'usageIndicator': header[14], 'test': header[14] == 'T'}

    def parts(index):
        value = header[index] if len(header) > index else ''
        return [_decode_text(part, release) for part in _split(value, component, release)]
    syntax, sender, receiver, stamp = parts(0), parts(1), parts(2), parts(3)
    return {'syntaxIdentifier': syntax[0], 'syntaxVersion': syntax[1] if len(syntax) > 1 else '',
            'senderQualifier': sender[1] if len(sender) > 1 else '', 'receiverQualifier': receiver[1] if len(receiver) > 1 else '',
            'date': stamp[0], 'time': stamp[1] if len(stamp) > 1 else '',
            'applicationReference': parts(6)[0] if len(header) > 6 else '',
            'acknowledgementRequested': len(header) > 8 and header[8] == '1',
            'test': len(header) > 10 and header[10] == '1', 'decimalMark': found['decimal']}


def _envelope_step(kind, row, index, segments, tags, state, component, release, controls, allowed_types, rules,
                   transactions, acknowledgements=None, group_header=None):
    """Advance the interchange envelope state machine by one segment."""
    interchange, interchange_end, group, group_end, txn, txn_end = tags
    group_id, start, group_count, group_txns, grouped = state
    tag, values = row['tag'], row['elements']
    if tag == group:
        _need(grouped is not False and group_id is None and start is None and len(values) >= (6 if kind == 'x12' else 5),
              'Invalid EDI functional group header')
        _need(re.fullmatch(r'[0-9]{1,9}', values[5]) if kind == 'x12' else 0 < len(values[4]) <= 14,
              'GS06 group control number must have 1 to 9 digits' if kind == 'x12'
              else 'UNG group reference must have 1 to 14 characters')
        grouped, group_id, group_txns = True, values[5 if kind == 'x12' else 4], 0
    elif tag == group_end:
        _need(group_id is not None and start is None and len(values) >= 2 and group_txns > 0,
              'Unexpected or empty EDI functional group trailer')
        _match(group_id, values[1], group_end)
        _count(values[0], group_txns, group_end)
        group_id, group_count = None, group_count + 1
    elif tag == txn:
        _need(start is None and len(values) >= 2 and
              (group_id is not None or kind == 'edifact' and grouped is not True),
              'Unexpected EDI transaction header')
        _need(4 <= len(values[1]) <= 9 if kind == 'x12' else 0 < len(values[0]) <= 14,
              'ST02 transaction set control number must have 4 to 9 characters' if kind == 'x12'
              else 'UNH message reference must have 1 to 14 characters')
        if grouped is None:
            grouped = False
        start = index
    elif tag == txn_end:
        _need(start is not None and len(values) >= 2, 'Unexpected EDI transaction trailer')
        transaction = segments[start:index + 1]
        beginning = transaction[0]['elements']
        ref = beginning[1 if kind == 'x12' else 0]
        identifier = [] if kind == 'x12' else _split(beginning[1], component, release)
        transaction_type = beginning[0] if kind == 'x12' else identifier[0]
        _need(transaction_type.strip(), 'EDI transaction type is missing')
        _match(ref, values[1], txn_end)
        _count(values[0], len(transaction), txn_end)
        _need((group_count, ref) not in controls, 'Duplicate EDI transaction control reference')
        controls.add((group_count, ref))
        _need(not allowed_types or transaction_type in allowed_types, f'EDI transaction type {transaction_type} is not allowed')
        try:
            _validate_segment_fields(transaction, transaction_type, rules)
        except ValueError as error:
            # Rule failures describe a whole transaction; point at its header.
            raise ValueError(str(error) + _at(start + 1, txn)) from None
        if kind == 'x12':
            source = group_header if group_id is not None and group_header else []
            version = beginning[2] if len(beginning) > 2 and beginning[2] else (source[7] if len(source) > 7 else '')
            extra = {'version': version, 'functionalIdentifier': source[0] if source else ''}
        else:
            extra = {'version': ':'.join(identifier[1:4])}
        transactions.append({'type': transaction_type, 'controlNumber': ref, 'groupControlNumber': group_id,
                             'segmentCount': len(transaction), **extra})
        start, group_txns = None, group_txns + 1
    elif tag == 'TA1' and kind == 'x12' and acknowledgements is not None:
        # Interchange acknowledgements sit between ISA and the first functional group.
        _need(start is None and group_id is None and grouped is None and len(values) >= 5,
              'TA1 must follow ISA before the first functional group and have five elements')
        _need(re.fullmatch(r'[0-9]{9}', values[0]), 'TA101 interchange control number must be nine digits')
        acknowledgements.append({'controlNumber': values[0], 'date': values[1], 'time': values[2],
                                 'status': values[3], 'noteCode': values[4]})
    elif tag in (interchange, interchange_end, 'UNA'):
        raise ValueError(f'Unexpected {tag} inside the interchange; only one EDI interchange per payload is supported. '
                         'Use Split EDI Interchanges for files with several interchanges')
    elif start is None:
        raise ValueError(f'Unexpected {tag} outside an EDI transaction')
    return group_id, start, group_count, group_txns, grouped


# ------------------------------------------------------------------ decoded element values

def decode_values(document):
    """Replace each segment's raw ``elements`` with ``values``: release characters removed, composite elements as
    arrays of components and repeated elements as ``{"repetitions": [...]}``. Render EDI accepts the same form."""
    separators = document['separators']
    component, release, repetition = separators['component'], separators.get('release', ''), separators.get('repetition', '')

    def item(text):
        parts = _split(text, component, release) if component else [text]
        parts = [_decode_text(part, release) for part in parts]
        return parts if len(parts) > 1 else parts[0]

    def value(text):
        if repetition and repetition in text:
            repeats = _split(text, repetition, release)
            if len(repeats) > 1:
                return {'repetitions': [item(part) for part in repeats]}
        return item(text)

    segments = []
    for row in document['segments']:
        # ISA carries the delimiters themselves (ISA11, ISA16); its values stay verbatim.
        decoded = list(row['elements']) if row['tag'] == 'ISA' else [value(text) for text in row['elements']]
        segments.append({'tag': row['tag'], 'values': decoded})
    return {**document, 'segments': segments}


def _encode(value, tag, number, position, separators):
    """Text of one element supplied as decoded ``values`` (escaped with the release character where needed)."""
    element, segment = separators['element'], separators['segment']
    component, release = separators.get('component'), separators.get('release', '')
    repetition = separators.get('repetition', '')
    label = f'EDI element {tag}{number:02d}'

    def scalar(item):
        if item is None:
            return ''
        if isinstance(item, (int, float, Decimal)) and not isinstance(item, bool) and (
                not isinstance(item, float) or math.isfinite(item)):
            return format(item, 'f') if isinstance(item, Decimal) else str(item)
        if not isinstance(item, str):
            raise ValueError(f'{label} must be text, a finite number, an array of components or repetitions' + _at(position))
        reserved = [mark for mark in (element, segment, component, repetition, release) if mark]
        if release:
            return ''.join(release + char if char in reserved else char for char in item)
        if any(mark in item for mark in reserved):
            raise ValueError(f'{label} contains a delimiter and X12 has no release character' + _at(position))
        return item

    def composite(item):
        if isinstance(item, list):
            _need(component, f'{label} has components but the separators define no component separator')
            return component.join(scalar(part) for part in item)
        return scalar(item)

    if isinstance(value, dict):
        repeats = value.get('repetitions')
        _need(isinstance(repeats, list) and repetition, f'{label} repetitions need a repetitions array and a repetition separator'
              + _at(position))
        return repetition.join(composite(item) for item in repeats)
    return composite(value)


# ------------------------------------------------------------------------------- rendering

def _pad_isa(values):
    """ISA has fixed widths; pad mapped identifiers and control numbers instead of failing on a short value."""
    padded = list(values)
    for number, width in _ISA_PAD.items():
        if len(padded) >= number and len(padded[number - 1]) < width:
            padded[number - 1] = padded[number - 1].ljust(width)
    if len(padded) >= 13 and padded[12].isdigit() and len(padded[12]) < 9:
        padded[12] = padded[12].zfill(9)
    return padded


def _recalculate(rows):
    """Set trailer counts and control references from the structure (SE/GE/IEA, UNT/UNE/UNZ)."""
    x12 = rows[0][0] == 'ISA'
    tags = ('GS', 'GE', 'ST', 'SE', 'IEA') if x12 else ('UNG', 'UNE', 'UNH', 'UNT', 'UNZ')
    group, group_end, txn, txn_end, end = tags

    def put(row, index, value):
        while len(row) <= index:
            row.append('')
        row[index] = value

    start = group_ref = txn_ref = None
    group_txns = groups = txns = 0
    for position, row in enumerate(rows):
        tag = row[0]
        if tag == group:
            group_ref, group_txns = (row[6] if x12 else row[5]) if len(row) > (6 if x12 else 5) else '', 0
        elif tag == txn:
            start, txn_ref = position, (row[2] if x12 else row[1]) if len(row) > (2 if x12 else 1) else ''
        elif tag == txn_end and start is not None:
            put(row, 1, str(position - start + 1))
            put(row, 2, txn_ref)
            start, group_txns, txns = None, group_txns + 1, txns + 1
        elif tag == group_end:
            put(row, 1, str(group_txns))
            put(row, 2, group_ref or '')
            groups += 1
        elif tag == end:
            control = 13 if x12 else 5  # ISA13 / UNB05
            put(row, 1, str(groups if groups else txns))
            put(row, 2, rows[0][control] if len(rows[0]) > control else '')


def render(document, rules=None, allowed_types=None, recalculate=False):
    _need(isinstance(document, dict) and isinstance(document.get('segments'), list), 'Supply a parsed EDI segment structure')
    separators = document.get('separators') or {}
    element, segment = separators.get('element'), separators.get('segment')
    _delimiters(element, terminator=segment)
    marks = [separators.get(key) for key in ('component', 'release', 'repetition') if separators.get(key)]
    if marks:
        _delimiters(element, *marks, terminator=segment)
    release = separators.get('release', '')
    _need(0 < len(document['segments']) <= MAX_SEGMENTS, 'EDI segment limit exceeded')
    rows = []
    for position, row in enumerate(document['segments'], start=1):
        raw = isinstance(row, dict) and isinstance(row.get('elements'), list)
        if not (isinstance(row, dict) and isinstance(row.get('tag'), str) and (raw or isinstance(row.get('values'), list))):
            raise ValueError('Each EDI segment requires a tag and an array of elements or values' + _at(position))
        values = []
        for number, value in enumerate(row['elements'] if raw else row['values'], start=1):
            if not raw and row['tag'] != 'ISA':
                values.append(_encode(value, row['tag'], number, position, separators))
                continue
            if type(value) is not str:
                # Mapped numbers and empty (null) elements render as their text.
                if value is None:
                    value = ''
                elif isinstance(value, (int, float, Decimal)) and not isinstance(value, bool) and (
                        not isinstance(value, float) or math.isfinite(value)):
                    value = format(value, 'f') if isinstance(value, Decimal) else str(value)
                elif not isinstance(value, str):
                    raise ValueError(f'EDI element {row["tag"]}{number:02d} must be text or a finite number' + _at(position))
            if not ((segment not in value and element not in value) if not release or release not in value else
                    len(_split(value, segment, release)) == 1 and len(_split(value, element, release)) == 1):
                raise ValueError(f'EDI element {row["tag"]}{number:02d} contains an unescaped delimiter' + _at(position))
            values.append(value)
        rows.append([row['tag'], *(_pad_isa(values) if row['tag'] == 'ISA' else values)])
    if recalculate:
        _recalculate(rows)
    output = []
    length = 0
    for row in rows:
        line = element.join(row) + segment
        length += len(line)
        _need(length <= MAX_BYTES, 'Rendered interchange exceeds 8 MiB')
        output.append(line)
    text = (document.get('serviceAdvice') or '') + ''.join(output)
    control = parse(text, document.get('format', ''), rules, allowed_types)
    return {'text': text, **control}


# ------------------------------------------------------------------------------- splitting

def split(payload):
    """Split a file holding several X12 and/or EDIFACT interchanges into one text per interchange."""
    text = _text(payload)
    interchanges, offset = [], 0
    while True:
        while offset < len(text) and text[offset] in ' \t\r\n':
            offset += 1
        if offset >= len(text):
            break
        _need(len(interchanges) < MAX_INTERCHANGES, f'EDI file exceeds {MAX_INTERCHANGES} interchanges')
        found = _detect(text[offset:])
        body_start = offset + (len(text) - offset - len(found['body']) if found['advice'] else 0)
        end_tag = ('IEA' if found['format'] == 'x12' else 'UNZ') + found['element']
        end = _interchange_end(text, body_start, found, end_tag)
        _need(end is not None, f'Interchange {len(interchanges) + 1} has no {end_tag[:3]} trailer')
        chunk = text[offset:end]
        segments = _raw_segments(chunk[len(found['advice']):].lstrip('\r\n') if found['advice'] else chunk,
                                 found['segment'], found['release'])
        header = _split(segments[0], found['element'], found['release'])
        # [tag, ...]: ISA06 sender, ISA08 receiver, ISA13 control; UNB02 sender, UNB03 recipient, UNB05 reference.
        sender, receiver, control = (6, 8, 13) if found['format'] == 'x12' else (2, 3, 5)

        def field(index):
            return header[index].strip() if len(header) > index else ''
        interchanges.append({'format': found['format'], 'controlNumber': field(control), 'sender': field(sender),
                             'receiver': field(receiver), 'segmentCount': len(segments), 'text': chunk})
        offset = end
    _need(interchanges, 'The EDI file contains no interchange')
    return {'count': len(interchanges), 'interchanges': interchanges}


def _interchange_end(text, start, found, end_tag):
    """Offset just after the terminator of the interchange trailer, honouring release characters."""
    segment, release = found['segment'], found['release']
    pattern = _tokens(segment, release) if release else re.compile(re.escape(segment))
    segment_start, count = start, 0
    for match in pattern.finditer(text, start):
        if release and match.group(1) is not None:
            continue
        count += 1
        _need(count <= MAX_SEGMENTS + 1, f'EDI interchange exceeds the {MAX_SEGMENTS} segment limit')
        if text[segment_start:match.start()].lstrip('\r\n').startswith(end_tag):
            end = match.end()
            if segment == '\r' and text[end:end + 1] == '\n':
                end += 1
            return end
        segment_start = match.end()
    return None
