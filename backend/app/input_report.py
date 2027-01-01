"""Every error of an input in one report, for the parse and render activities and DataCompose.

A parser stops at the first mistake, so a sender had to correct one error per
run. These functions run after the normal parser or validator refused an input.
They read on behind each mistake and return all of them with their place.
Nothing here changes what an activity accepts.
"""
from __future__ import annotations

import json
import math
import re
import time
from bisect import bisect_right
from datetime import date, datetime, time as clock
from decimal import Decimal
from uuid import UUID

from .faults import MinaFault
from .text_safety import XML_ILLEGAL

LIMIT = 1000  # errors collected for one input
SHOWN = 100  # errors written in the message; details.errors has all
LONGEST = 500  # characters of one error
SCAN_LIMIT = 4_000_000  # characters that are read again to find more than the first error
REPAIR_LIMIT = 20_000  # XML elements
REPAIR_SECONDS = 3.0


class InputErrors(MinaFault):
    """The input has one or more errors; ``errors`` has one text for each."""

    def __init__(self, message, errors, **options):
        super().__init__(message, details={'errors': errors, 'errorCount': len(errors)}, **options)
        self.errors = errors


class ValueErrors(InputErrors, ValueError):
    """The same report for callers that catch ValueError, such as DataCompose."""


class Enough(Exception):
    """The report is full."""


def _line(text):
    text = ' '.join(str(text).split())
    return text if len(text) <= LONGEST else text[:LONGEST - 1] + '…'


def report(title, errors, *, fault_type, cause=None, note='', kind=InputErrors):
    """The fault for ``errors``. One error stays one line; more become a numbered list."""
    full = len(errors) >= LIMIT
    errors = [_line(error) for error in errors[:LIMIT]]
    if len(errors) == 1:
        message = f'{title}: {errors[0]}' if title else errors[0]
    else:
        count = f'{"at least " if full else ""}{len(errors)} errors'
        message = f'{title}: {count}' if title else f'The input has {count}'
        message += ''.join(f'\n{number}. {error}' for number, error in enumerate(errors[:SHOWN], 1))
        if len(errors) > SHOWN:
            message += f'\n… and {len(errors) - SHOWN} more. The fault details have the complete list.'
    return kind(message + (f'\n{note}' if note else ''), errors, fault_type=fault_type, cause=cause)


def value_report(title, errors):
    """A ValueError for several errors; its fault type stays ValueError, as for one error."""
    return report(title, errors, fault_type='ValueError', kind=ValueErrors)


class _Places:
    def __init__(self, text):
        self.starts = [0] + [found.end() for found in re.finditer('\r\n|\r|\n', text)]

    def at(self, position):
        line = bisect_right(self.starts, position)
        return f'Line {line}, column {position - self.starts[line - 1] + 1}'

    def line(self, position):
        return bisect_right(self.starts, position)


def _quoted(text, length=40):
    text = ' '.join(str(text).split())
    return '"' + (text if len(text) <= length else text[:length - 1] + '…') + '"'


# ------------------------------------------------------------------ JSON
_JSON_SPACE = re.compile(r'[ \t\r\n]*')
_JSON_NUMBER = re.compile(r'-?(?:0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?')
_JSON_WORD = re.compile(r'[^\s,:\[\]{}"\']+')
_JSON_WORDS = re.compile(r'[^,:\[\]{}"\r\n]+')
_JSON_PLAIN = re.compile(r'[^"\'\\\x00-\x1f]+')
_JSON_LITERALS = {'true': True, 'false': False, 'null': None}
_JSON_ESCAPES = {'"': '"', '\\': '\\', '/': '/', 'b': '\b', 'f': '\f', 'n': '\n', 'r': '\r', 't': '\t'}
_JSON_ALMOST = {'none': 'null', 'nil': 'null', 'undefined': 'null', 'true': 'true', 'false': 'false', 'null': 'null'}
JSON_DEPTH = 250


