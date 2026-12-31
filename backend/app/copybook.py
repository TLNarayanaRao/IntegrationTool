"""COBOL copybook records: parse mainframe data into objects and render it back.

Standard library only. Supports the layouts used by mainframe file and queue
interfaces:

* levels 01-49 and 77, group items, FILLER, ``REDEFINES``, ``OCCURS n``,
  ``OCCURS m TO n DEPENDING ON field`` and level-88 condition names (reported
  as booleans);
* ``PIC X/A`` text, numeric-edited pictures (handled as text), ``PIC 9`` zoned
  decimal with ``S`` overpunched or ``SIGN LEADING/TRAILING [SEPARATE]``,
  implied decimal ``V`` and scaling ``P``;
* ``COMP-3``/``PACKED-DECIMAL``, ``COMP``/``COMP-4``/``BINARY`` (big-endian,
  truncated to the picture) and ``COMP-5`` (native binary range);
* EBCDIC code pages (cp037 default, cp1047, cp500, cp273, cp285 ...) or ASCII;
* fixed-length records, IBM variable records with a 4-byte RDW, or text lines.

Numbers with decimals are returned as exact decimal text ("123.45") unless
``copybookDecimals`` is ``number``; integers are JSON integers.
"""
from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass, field
from decimal import Context, Decimal, InvalidOperation

from .faults import RuntimeFault
from .text_safety import decode_received

_EXACT = Context(prec=4000)  # packed fields hold more digits than the 28 of the default context
OPERATIONS = frozenset({'copybook_parse', 'copybook_render', 'copybook_layout'})
MAX_BYTES = 256 * 1024 * 1024
MAX_RECORDS = 2_000_000
MAX_OCCURS = 100_000
ENCODINGS = {'ebcdic': 'cp037', 'ebcdic-cp037': 'cp037', 'cp037': 'cp037', 'cp1047': 'cp1047', 'ibm-1047': 'cp1047',
             'cp500': 'cp500', 'cp273': 'cp273', 'cp277': 'cp277', 'cp278': 'cp278', 'cp280': 'cp280',
             'cp284': 'cp284', 'cp285': 'cp285', 'cp297': 'cp297', 'cp875': 'cp875', 'cp1140': 'cp1140',
             'ascii': 'ascii', 'latin-1': 'latin-1', 'iso-8859-1': 'latin-1', 'cp1252': 'cp1252',
             'windows-1252': 'cp1252', 'utf-8': 'utf-8'}
_TOKEN = re.compile(r"""'(?:[^']|'')*'|"(?:[^"]|"")*"|[^\s.]+(?:\.(?!\s|$)[^\s.]*)*|\.""")
_PICTURE_REPEAT = re.compile(r'([A-Z9XSVPZB0/,.+\-*$])\((\d+)\)')
# ASCII overpunch for signed zoned decimal: last digit carries the sign.
_ASCII_POSITIVE = '{ABCDEFGHI'
_ASCII_NEGATIVE = '}JKLMNOPQR'


class CopybookFault(RuntimeFault):
    def __init__(self, message, *, fault_type='COPYBOOK_CONFIGURATION', details=None, cause=None):
        super().__init__(message, fault_type=fault_type, code=fault_type, details=details, cause=cause)


@dataclass
class Item:
    level: int
    name: str
    line: int
    picture: str = ''
    usage: str = 'DISPLAY'
    occurs: int = 1
    occurs_min: int = 1
    depending_on: str = ''
    redefines: str = ''
    sign_leading: bool = False
    sign_separate: bool = False
    conditions: list = field(default_factory=list)
    children: list = field(default_factory=list)
    # Computed
    kind: str = 'group'   # group | text | zoned | packed | binary
    digits: int = 0
    scale: int = 0
    signed: bool = False
    size: int = 0          # one occurrence, maximum
    native: bool = False

    @property
    def filler(self):
        return self.name.upper() == 'FILLER'


def execute(operation: str, cfg: dict, payload=None):
    cfg = cfg or {}
    layout = compile_copybook(cfg.get('copybook'), cfg.get('copybookRecord'))
    if operation == 'copybook_layout':
        return {'recordName': layout.name, 'recordLength': layout.size, 'fields': describe(layout)}
    codec = _Codec(cfg)
    if operation == 'copybook_parse':
        return codec.parse_all(layout, cfg.get('copybookData') if cfg.get('copybookData') not in (None, '') else payload)
    if operation == 'copybook_render':
        return codec.render_all(layout, cfg['copybookRecords'] if cfg.get('copybookRecords') not in (None, '') else payload)
    raise CopybookFault(f'Unsupported copybook operation {operation!r}')


# ------------------------------------------------------------------ parsing