class JsonReader:
    """Reads JSON text past its mistakes.

    ``errors``   one text for each mistake, in document order
    ``value``    the value as far as it could be read
    ``unknown``  paths whose value could not be read
    ``certain``  False when a missing bracket or quotation mark leaves the structure open
    """

    def __init__(self, text, duplicates='last wins', number=None):
        self.text, self.duplicates, self.number = text, duplicates, number
        self.pos, self.errors, self.unknown, self.certain, self.value = 0, [], set(), True, None
        self._places, self._open, self._marked = _Places(text), [], set()
        try:
            self.value = self._value((), 0)
            self._space()
            if self.pos < len(text):
                self.certain = False
                self._error(self.pos, f'{_quoted(text[self.pos:self.pos + 60], 20)} follows after the end of the JSON value; '
                                      'remove it, or check for a closing bracket too many before it')
        except Enough:
            self.certain = False

    def _error(self, position, message):
        if position in self._marked:
            return  # one mistake, seen twice
        self._marked.add(position)
        self.errors.append(f'{self._places.at(position)}: {message}')
        if len(self.errors) >= LIMIT:
            raise Enough

    def _space(self):
        while True:
            self.pos = _JSON_SPACE.match(self.text, self.pos).end()
            if self.text.startswith(('//', '/*'), self.pos):
                self._error(self.pos, 'JSON has no comments; remove it')
                end = self.text.find('\n' if self.text[self.pos + 1] == '/' else '*/', self.pos + 2)
                self.pos = len(self.text) if end < 0 else end + (1 if self.text[self.pos + 1] == '/' else 2)
                continue
            if self.pos < len(self.text) and (self.text[self.pos].isspace() or self.text[self.pos] == '\ufeff'):
                self._error(self.pos, f'the character U+{ord(self.text[self.pos]):04X} is not allowed between values; use a normal space')
                self.pos += 1
                continue
            return

    def _peek(self):
        self._space()
        return self.text[self.pos] if self.pos < len(self.text) else ''

    def _missing(self, path, message):
        self._error(self.pos, message)
        self.unknown.add(path)
        return None

    def _value(self, path, depth):
        char = self._peek()
        where = f' for {_quoted(path[-1])}' if path and isinstance(path[-1], str) else ''
        if not char:
            return self._missing(path, f'the text ends where a value{where} is expected')
        if char in ',:]}':
            return self._missing(path, f'a value{where} is missing before "{char}"')
        if char in '{[':
            if depth >= JSON_DEPTH:
                raise Enough
            return self._object(path, depth + 1) if char == '{' else self._array(path, depth + 1)
        if char in '"\'':
            return self._string()
        return self._scalar(path)

    def _scalar(self, path):
        start = self.pos
        number = _JSON_NUMBER.match(self.text, start)
        word = _JSON_WORD.match(self.text, start)[0]
        if word in _JSON_LITERALS:
            self.pos += len(word)
            return _JSON_LITERALS[word]
        if number and number.end() == start + len(word):
            self.pos = number.end()
            try:
                if number[1] is None and number[2] is None:
                    return int(word)
                value = self.number(word) if self.number else float(word)
                if isinstance(value, float) and not math.isfinite(value):
                    raise ValueError
                return value
            except ValueError:
                self._error(start, f'the number {_quoted(word)} is too large')
                self.unknown.add(path)
                return None
        self.unknown.add(path)
        plain = word.lstrip('+-').lower()
        if plain in ('nan', 'infinity', 'inf'):
            message = f'{word} is not permitted: Non-finite JSON numbers are not permitted; use null or a number'
        elif plain in _JSON_ALMOST:
            message = f'{word} must be written {_JSON_ALMOST[plain]}'
        elif re.match(r'[+-]?\.?[0-9]', word):
            message = f'{_quoted(word)} is not a valid JSON number'
            if re.match(r'[+-]?0[0-9]', word):
                message += '; remove the leading zero, or write it as text in double quotation marks'
        else:
            word = _JSON_WORDS.match(self.text, start)[0].rstrip()
            message = f'the text {_quoted(word)} must be in double quotation marks'
            word = word or self.text[start]
        self.pos = start + len(word)
        self._error(start, message)
        return None

    def _string(self):
        text, start, quote = self.text, self.pos, self.text[self.pos]
        if quote == "'":
            self._error(start, 'text must be in double quotation marks, not single ones')
        self.pos += 1
        parts = []
        while True:
            plain = _JSON_PLAIN.match(text, self.pos)
            if plain:
                parts.append(plain[0])
                self.pos = plain.end()
            char = text[self.pos:self.pos + 1]
            if char == quote:
                self.pos += 1
                value = ''.join(parts)
                if re.search('[\ud800-\udbff][\udc00-\udfff]', value):  # an emoji written as two escapes
                    value = value.encode('utf-16-le', 'surrogatepass').decode('utf-16-le', 'surrogatepass')
                return value
            if char in ('"', "'") and char:
                parts.append(char)
                self.pos += 1
            elif char == '\\':
                self._escape(parts)
            elif not char or char in '\r\n' and self._ends_line():
                self.certain = False
                self._error(start, f'the text {_quoted("".join(parts), 30)} has no closing quotation mark')
                value = ''.join(parts).rstrip()
                if value.endswith(','):  # "name": "Anna,  - the comma belongs to the JSON
                    self.pos = text.rfind(',', start, self.pos)
                    return value[:-1]
                return value
            else:
                name = {'\n': 'a line break', '\r': 'a line break', '\t': 'a tab'}.get(char, f'the control character U+{ord(char):04X}')
                written = {'\n': '\\n', '\r': '\\r', '\t': '\\t'}.get(char, f'\\u{ord(char):04x}')
                self._error(self.pos, f'text has {name}; write it as {written}')
                parts.append(char)
                self.pos += 2 if text.startswith('\r\n', self.pos) else 1

    def _ends_line(self):
        """Whether the quotation mark is missing at this line end: the next line starts like JSON."""
        return not re.match(r'\s*[^\s"{}\[\]]', self.text[self.pos:self.pos + 400])

    def _escape(self, parts):
        code = self.text[self.pos + 1:self.pos + 2]
        if code == 'u':
            digits = self.text[self.pos + 2:self.pos + 6]
            if re.fullmatch('[0-9a-fA-F]{4}', digits):
                parts.append(chr(int(digits, 16)))
                self.pos += 6
                return
            self._error(self.pos, '\\u needs four hexadecimal digits, for example \\u00e9')
        elif code in _JSON_ESCAPES and code:
            parts.append(_JSON_ESCAPES[code])
            self.pos += 2
            return
        else:
            self._error(self.pos, f'\\{code} is not a JSON escape; write a backslash as \\\\')
        parts.append('\\')
        self.pos += 1

    def _closed(self, closing, opened, other):
        """Whether the container ends here. Reports a missing or wrong closing bracket."""
        char = self._peek()
        name = f'"{self.text[opened]}" of line {self._places.line(opened)}'
        if char == closing:
            self.pos += 1
            return True
        if not char:
            self.certain = False
            self._error(opened, f'"{self.text[opened]}" is never closed; "{closing}" is missing')
            return True
        if char == other:
            self.certain = False
            self._error(self.pos, f'"{closing}" is expected, which closes {name}, but "{other}" was found')
            waiting = self._open[:-1].count('{' if other == '}' else '[')
            if not waiting or waiting == 1 and re.match(r'\s*,', self.text[self.pos + 1:self.pos + 200]):
                self.pos += 1  # a wrong bracket: the outer value goes on after it
            return True
        return False

    def _comma(self, closing, previous, item):
        char = self._peek()
        if char != ',':
            if char and char not in '}]':
                self._error(self.pos, f'a comma is missing before this {item}')
            return
        comma = self.pos
        self.pos += 1
        if self._peek() == closing:
            self._error(comma, f'remove the comma before "{closing}"')

    def _object(self, path, depth):
        opened, result = self.pos, {}
        self._open.append('{')
        self.pos += 1
        while not self._closed('}', opened, ']'):
            start, char = self.pos, self.text[self.pos]
            if char == ',':
                self._error(start, 'there is a comma too many')
                self.pos += 1
                continue
            if char in '"\'':
                key = self._string()
            elif char == ':':
                key = None
                self._error(start, 'the property name is missing')
            elif char in '{[':
                self._error(start, 'a property name is missing before this value')
                self._value((*path, ''), depth)
                self._comma('}', start, 'property')
                continue
            else:
                key = _JSON_WORD.match(self.text, start)[0].split('=', 1)[0] or self.text[start]
                self.pos += len(key)
                self._error(start, f'the property name {_quoted(key)} must be in double quotation marks')
            char = self._peek()
            inner = (*path, key if key is not None else '')
            if char == ':':
                self.pos += 1
                value = self._value(inner, depth)
            elif not char or char in ',}]':
                value = self._missing(inner, f'the property {_quoted(key)} has no value')
            else:
                self._error(self.pos, f'a colon is missing after the property name {_quoted(key)}')
                self.pos += char == '='
                value = self._value(inner, depth)
            if key is not None:
                if key in result:
                    if self.duplicates == 'error':
                        self._error(start, f'Duplicate JSON key: {key}')
                    if self.duplicates != 'first wins':
                        result[key] = value
                else:
                    result[key] = value
            self._comma('}', start, 'property')
            if self.pos == start:
                self.pos += 1
        self._open.pop()
        return result

    def _array(self, path, depth):
        opened, result = self.pos, []
        self._open.append('[')
        self.pos += 1
        while not self._closed(']', opened, '}'):
            start, char = self.pos, self.text[self.pos]
            if char == ',':
                self._error(start, 'there is a comma too many')
                self.pos += 1
                continue
            if char == ':':
                self._error(start, 'a list has values only, without names; remove the colon')
                self.pos += 1
                continue
            result.append(self._value((*path, len(result)), depth))
            self._comma(']', start, 'item')
            if self.pos == start:
                self.pos += 1
        self._open.pop()
        return result