def _source_lines(text: str):
    """Yield (line number, code) with sequence areas and comments removed."""
    # Fixed (card) format when lines carry sequence numbers in columns 1-6 or
    # put comment markers in column 7; otherwise free format.
    lines = text.splitlines()
    fixed = any(len(line) > 6 and (line[:6].isdigit() or (not line[:6].strip() and line[6] in '*/'))
                for line in lines)
    for number, line in enumerate(lines, 1):
        line = line.rstrip('\r\n\x1a')
        if '*>' in line:
            line = line[:line.index('*>')]
        if fixed and len(line) >= 7:
            if line[6] in '*/':
                continue
            line = line[7:72]
        elif fixed and len(line) <= 6:
            continue
        elif line.lstrip().startswith('*'):
            continue
        if line.strip():
            yield number, line


def _statements(text: str):
    tokens: list[tuple[str, int]] = []
    for number, line in _source_lines(text):
        for match in _TOKEN.finditer(line):
            token = match.group(0)
            if token == '.':
                if tokens:
                    yield tokens
                tokens = []
            elif token.endswith('.') and not token.startswith(("'", '"')):
                tokens.append((token[:-1], number))
                yield tokens
                tokens = []
            else:
                tokens.append((token, number))
    if tokens:
        yield tokens


def _picture(text: str, line: int):
    raw = text.upper()
    expanded = _PICTURE_REPEAT.sub(lambda match: match.group(1) * int(match.group(2)), raw)
    if '(' in expanded or not expanded:
        raise CopybookFault(f'Line {line}: picture {text!r} is not valid')
    if int(max(re.findall(r'\((\d+)\)', raw) or ['0'], key=int)) > 1_000_000:
        raise CopybookFault(f'Line {line}: picture {text!r} is too large')
    return expanded


def _classify(item: Item):
    if not item.picture:
        if item.usage in ('COMP-1', 'COMP-2'):
            raise CopybookFault(f'Line {item.line}: {item.name} uses {item.usage} floating point, which MINA does not support; '
                                'ask for a COMP-3 or zoned decimal field instead')
        if item.usage != 'DISPLAY' and not item.children:
            raise CopybookFault(f'Line {item.line}: {item.name} has USAGE {item.usage} but no PIC clause')
        return
    picture = item.picture
    if set(picture) <= set('X') or set(picture) <= set('A') or set(picture) <= set('XA9'):
        if set(picture) <= set('9SVP'):
            pass
        else:
            item.kind, item.size = 'text', len(picture)
            if item.usage != 'DISPLAY':
                raise CopybookFault(f'Line {item.line}: text field {item.name} must be USAGE DISPLAY')
            return
    if set(picture) <= set('9SVP'):
        if picture.count('S') > 1 or ('S' in picture and not picture.startswith('S')) or picture.count('V') > 1:
            raise CopybookFault(f'Line {item.line}: picture {picture!r} of {item.name} is not valid')
        item.signed = picture.startswith('S')
        body = picture.lstrip('S')
        integer, _, fraction = body.partition('V')
        # P scales without storing digits: 99PPP is thousands, VPP99 is 0.00nn.
        item.digits = integer.count('9') + fraction.count('9')
        item.scale = fraction.count('9') + fraction.count('P') - (integer.count('P') if not fraction else 0)
        if integer.count('P') and fraction:
            raise CopybookFault(f'Line {item.line}: picture {picture!r} of {item.name} is not valid')
        if not item.digits:
            raise CopybookFault(f'Line {item.line}: numeric field {item.name} has no digits')
        if item.usage in ('COMP-3', 'PACKED-DECIMAL'):
            item.kind, item.size = 'packed', item.digits // 2 + 1
        elif item.usage in ('COMP', 'COMP-4', 'BINARY', 'COMP-5'):
            if item.digits > 18:
                raise CopybookFault(f'Line {item.line}: binary field {item.name} has more than 18 digits')
            item.kind, item.native = 'binary', item.usage == 'COMP-5'
            item.size = 2 if item.digits <= 4 else 4 if item.digits <= 9 else 8
        elif item.usage == 'DISPLAY':
            item.kind = 'zoned'
            item.size = item.digits + (1 if item.signed and item.sign_separate else 0)
        else:
            raise CopybookFault(f'Line {item.line}: USAGE {item.usage} is not valid for numeric field {item.name}')
        return
    # Numeric-edited and other display pictures are carried as text.
    if item.usage != 'DISPLAY':
        raise CopybookFault(f'Line {item.line}: edited picture {picture!r} of {item.name} must be USAGE DISPLAY')
    item.kind, item.size = 'text', len(picture.replace('V', '').replace('S', ''))


_USAGES = {'COMP', 'COMP-1', 'COMP-2', 'COMP-3', 'COMP-4', 'COMP-5', 'COMPUTATIONAL', 'COMPUTATIONAL-1',
           'COMPUTATIONAL-2', 'COMPUTATIONAL-3', 'COMPUTATIONAL-4', 'COMPUTATIONAL-5', 'BINARY',
           'PACKED-DECIMAL', 'DISPLAY'}