def json_reader(text, **options):
    """A :class:`JsonReader`, or None when the text is too large to be read again."""
    return JsonReader(text, **options) if len(text) <= SCAN_LIMIT else None


def json_value_errors(value):
    """Everything in ``value`` that JSON cannot hold, with its path."""
    errors, parents = [], []

    def add(path, message):
        errors.append(f'{path_text(path)}: {message}')
        if len(errors) >= LIMIT:
            raise Enough

    def walk(item, path):
        if item is None or isinstance(item, (str, bool, int, bytes, bytearray, memoryview, datetime, date, clock, UUID)):
            return
        if isinstance(item, (float, Decimal)):
            if not (item.is_finite() if isinstance(item, Decimal) else math.isfinite(item)):
                add(path, f'{item} is not a number that JSON can hold')
        elif isinstance(item, (dict, list, tuple)):
            if any(item is parent for parent in parents):
                return add(path, 'the value contains itself')
            if len(parents) >= JSON_DEPTH:
                return None
            parents.append(item)
            for key, child in item.items() if isinstance(item, dict) else enumerate(item):
                if isinstance(item, dict) and not (key is None or isinstance(key, (str, int, float, bool))):
                    add(path, f'a {type(key).__name__} cannot be a JSON property name')
                walk(child, (*path, key))
            parents.pop()
        else:
            add(path, f'a {type(item).__name__} value cannot be written as JSON')
    try:
        walk(value, ())
    except Enough:
        pass
    return errors