def _statement(tokens: list[tuple[str, int]]) -> Item | tuple:
    words = [token for token, _ in tokens]
    line = tokens[0][1]
    if not words[0].isdigit():
        raise CopybookFault(f'Line {line}: expected a level number, found {words[0]!r}')
    level = int(words[0])
    if level == 66:
        raise CopybookFault(f'Line {line}: level 66 RENAMES is not supported')
    if not (1 <= level <= 49 or level in (77, 88)):
        raise CopybookFault(f'Line {line}: level {level} is not valid')
    index = 1
    name = 'FILLER'
    if index < len(words) and words[index].upper() not in ('PIC', 'PICTURE', 'REDEFINES', 'OCCURS', 'USAGE', 'VALUE', 'VALUES') \
            and words[index].upper() not in _USAGES:
        name = words[index]
        index += 1
    if level == 88:
        upper = [word.upper() for word in words[index:]]
        if not upper or upper[0] not in ('VALUE', 'VALUES'):
            raise CopybookFault(f'Line {line}: condition {name} needs a VALUE clause')
        values, position = [], 1
        while position < len(upper):
            word = words[index + position]
            if upper[position] in ('IS', 'ARE'):
                position += 1
                continue
            if upper[position] in ('THRU', 'THROUGH') and values:
                values[-1] = (values[-1], _literal(words[index + position + 1]))
                position += 2
                continue
            values.append(_literal(word))
            position += 1
        return ('condition', name, values)
    item = Item(level=level, name=name, line=line)
    while index < len(words):
        word = words[index].upper()
        following = words[index + 1] if index + 1 < len(words) else ''
        if word in ('PIC', 'PICTURE'):
            if following.upper() == 'IS':
                index += 1
                following = words[index + 1] if index + 1 < len(words) else ''
            item.picture = _picture(following, line)
            index += 2
        elif word == 'USAGE':
            index += 2 if following.upper() == 'IS' else 1
        elif word in _USAGES:
            item.usage = word.replace('COMPUTATIONAL', 'COMP')
            index += 1
        elif word == 'REDEFINES':
            item.redefines = following
            index += 2
        elif word == 'OCCURS':
            if not following.isdigit():
                raise CopybookFault(f'Line {line}: OCCURS of {name} needs a count')
            item.occurs = item.occurs_min = int(following)
            index += 2
            if index < len(words) and words[index].upper() == 'TO':
                item.occurs = int(words[index + 1])
                index += 2
            while index < len(words) and words[index].upper() in ('TIMES', 'DEPENDING', 'ON'):
                if words[index].upper() == 'DEPENDING':
                    position = index + 1
                    if position < len(words) and words[position].upper() == 'ON':
                        position += 1
                    item.depending_on = words[position]
                    index = position + 1
                else:
                    index += 1
            if not 0 <= item.occurs_min <= item.occurs <= MAX_OCCURS or item.occurs == 0:
                raise CopybookFault(f'Line {line}: OCCURS of {name} must be between 1 and {MAX_OCCURS}')
            # ASCENDING/DESCENDING KEY and INDEXED BY describe searching only.
            while index < len(words) and words[index].upper() in ('ASCENDING', 'DESCENDING', 'KEY', 'IS', 'INDEXED', 'BY'):
                index += 1
                if words[index - 1].upper() in ('KEY', 'BY') and index < len(words):
                    index += 1
        elif word == 'SIGN':
            index += 1
            if index < len(words) and words[index].upper() == 'IS':
                index += 1
            item.sign_leading = index < len(words) and words[index].upper() == 'LEADING'
            index += 1
            if index < len(words) and words[index].upper() == 'SEPARATE':
                item.sign_separate = True
                index += 1
                if index < len(words) and words[index].upper() == 'CHARACTER':
                    index += 1
        elif word in ('LEADING', 'TRAILING'):
            item.sign_leading = word == 'LEADING'
            index += 1
            if index < len(words) and words[index].upper() == 'SEPARATE':
                item.sign_separate = True
                index += 1
                if index < len(words) and words[index].upper() == 'CHARACTER':
                    index += 1
        elif word in ('VALUE', 'VALUES'):
            index += 2
            if following.upper() in ('IS', 'ARE'):
                index += 1
        elif word in ('SYNC', 'SYNCHRONIZED'):
            raise CopybookFault(f'Line {line}: SYNCHRONIZED on {name} adds compiler-specific slack bytes; '
                                'remove it or add explicit FILLER fields')
        elif word in ('JUST', 'JUSTIFIED', 'RIGHT', 'BLANK', 'WHEN', 'ZERO', 'ZEROS', 'ZEROES', 'GLOBAL', 'EXTERNAL'):
            index += 1
        else:
            raise CopybookFault(f'Line {line}: unexpected {words[index]!r} in the definition of {name}')
    return item