def path_text(path):
    return '.'.join(map(str, path)) or '$'


# ------------------------------------------------------------------- XML
_TAG_NAME = re.compile(r'[^\s<>/=\'"&]+')
_SPACE = re.compile(r'\s*')
_REFERENCE = re.compile(r'&(?:#([0-9]+)|#[xX]([0-9a-fA-F]+)|([^\s&;<>"\'#=]+));')
_ENTITIES = frozenset(('amp', 'lt', 'gt', 'quot', 'apos'))
_DECLARATION = re.compile(r'''<\?xml\s+version\s*=\s*(?:"1\.[0-9]*"|'1\.[0-9]*')(?:\s+encoding\s*=\s*(?:"[A-Za-z][\w.-]*"|'[A-Za-z][\w.-]*'))?'''
                          r'''(?:\s+standalone\s*=\s*(?:"(?:yes|no)"|'(?:yes|no)'))?\s*\?>''')
_MARKUP = re.compile(r'<|&|\]\]>')


class XmlReader:
    """Reads XML text past its mistakes.

    ``errors``    one text for each mistake, in document order
    ``repaired``  the text with the clear mistakes corrected on the same lines, or None when the structure is open
    ``root``      the name of the root element as written
    ``strict``    also report characters that XML 1.0 does not allow (Parse XML accepts them)
    """

    def __init__(self, text, strict=False):
        from .data_formats import xml_element_name
        self._name = xml_element_name
        self.text, self.strict = text, strict
        self._found, self._edits, self._certain, self.root = [], [], True, None
        self._places = _Places(text)
        self._stack, self._ended, self._outside = [], False, False
        try:
            self._read()
        except Enough:
            self._certain = False
        self._found.sort(key=lambda item: item[0])
        self.errors = [message for _, message in self._found]
        self.repaired = self._repair() if self._certain else None

    def _error(self, position, message, edit=None):
        self._found.append((position, f'{self._places.at(position)}: {message}'))
        if edit and not self._stack and edit[2].startswith(('&', ']')):
            self._certain = False  # text outside the root element cannot be repaired
        elif edit:
            self._edits.append(edit)
        if len(self._found) >= LIMIT:
            raise Enough

    def _repair(self):
        parts, position = [], 0
        for start, end, replacement in sorted(self._edits):
            if start < position:
                continue
            parts += [self.text[position:start], replacement]
            position = end
        return ''.join(parts) + self.text[position:]

    def _plain(self, start, end):
        """Checks the characters between two markups."""
        if self.strict:
            for found in XML_ILLEGAL.finditer(self.text, start, end):
                self._error(found.start(), f'the character U+{ord(found[0]):04X} is not allowed in XML 1.0', (found.start(), found.end(), '?'))
        if not self._stack and not self._outside and (rest := self.text[start:end].strip('\ufeff \t\r\n')):
            self._outside = True
            self._certain = False
            place = start + self.text[start:end].index(rest[0])
            self._error(place, f'the text {_quoted(rest, 30)} is {"after the end of" if self._ended else "before"} the root element')

    def _read(self):
        text, position = self.text, 0
        if text.startswith('\ufeff'):
            position = 1
        start_of_document = position
        while True:
            found = _MARKUP.search(text, position)
            self._plain(position, found.start() if found else len(text))
            if not found:
                break
            at = found.start()
            if found[0] == '&':
                position = self._reference(at, 'text')
            elif found[0] == ']]>':
                self._error(at, 'the text "]]>" must be written as "]]&gt;"', (at, at + 3, ']]&gt;'))
                position = at + 3
            elif text.startswith('<!--', at):
                position = self._until(at, '<!--', '-->', 'comment')
            elif text.startswith('<![CDATA[', at):
                position = self._until(at, '<![CDATA[', ']]>', 'CDATA section')
            elif text.startswith('<?', at):
                if re.match(r'<\?xml\s', text[at:at + 7]) and at != start_of_document:
                    self._error(at, 'the XML declaration must be the very first text of the document',
                                (at, max(at + 2, text.find('?>', at) + 2), ''))
                position = self._until(at, '<?', '?>', 'processing instruction')
                written = text[at:position]
                if at == start_of_document and re.match(r'<\?xml[\s?]', written):
                    if written.endswith('?>') and not _DECLARATION.fullmatch(written):
                        self._error(at, 'the XML declaration must be written like <?xml version="1.0" encoding="UTF-8"?>', (at, position, ''))
                elif not (target := re.match(r'<\?([^\s?]+)(?=\s|\?>)', written)) or not self._valid_target(target[1]):
                    self._error(at, 'a processing instruction needs a valid name after "<?"', (at, position, ''))
            elif text.startswith('</', at):
                position = self._end_tag(at)
            elif re.match(r'<[^\s<>=/!&\'"0-9]', text[at:at + 2]) or re.match(r'<[0-9][^\s<>&]*(?:\s[^<>]*)?>', text[at:at + 400]):
                position = self._start_tag(at)
            elif text.startswith('<!', at):
                self._certain = False
                self._error(at, 'this "<!" declaration is not allowed here')
                position = at + 2
            else:
                self._error(at, '"<" in text must be written as &lt;', (at, at + 1, '&lt;'))
                position = at + 1
        for name, opened, *_ in self._stack:
            self._certain = False
            self._error(opened, f'<{name}> is never closed; </{name}> is missing')
        if self.root is None:
            self._certain = False
            if not self._found:
                self._error(0, 'there is no root element')

    def _valid_target(self, name):
        try: return bool(self._name(name)) and name.lower() != 'xml' and ':' not in name
        except ValueError: return False

    def _until(self, at, opening, closing, kind):
        end = self.text.find(closing, at + len(opening))
        if end < 0:
            self._certain = False
            self._error(at, f'the {kind} is never closed; "{closing}" is missing')
            return len(self.text)
        if kind == 'comment' and '--' in self.text[at + 4:end + 1]:
            self._error(at, 'a comment cannot contain "--"', (at, end + 3, ''))
        if self.strict:
            for found in XML_ILLEGAL.finditer(self.text, at, end):
                self._error(found.start(), f'the character U+{ord(found[0]):04X} is not allowed in XML 1.0', (found.start(), found.end(), '?'))
        return end + len(closing)

    def _reference(self, at, where):
        found = _REFERENCE.match(self.text, at)
        if not found:
            self._error(at, f'"&" in {where} must be written as &amp;', (at, at + 1, '&amp;'))
            return at + 1
        if found[3]:
            if found[3] not in _ENTITIES:
                self._error(at, f'the entity {found[0]} is not defined; write the character itself or its number, for example &#160;',
                            (at, at + 1, '&amp;'))
            return found.end()
        code = int(found[1]) if found[1] else int(found[2], 16)
        if code > 0x10FFFF or self.strict and XML_ILLEGAL.match(chr(code)):
            self._error(at, f'{found[0]} is not a character that XML allows', (at, found.end(), '?'))
        return found.end()

    def _checked_name(self, name, at, kind):
        try:
            self._name(name, kind)
            parts = name.split(':')
            if len(parts) > 2 or not all(parts) or name.startswith('{'):
                raise ValueError(f'Invalid XML {kind} name {name!r}; a colon separates one prefix from the name')
            self._name(parts[-1], kind)
        except ValueError as error:
            self._certain = False
            self._error(at, str(error))

    def _end_tag(self, at):
        text = self.text
        name = _TAG_NAME.match(text, at + 2)
        name = name[0] if name else ''
        end = _SPACE.match(text, at + 2 + len(name)).end()
        whole = text.startswith('>', end)
        if whole:
            end += 1
        else:
            close = re.compile('[<>]').search(text, end)
            end = len(text) if not close else close.end() if close[0] == '>' else close.start()
        written = _quoted(text[at:end], 30)
        names = [item[0] for item in self._stack]
        if not names:
            self._certain = False
            self._error(at, f'{written} closes an element that was never opened')
            return end
        top, opened, *_ = self._stack[-1]
        if name != top and name in names:
            self._certain = False
            while self._stack[-1][0] != name:
                inner, place, *_ = self._stack[-1]
                self._error(place, f'<{inner}> is never closed; </{inner}> is missing before </{name}> on line {self._places.line(at)}')
                self._pop()
        elif name != top:
            following = re.compile(r'</?[^\s<>/!?]+').search(text, end)
            if following and following[0] == '</' + top:
                self._error(at, f'{written} closes an element that was never opened', (at, end, ''))
                return end
            self._error(at, f'{written} does not match <{top}> of line {self._places.line(opened)}; </{top}> is expected', (at, end, f'</{top}>'))
            whole = True
        if not whole:
            self._error(at, f'the closing tag {written} must be written </{name}>', (at, end, f'</{name}>'))
        self._pop()
        return end

    def _pop(self):
        self._stack.pop()
        if not self._stack:
            self._ended = True

    def _start_tag(self, at):
        text = self.text
        name = _TAG_NAME.match(text, at + 1)[0]
        self._checked_name(name, at, 'element')
        if not self._stack:
            if self.root is None:
                self.root = name
            elif self._ended and not self._outside:
                self._outside = True
                self._certain = False
                self._error(at, f'<{name}> is a second root element; an XML document has one')
        scope = self._stack[-1][2] if self._stack else frozenset(('xml', 'xmlns'))
        attributes, position, empty, closed = {}, at + 1 + len(name), False, False
        while True:
            after = _SPACE.match(text, position).end()
            if text.startswith('/>', after):
                position, empty, closed = after + 2, True, True
                break
            if text.startswith('>', after):
                position, closed = after + 1, True
                break
            if after >= len(text) or text[after] == '<':
                self._error(at, f'the tag <{name} is not closed with ">"', (position, position, '>'))
                position = after
                break
            key = _TAG_NAME.match(text, after)
            if not key:
                self._certain = False
                self._error(after, f'{_quoted(text[after])} is not expected in the tag <{name}>')
                stop = re.compile(r'[\s<>]').search(text, after + 1)
                position = stop.start() if stop else len(text)
                continue
            if after == position:
                self._error(after, f'a space is missing before the attribute {_quoted(key[0])}', (after, after, ' '))
            position = self._attribute(name, key[0], after, key.end(), attributes)
        declared = {key[6:] for key in attributes if key.startswith('xmlns:')}
        scope = scope | declared if declared else scope
        for item, place, kind in [(name, at, 'element'), *((key, place, 'attribute') for key, place in attributes.items())]:
            prefix, colon, local = item.partition(':')
            if kind == 'element' and prefix == 'xmlns':
                self._certain = False
                self._error(place, 'the prefix "xmlns" cannot be used for an element')
            elif colon and prefix and local and prefix not in scope:
                self._certain = False
                self._error(place, f'the namespace prefix {_quoted(prefix)} of the {kind} {_quoted(item)} is not declared; add xmlns:{prefix}="…"')
        if not empty:
            self._stack.append((name, at, scope))
        elif not self._stack:
            self._ended = True
        return position

    def _attribute(self, tag, key, start, end, attributes):
        text = self.text
        position = _SPACE.match(text, end).end()
        if not text.startswith('=', position):
            if key.startswith('xmlns'):
                self._certain = False  # an empty namespace cannot be checked against a schema
            self._error(start, f'the attribute {_quoted(key)} of <{tag}> has no value', (end, end, '=""'))
            self._remember(tag, key, start, end, attributes)
            return end
        position = _SPACE.match(text, position + 1).end()
        quote = text[position:position + 1]
        if quote not in ('"', "'") or not quote:
            value = re.compile(r'[^\s<>]*').match(text, position)
            stop = value.end() - (value[0].endswith('/') and text.startswith('>', value.end()))
            if '&' in value[0] or key.startswith('xmlns'):
                self._certain = False
            self._error(position, f'the value of the attribute {_quoted(key)} must be in quotation marks',
                        (position, stop, '"' + text[position:stop].replace('"', '&quot;') + '"'))
            self._remember(tag, key, start, stop, attributes)
            return stop
        close = text.find(quote, position + 1)
        less = text.find('<', position + 1, close if close >= 0 else len(text))
        greater = text.find('>', position + 1, less if less >= 0 else 0)
        if close < 0 or less >= 0 and greater >= 0:
            self._certain = False
            self._error(position, f'the value of the attribute {_quoted(key)} has no closing quotation mark')
            stop = re.compile('[<>]').search(text, position + 1)
            self._remember(tag, key, start, position, attributes)
            return stop.start() if stop else len(text)
        self._remember(tag, key, start, close + 1, attributes)
        if key.startswith('xmlns:') and close == position + 1:
            self._certain = False
            self._error(start, f'the namespace of {_quoted(key)} is empty')
        for found in re.compile('[<&]').finditer(text, position + 1, close):
            if found[0] == '&':
                self._reference(found.start(), 'an attribute value')
            else:
                self._error(found.start(), f'"<" in the attribute {_quoted(key)} must be written as &lt;', (found.start(), found.end(), '&lt;'))
        if self.strict:
            for found in XML_ILLEGAL.finditer(text, position, close):
                self._error(found.start(), f'the character U+{ord(found[0]):04X} is not allowed in XML 1.0', (found.start(), found.end(), '?'))
        return close + 1

    def _remember(self, tag, key, start, end, attributes):
        if key in attributes:
            self._certain = False
            self._error(start, f'the attribute {_quoted(key)} of <{tag}> is there twice')
        else:
            self._checked_name(key, start, 'attribute')
            attributes[key] = start