def _literal(text: str):
    if text[:1] in ("'", '"'):
        return text[1:-1].replace(text[0] * 2, text[0])
    try:
        return int(text)
    except ValueError:
        try:
            return str(Decimal(text))
        except InvalidOperation:
            return {'SPACE': ' ', 'SPACES': ' ', 'ZERO': 0, 'ZEROS': 0, 'ZEROES': 0}.get(text.upper(), text)


def compile_copybook(text, record_name=None) -> Item:
    if not isinstance(text, str) or not text.strip():
        raise CopybookFault('Paste the COBOL copybook (the record layout) into the activity')
    if len(text) > 4 * 1024 * 1024:
        raise CopybookFault('Copybook is larger than 4 MB')
    roots: list[Item] = []
    stack: list[Item] = []
    last: Item | None = None
    for tokens in _statements(text):
        parsed = _statement(tokens)
        if isinstance(parsed, tuple):
            if last is None:
                raise CopybookFault(f'Line {tokens[0][1]}: condition {parsed[1]} has no field before it')
            last.conditions.append((parsed[1], parsed[2]))
            continue
        item = parsed
        if item.level in (1, 77) or not stack:
            if item.level not in (1, 77) and not stack:
                # Copybooks often start at 05 under an 01 kept in the program.
                pass
            stack = [item]
            roots.append(item)
        else:
            while stack and stack[-1].level >= item.level:
                stack.pop()
            if not stack:
                stack = [item]
                roots.append(item)
            else:
                if stack[-1].picture:
                    raise CopybookFault(f'Line {item.line}: {stack[-1].name} has a PIC clause and cannot contain {item.name}')
                stack[-1].children.append(item)
                stack.append(item)
        last = item
    if not roots:
        raise CopybookFault('The copybook defines no fields')
    if record_name:
        matches = [root for root in roots if root.name.upper() == str(record_name).strip().upper()]
        if not matches:
            raise CopybookFault(f'Record {record_name!r} is not in the copybook; it has '
                                f'{", ".join(root.name for root in roots)}')
        record = matches[0]
    elif len(roots) == 1 and roots[0].children:
        record = roots[0]
    else:
        # Several 01 records (or bare 05 fields) form one record, unless they redefine each other.
        record = Item(level=0, name='RECORD', line=roots[0].line, children=[root for root in roots
                                                                              if not root.redefines] or roots)
        if any(root.redefines for root in roots) and len(record.children) == 1:
            record = record.children[0]
    _resolve(record, {})
    return record


def _resolve(item: Item, names: dict[str, Item], depending_allowed=True):
    _classify(item)
    names[item.name.upper()] = item
    if item.children:
        if item.picture:
            raise CopybookFault(f'Line {item.line}: group {item.name} cannot have a PIC clause')
        total = 0
        siblings: dict[str, Item] = {}
        for child in item.children:
            if child.depending_on and child is not item.children[-1] and not _tail(item.children, child):
                raise CopybookFault(f'Line {child.line}: OCCURS DEPENDING ON {child.name} must be the last field of its record')
            _resolve(child, names)
            if child.depending_on and child.depending_on.upper() not in names:
                raise CopybookFault(f'Line {child.line}: {child.name} depends on {child.depending_on}, '
                                    'which must be defined before it')
            if child.redefines:
                target = siblings.get(child.redefines.upper())
                if target is None:
                    raise CopybookFault(f'Line {child.line}: {child.name} redefines {child.redefines}, '
                                        'which is not an earlier field at the same level')
                child.redefines = target.name
                grow = child.size * child.occurs - target.size * target.occurs
                if grow > 0:
                    total += grow
                    target.extra = grow  # type: ignore[attr-defined]
            else:
                total += child.size * child.occurs
            siblings[child.name.upper()] = child
        item.size = total
    elif not item.picture and item.level not in (0,):
        raise CopybookFault(f'Line {item.line}: {item.name} needs a PIC clause or subordinate fields')


def _tail(children, child):
    # Fields after a variable table may only redefine nothing and be FILLER-free; COBOL forbids them.
    return all(other.redefines for other in children[children.index(child) + 1:])


def describe(item: Item, offset=0, prefix=''):
    out = []
    for child in item.children:
        path = f'{prefix}{child.name}'
        entry = {'name': child.name, 'path': path, 'level': child.level, 'offset': offset,
                 'length': child.size, 'type': child.kind}
        if child.picture:
            entry['picture'] = child.picture
            entry['usage'] = child.usage
        if child.kind in ('zoned', 'packed', 'binary'):
            entry.update(digits=child.digits, scale=child.scale, signed=child.signed)
        if child.occurs > 1 or child.depending_on:
            entry['occurs'] = child.occurs
            if child.depending_on:
                entry.update(occursMin=child.occurs_min, dependingOn=child.depending_on)
        if child.redefines:
            entry['redefines'] = child.redefines
        if child.conditions:
            entry['conditions'] = [name for name, _ in child.conditions]
        out.append(entry)
        if child.children:
            out.extend(describe(child, offset, f'{path}.'))
        if not child.redefines:
            offset += child.size * child.occurs
    return out