def xml_reader(text, **options):
    """An :class:`XmlReader`, or None when the text is too large to be read again."""
    return XmlReader(text, **options) if len(text) <= SCAN_LIMIT else None


def xml_value_errors(name, value, lists=True):
    """Everything in ``value`` that an XML document cannot hold, and the value without it.

    ``lists`` is False when a list can only be a repeated child element."""
    from .data_formats import XML_ORDER, xml_element_name, xml_text
    from .text_safety import xml_problem
    errors = []

    def add(path, message):
        errors.append(f'{path}: {message}')
        if len(errors) >= LIMIT:
            raise Enough

    def text(item, path, owner):
        written = xml_text(item)
        if problem := xml_problem(written, owner):
            add(path, problem)
            return XML_ILLEGAL.sub('?', written)
        return item

    def named(key, path, kind):
        try:
            xml_element_name(key, kind)
            return True
        except ValueError as error:
            add(path, str(error))
            return False

    def walk(tag, item, path):
        if isinstance(item, dict):
            result = {}
            for key, child in item.items():
                label = str(key)
                if label in (XML_ORDER, '@xmlns'):
                    result[key] = child
                elif label in ('#text', '$'):
                    result[key] = child if child is None else text(child, path, f'element {tag!r}')
                elif label == '#content' and isinstance(child, list):
                    result[key] = [walk(tag, part, path) if isinstance(part, dict) else part for part in child]
                elif label.startswith('@'):
                    here = f'{path}/{label}'
                    if named(label[1:], here, 'attribute'):
                        result[key] = child if child is None else text(child, here, f'attribute {label[1:]!r}')
                else:
                    here = f'{path}/{label}'
                    if not named(label, here, 'element'):
                        continue
                    if isinstance(child, (list, tuple)):
                        result[key] = [walk(label, entry, f'{here}[{index}]') for index, entry in enumerate(child, 1)]
                    else:
                        result[key] = walk(label, child, here)
            return result
        if isinstance(item, (list, tuple)):
            if not lists:
                add(path, f'element {tag!r} holds one value, but it received a list of {len(item)}. '
                          'Map the list to a field below it, for example order')
                return None
            return [walk('item', entry, f'{path}[{index}]') for index, entry in enumerate(item, 1)]
        return item if item is None else text(item, path, f'element {tag!r}')
    cleaned = None
    try:
        if named(name, name, 'element'):
            cleaned = walk(name, value, name)
    except Enough:
        pass
    return errors, cleaned