# ------------------------------------------------------------------ codecs

class _Codec:
    def __init__(self, cfg: dict):
        name = str(cfg.get('copybookEncoding') or 'cp037').strip().lower()
        if name not in ENCODINGS:
            raise CopybookFault(f'Encoding {name!r} is not supported; use one of {", ".join(sorted(set(ENCODINGS.values())))}')
        self.encoding = ENCODINGS[name]
        self.ebcdic = self.encoding.startswith('cp') and self.encoding not in ('cp1252',)
        self.format = str(cfg.get('copybookRecordFormat') or 'fixed').strip().lower()
        if self.format not in ('fixed', 'rdw', 'lines'):
            raise CopybookFault('Record format must be fixed, rdw or lines')
        if self.format == 'lines' and self.ebcdic:
            raise CopybookFault('Text lines need an ASCII or UTF-8 encoding; EBCDIC data uses fixed or rdw records')
        self.trim = _bool(cfg.get('copybookTrimText'), True)
        self.decimals = str(cfg.get('copybookDecimals') or 'text').strip().lower()
        if self.decimals not in ('text', 'number'):
            raise CopybookFault('Decimals must be text or number')
        self.include_filler = _bool(cfg.get('copybookIncludeFiller'), False)
        self.include_redefines = _bool(cfg.get('copybookIncludeRedefines'), True)
        self.strict = _bool(cfg.get('copybookStrictNumbers'), True)
        self.space = ' '.encode(self.encoding)
        self.zero = '0'.encode(self.encoding)

    # ---------------------------------------------------------- parse side
    def parse_all(self, layout: Item, data):
        data = self._bytes(data)
        records, position, index = [], 0, 0
        while position < len(data):
            index += 1
            if index > MAX_RECORDS:
                raise CopybookFault(f'More than {MAX_RECORDS} records', fault_type='COPYBOOK_PARSE')
            if self.format == 'rdw':
                if len(data) - position < 4:
                    raise self._fault(index, position, 'incomplete record descriptor word')
                length = int.from_bytes(data[position:position + 2], 'big')
                if length < 4 or position + length > len(data):
                    raise self._fault(index, position, f'record descriptor word gives length {length}')
                chunk, position = data[position + 4:position + length], position + length
            elif self.format == 'lines':
                end = data.find(b'\n', position)
                end = len(data) if end < 0 else end
                chunk = data[position:end].rstrip(b'\r')
                position = end + 1
                if not chunk.strip():
                    continue
                if len(chunk) < layout.size:  # Text editors strip trailing spaces.
                    chunk = chunk + self.space * (layout.size - len(chunk))
            else:
                chunk = data[position:]
            try:
                value, used = self._group(layout, chunk, 0, {}, index)
            except CopybookFault:
                raise
            except (ValueError, IndexError) as exc:
                raise self._fault(index, position, str(exc)) from None
            if self.format == 'fixed':
                if used == 0:
                    raise self._fault(index, position, 'the layout has no length')
                if used > len(chunk):
                    raise self._fault(index, position, f'needs {used} bytes but only {len(chunk)} remain')
                position += used
            records.append(value)
        return {'records': records, 'recordCount': len(records), 'recordLength': layout.size,
                'recordName': layout.name, 'bytes': len(data)}

    def _bytes(self, data) -> bytes:
        if isinstance(data, dict):
            data = data.get('payload', data.get('data', data.get('content')))
        if isinstance(data, (bytes, bytearray, memoryview)):
            raw = bytes(data)
        elif isinstance(data, str):
            if self.format == 'lines' and not self.ebcdic:
                raw = data.encode(self.encoding)
            else:
                try:
                    raw = base64.b64decode(''.join(data.split()), validate=True)
                except (binascii.Error, ValueError):
                    raise CopybookFault('Mainframe data must be base64 text or bytes (read the file in binary mode)',
                                        fault_type='COPYBOOK_PARSE') from None
        elif data is None:
            raw = b''
        else:
            raise CopybookFault('Mainframe data must be base64 text or bytes', fault_type='COPYBOOK_PARSE')
        if len(raw) > MAX_BYTES:
            raise CopybookFault(f'Data is larger than {MAX_BYTES // 1048576} MB', fault_type='COPYBOOK_PARSE')
        return raw

    def _fault(self, record, position, message, field_name=''):
        where = f' field {field_name}' if field_name else ''
        return CopybookFault(f'Record {record} at byte {position}{where}: {message}', fault_type='COPYBOOK_PARSE',
                             details={'record': record, 'offset': position, 'field': field_name})

    def _count(self, item: Item, scope: dict, record: int):
        if not item.depending_on:
            return item.occurs
        value = scope.get(item.depending_on.upper())
        if not isinstance(value, int) or not item.occurs_min <= value <= item.occurs:
            raise CopybookFault(f'Record {record}: {item.depending_on} = {value!r} is outside OCCURS '
                                f'{item.occurs_min} TO {item.occurs} of {item.name}', fault_type='COPYBOOK_PARSE')
        return value

    def _group(self, item: Item, data: bytes, offset: int, scope: dict, record: int):
        result = {}
        start = offset
        for child in item.children:
            at = offset
            if child.redefines:
                at = self._starts[id(child)] if hasattr(self, '_starts') and id(child) in self._starts else None
            count = self._count(child, scope, record)
            if child.redefines:
                base = result.get('__offsets__', {}).get(child.redefines.upper())
                at = base if base is not None else offset
            values, cursor = [], at
            for _ in range(count):
                try:
                    if child.children:
                        value, used = self._group(child, data, cursor, scope, record)
                    else:
                        value, used = self._field(child, data, cursor, record), child.size
                except CopybookFault:
                    if not child.redefines:
                        raise
                    value, used = None, child.size
                values.append(value)
                cursor += used
            result.setdefault('__offsets__', {})[child.name.upper()] = at
            if not child.redefines:
                offset = cursor
            if child.filler and not self.include_filler:
                continue
            if child.redefines and not self.include_redefines:
                continue
            value = values if (child.occurs > 1 or child.depending_on) else values[0]
            if not child.children and not child.filler:
                scope[child.name.upper()] = value
            key = child.name
            if child.filler:
                key = f'FILLER_{at - start}'
            result[key] = value
            for name, accepted in child.conditions:
                result[name] = _matches(value, accepted)
        result.pop('__offsets__', None)
        return result, offset - start

    def _field(self, item: Item, data: bytes, offset: int, record: int):
        chunk = data[offset:offset + item.size]
        if len(chunk) < item.size:
            raise self._fault(record, offset, f'needs {item.size} bytes but only {len(chunk)} remain', item.name)
        if item.kind == 'text':
            text = decode_received(chunk, self.encoding)
            return text.rstrip(' \x00') if self.trim else text
        if item.kind == 'zoned' and chunk.strip(self.space + b'\x00') == b'':
            return None  # Spaces or low-values: the number was never set.
        try:
            if item.kind == 'packed':
                return self._number(_unpack(chunk, item.signed), item)
            if item.kind == 'binary':
                number = int.from_bytes(chunk, 'big', signed=item.signed)
                return self._number(number, item)
            return self._number(self._unzone(chunk, item), item)
        except ValueError as exc:
            if not self.strict:
                return None
            raise self._fault(record, offset, f'{exc} (bytes {chunk.hex(" ").upper()})', item.name) from None

    def _unzone(self, chunk: bytes, item: Item) -> int:
        negative = False
        if item.sign_separate:
            sign_byte = chunk[:1] if item.sign_leading else chunk[-1:]
            chunk = chunk[1:] if item.sign_leading else chunk[:-1]
            sign = sign_byte.decode(self.encoding)
            if sign not in '+-':
                raise ValueError(f'separate sign is {sign!r}, not + or -')
            negative = sign == '-'
            text = chunk.decode(self.encoding)
        elif self.ebcdic:
            digits = []
            for position, byte in enumerate(chunk):
                zone, digit = byte >> 4, byte & 0x0F
                carries = item.signed and position == (0 if item.sign_leading else len(chunk) - 1)
                if digit > 9 or (zone != 0xF and not (carries and zone in (0xC, 0xD, 0xA, 0xB, 0xE))):
                    if byte == 0x40 and not self.strict:
                        digit = 0
                    else:
                        raise ValueError('not a zoned decimal')
                if carries and zone in (0xD, 0xB):
                    negative = True
                digits.append(str(digit))
            text = ''.join(digits)
        else:
            text = chunk.decode(self.encoding)
            if item.signed:
                index = 0 if item.sign_leading else len(text) - 1
                marker = text[index]
                if marker in _ASCII_NEGATIVE:
                    negative, digit = True, str(_ASCII_NEGATIVE.index(marker))
                elif marker in _ASCII_POSITIVE:
                    digit = str(_ASCII_POSITIVE.index(marker))
                elif marker.isdigit():
                    digit = marker
                elif marker == 'p' or 'p' <= marker <= 'y':  # Micro Focus/ASCII-negative convention.
                    negative, digit = True, str(ord(marker) - ord('p'))
                else:
                    raise ValueError('not a signed zoned decimal')
                text = text[:index] + digit + text[index + 1:]
        if not text.isdigit():
            raise ValueError('not a zoned decimal')
        number = int(text)
        return -number if negative else number

    def _number(self, number: int, item: Item):
        if item.scale <= 0:
            return number * (10 ** -item.scale) if item.scale else number
        value = Decimal(number).scaleb(-item.scale, _EXACT)
        return float(value) if self.decimals == 'number' else format(value, 'f')

    # --------------------------------------------------------- render side
    def render_all(self, layout: Item, records):
        if isinstance(records, dict) and isinstance(records.get('records'), list):
            records = records['records']
        if isinstance(records, dict):
            records = [records]
        if not isinstance(records, list):
            raise CopybookFault('Records must be a list of objects', fault_type='COPYBOOK_RENDER')
        if len(records) > MAX_RECORDS:
            raise CopybookFault(f'More than {MAX_RECORDS} records', fault_type='COPYBOOK_RENDER')
        output = bytearray()
        for index, value in enumerate(records, 1):
            if not isinstance(value, dict):
                raise CopybookFault(f'Record {index} must be an object', fault_type='COPYBOOK_RENDER')
            body = bytearray()
            self._render_group(layout, value, body, {}, index, layout.name)
            if self.format == 'rdw':
                if len(body) + 4 > 32767:
                    raise CopybookFault(f'Record {index} is longer than 32,763 bytes', fault_type='COPYBOOK_RENDER')
                output += (len(body) + 4).to_bytes(2, 'big') + b'\x00\x00' + body
            elif self.format == 'lines':
                output += body + b'\n'
            else:
                output += body
            if len(output) > MAX_BYTES:
                raise CopybookFault(f'Output is larger than {MAX_BYTES // 1048576} MB', fault_type='COPYBOOK_RENDER')
        data = bytes(output)
        result = {'payload': base64.b64encode(data).decode('ascii'), 'bytes': len(data), 'recordCount': len(records),
                  'recordLength': layout.size}
        if self.format == 'lines':
            result['text'] = data.decode(self.encoding)
        return result

    def _render_group(self, item: Item, value, out: bytearray, scope: dict, record: int, path: str):
        if value is None:
            value = {}
        if not isinstance(value, dict):
            raise CopybookFault(f'Record {record}: {path} must be an object', fault_type='COPYBOOK_RENDER')
        starts: dict[str, int] = {}
        for child in item.children:
            name = f'{path}.{child.name}'
            given = _lookup(value, child.name)
            if child.redefines:
                original = _lookup(value, child.redefines)
                if given is None or (original is not None and original != {} and original != []):
                    continue
                # Overwrite the bytes of the field it redefines.
                start = starts[child.redefines.upper()]
                piece = bytearray()
                self._render_occurrences(child, given, piece, scope, record, name)
                end = start + len(piece)
                if end > len(out):
                    out.extend(self.space * (end - len(out)))
                out[start:end] = piece
                continue
            starts[child.name.upper()] = len(out)
            self._render_occurrences(child, given, out, scope, record, name)

    def _render_occurrences(self, child: Item, given, out: bytearray, scope: dict, record: int, path: str):
        if child.depending_on:
            items = given if isinstance(given, list) else ([] if given is None else [given])
            count = len(items)
            if not child.occurs_min <= count <= child.occurs:
                raise CopybookFault(f'Record {record}: {path} has {count} entries; OCCURS allows '
                                    f'{child.occurs_min} to {child.occurs}', fault_type='COPYBOOK_RENDER')
            counter = scope.get(child.depending_on.upper())
            if counter is not None and counter != count:
                raise CopybookFault(f'Record {record}: {child.depending_on} is {counter} but {path} has {count} entries',
                                    fault_type='COPYBOOK_RENDER')
        elif child.occurs > 1:
            items = given if isinstance(given, list) else ([] if given is None else [given])
            if len(items) > child.occurs:
                raise CopybookFault(f'Record {record}: {path} has {len(items)} entries; OCCURS {child.occurs} allows fewer',
                                    fault_type='COPYBOOK_RENDER')
            items = list(items) + [None] * (child.occurs - len(items))
        else:
            items = [given]
        for position, entry in enumerate(items):
            label = f'{path}[{position + 1}]' if (child.occurs > 1 or child.depending_on) else path
            if child.children:
                self._render_group(child, entry, out, scope, record, label)
            else:
                out += self._encode(child, entry, record, label)
                if not child.filler and entry is not None:
                    scope[child.name.upper()] = entry if not isinstance(entry, str) or not entry.strip().lstrip('-').isdigit() else int(entry)

    def _encode(self, item: Item, value, record: int, path: str) -> bytes:
        if item.kind == 'text':
            text = '' if value is None else str(value)
            try:
                data = text.encode(self.encoding)
            except UnicodeEncodeError as exc:
                raise CopybookFault(f'Record {record}: {path} has the character {text[exc.start]!r}, which {self.encoding} cannot store',
                                    fault_type='COPYBOOK_RENDER') from None
            if len(data) > item.size:
                raise CopybookFault(f'Record {record}: {path} is {len(data)} bytes; PIC allows {item.size}',
                                    fault_type='COPYBOOK_RENDER')
            return data + self.space * (item.size - len(data))
        number = self._scaled(item, value, record, path)
        limit = 10 ** item.digits
        if abs(number) >= limit:
            raise CopybookFault(f'Record {record}: {path} = {value} has more than {item.digits} digits',
                                fault_type='COPYBOOK_RENDER')
        if number < 0 and not item.signed:
            raise CopybookFault(f'Record {record}: {path} = {value} is negative but the field is unsigned',
                                fault_type='COPYBOOK_RENDER')
        if item.kind == 'packed':
            return _pack(number, item.digits, item.signed, item.size)
        if item.kind == 'binary':
            return number.to_bytes(item.size, 'big', signed=item.signed)
        digits = str(abs(number)).rjust(item.digits, '0')
        if item.sign_separate and item.signed:
            sign = '-' if number < 0 else '+'
            text = sign + digits if item.sign_leading else digits + sign
            return text.encode(self.encoding)
        if not item.signed:
            return digits.encode(self.encoding)
        index = 0 if item.sign_leading else len(digits) - 1
        if self.ebcdic:
            data = bytearray(digits.encode(self.encoding))
            data[index] = (0xD0 if number < 0 else 0xC0) | int(digits[index])
            return bytes(data)
        marker = (_ASCII_NEGATIVE if number < 0 else _ASCII_POSITIVE)[int(digits[index])]
        return (digits[:index] + marker + digits[index + 1:]).encode(self.encoding)

    def _scaled(self, item: Item, value, record: int, path: str) -> int:
        if value is None or value == '':
            return 0
        if isinstance(value, bool):
            raise CopybookFault(f'Record {record}: {path} must be a number', fault_type='COPYBOOK_RENDER')
        try:
            number = Decimal(str(value).strip())
        except InvalidOperation:
            raise CopybookFault(f'Record {record}: {path} = {str(value)[:40]!r} is not a number',
                                fault_type='COPYBOOK_RENDER') from None
        if not number.is_finite() or abs(number.adjusted()) > 100 and number:
            raise CopybookFault(f'Record {record}: {path} = {str(value)[:40]} does not fit the field', fault_type='COPYBOOK_RENDER')
        scaled = number.scaleb(item.scale, _EXACT)
        if scaled != scaled.to_integral_value():
            raise CopybookFault(f'Record {record}: {path} = {value} has more than {max(item.scale, 0)} decimal places',
                                fault_type='COPYBOOK_RENDER')
        return int(scaled)