# ------------------------------------------------------------------- XSD
_EXPECTED = re.compile(r'Expected is (?:one of )?\( (.+) \)')
_ELEMENT = re.compile(r"^Element '[^']*'(?:, |: )")


def refused_document_errors(document, validator):
    """All errors of a document ``validator`` just refused; the plain message when there is only one."""
    from copy import deepcopy
    messages = [error.message for error in validator.error_log]
    errors, _ = xsd_errors(deepcopy(document), validator, lambda path, line: path)
    return errors if len(errors) > 1 else messages[:1] or errors or ['the document does not match its XSD']


def xsd_errors(document, validator, place=None):
    """All errors of ``document``, in document order. The document is changed.

    libxml2 does not look at the elements that follow a wrong one in the same
    parent. So the wrong element is stepped over, a missing one is filled in,
    and the document is validated again until nothing new is found.
    ``place`` turns an element path and a line into the text before a message."""
    place = place or (lambda path, line: f'Line {line}, {path}')
    elements = [item for item in document.iter() if isinstance(item.tag, str)]
    repairs = len(elements) <= REPAIR_LIMIT
    order = {item: index for index, item in enumerate(elements)}
    paths = _element_paths(document) if len(elements) <= 10 * REPAIR_LIMIT else {}
    spaces = {prefix: uri for item in elements[:REPAIR_LIMIT] for prefix, uri in item.nsmap.items() if prefix}
    lines = {item: item.sourceline for item in elements}
    found, seen, added, waiting, filled = [], set(), set(), {}, {}
    started = time.monotonic()
    complete = True

    def target(error):
        try:
            match = document.xpath(error.path, namespaces=spaces) if error.path else None
        except Exception:  # noqa: BLE001 - a path that lxml cannot resolve only loses its place
            match = None
        item = match[0] if match else document
        return item if hasattr(item, 'tag') else item.getparent()

    def keep(item, message):
        previous = seen_by.get(item, '')
        if '[facet' in previous and 'is not a valid value of the' in message:
            return  # the rule was already named
        seen_by[item] = message
        path = paths.get(item) or _element_path(item)
        text = _ELEMENT.sub('', message)
        found.append((order.get(item, 0), len(found), f'{place(path, lines.get(item))}: {text}'))

    def give_up(child):
        keep(child, waiting.pop(child)[0])
        for extra in filled.pop(child, []):
            extra.getparent().remove(extra)
        child.getparent().remove(child)

    seen_by = {}
    while len(found) < LIMIT and not validator.validate(document):
        structural, log = [], list(validator.error_log)
        for error in log:
            item = target(error)
            if item in added or any(parent in added for parent in item.iterancestors()):
                continue
            message = str(error.message).strip()
            is_content = error.type_name == 'SCHEMAV_ELEMENT_CONTENT'
            if is_content and 'not expected' in message and item.getparent() is not None and repairs:
                structural.append((item, message))
            elif (item, message) not in seen:
                seen.add((item, message))
                keep(item, message)
                if is_content and 'Missing child' in message:
                    structural.append((item, message))
        for child in [child for child in waiting if all(child is not item for item, _ in structural)]:
            for message in waiting.pop(child):  # the filled-in elements were what was missing
                keep(child, message)
            filled.pop(child, None)
        if not structural:
            break
        if not repairs or time.monotonic() - started > REPAIR_SECONDS:
            complete = False
            break
        changed = False
        for item, message in structural:
            expected = _EXPECTED.search(message)
            names = [name.strip() for name in expected[1].split(', ')] if expected else []
            names = [name for name in names if re.fullmatch(r'(?:\{[^{}]*\})?[^\s{}*#.]+[^\s{}*#]*', name)]
            if 'Missing child' in message:
                if names and len(item) < REPAIR_LIMIT:
                    extra = item.makeelement(names[-1])
                    item.append(extra)
                    added.add(extra)
                    changed = True
                continue
            done = filled.setdefault(item, [])
            waiting.setdefault(item, []).append(message)
            if not names or len(done) >= 50 or any(extra.tag == names[-1] for extra in done):
                give_up(item)
            else:
                extra = item.makeelement(names[-1])
                item.addprevious(extra)
                added.add(extra)
                done.append(extra)
            changed = True
        if not changed:
            break
    for child, messages in waiting.items():
        keep(child, messages[0])
    errors = [message for _, _, message in sorted(found, key=lambda item: item[:2])]
    return errors[:LIMIT], complete


def _element_paths(root):
    paths = {root: _local(root)}
    for parent in root.iter():
        if not isinstance(parent.tag, str):
            continue
        children = [child for child in parent if isinstance(child.tag, str)]
        counts, used = {}, {}
        for child in children:
            counts[child.tag] = counts.get(child.tag, 0) + 1
        for child in children:
            used[child.tag] = used.get(child.tag, 0) + 1
            paths[child] = f'{paths[parent]}/{_local(child)}' + (f'[{used[child.tag]}]' if counts[child.tag] > 1 else '')
    return paths


def _element_path(item):
    parts = []
    while item is not None:
        before = sum(1 for _ in item.itersiblings(item.tag, preceding=True))
        more = before or next(item.itersiblings(item.tag), None) is not None
        parts.append(_local(item) + (f'[{before + 1}]' if more and item.getparent() is not None else ''))
        item = item.getparent()
    return '/'.join(reversed(parts))


def _local(item):
    return item.tag.rpartition('}')[2]


INCOMPLETE = 'The schema check stopped in this large document: elements after a wrong element can have more errors.'
SCHEMA_LATER = 'The input is checked against its schema when these errors are corrected.'