def _lookup(value: dict, name: str):
    if name in value:
        return value[name]
    upper = name.upper()
    for key, item in value.items():
        if str(key).upper() == upper:
            return item
    return None


def _matches(value, accepted):
    def compare(candidate):
        if isinstance(candidate, tuple):
            low, high = candidate
            try:
                return Decimal(str(low)) <= Decimal(str(value)) <= Decimal(str(high))
            except (InvalidOperation, TypeError):
                return str(low) <= str(value) <= str(high)
        if isinstance(value, str) and isinstance(candidate, str):
            return value.rstrip() == candidate.rstrip()
        try:
            return Decimal(str(value)) == Decimal(str(candidate))
        except (InvalidOperation, TypeError):
            return str(value) == str(candidate)
    if isinstance(value, list):
        return [any(compare(candidate) for candidate in accepted) for value in value]  # noqa: B020
    return any(compare(candidate) for candidate in accepted)


def _unpack(chunk: bytes, signed: bool) -> int:
    digits = []
    for byte in chunk[:-1]:
        high, low = byte >> 4, byte & 0x0F
        if high > 9 or low > 9:
            raise ValueError('not a packed decimal')
        digits.append(high)
        digits.append(low)
    last = chunk[-1]
    high, sign = last >> 4, last & 0x0F
    if high > 9 or sign < 0x0A:
        raise ValueError('not a packed decimal')
    digits.append(high)
    number = int(''.join(map(str, digits)) or '0')
    return -number if sign in (0x0B, 0x0D) else number


def _pack(number: int, digits: int, signed: bool, size: int) -> bytes:
    text = str(abs(number)).rjust(size * 2 - 1, '0')
    sign = (0x0D if number < 0 else 0x0C) if signed else 0x0F
    nibbles = [int(ch) for ch in text] + [sign]
    return bytes((nibbles[i] << 4) | nibbles[i + 1] for i in range(0, len(nibbles), 2))


def _bool(value, default):
    if value is None or value == '':
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('true', 'yes', '1', 'on')
