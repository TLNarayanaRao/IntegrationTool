"""Text from and for other systems without losing a character.

Emoji, right-to-left marks, old Windows quotation marks and control characters
are data. A format that has no form for one of them (XML 1.0 has none for
U+0001, UTF-8 none for half of an emoji) gives a clear error or a documented
escape, never a question mark and never a missing character.
"""
from __future__ import annotations

import codecs
import functools
import re
import urllib.parse
from xml.etree import ElementTree

# XML 1.0 has no form for these, not even as a character reference.
XML_ILLEGAL = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')
_LINE_BREAK = re.compile('\r\n|\r|\n')
_ESCAPED = re.compile('_x([0-9A-Fa-f]{4})_')
_XML_TOKEN = re.compile(r'<!\[CDATA\[.*?\]\]>|<!--.*?-->|<\?.*?\?>|&#(?:x([0-9a-fA-F]{1,8})|([0-9]{1,10}));|' + XML_ILLEGAL.pattern, re.S)
_XML_DECLARED = re.compile(rb'\s*<\?xml[^>]*?encoding\s*=\s*["\']([A-Za-z0-9._-]+)["\']')


class XmlCharacterError(ValueError):
    """A value has a character that XML 1.0 cannot carry."""


def _windows_1252(error):
    """Decode error handler: bytes that are not valid in the encoding are read as Windows-1252.

    0x81, 0x8D, 0x8F, 0x90 and 0x9D have no character there; they become the
    control characters of the same number, as in web browsers."""
    if not isinstance(error, UnicodeDecodeError):
        raise error
    data = error.object[error.start:error.end]
    return ''.join(bytes((byte,)).decode('cp1252', 'ignore') or chr(byte) for byte in data), error.end


codecs.register_error('mina-windows-1252', _windows_1252)


def decode_received(raw, encoding=None):
    """Text of received bytes. Bytes that are not UTF-8 are read as Windows-1252 instead of becoming U+FFFD."""
    if raw is None:
        raise ValueError('No data was received')
    raw = bytes(raw)
    if not encoding and raw.startswith((b'\xff\xfe', b'\xfe\xff')) and len(raw) % 2 == 0:
        encoding = 'utf-16'
    name = encoding or 'utf-8'
    try:
        return raw.decode(name)
    except LookupError:
        name = 'utf-8'
    except UnicodeDecodeError:
        if not codecs.lookup(name).name.startswith(('utf-8', 'ascii')):
            # A cut UTF-16 character, or a byte the declared set does not define: keep it visible.
            return raw.decode(name, 'backslashreplace')
    return raw.decode('utf-8-sig' if codecs.lookup(name).name == 'utf-8-sig' else 'utf-8', 'mina-windows-1252')


def percent_decoded(text):
    """URL-decoded text: UTF-8, and %E9 from an old system is é instead of U+FFFD."""
    return urllib.parse.unquote(text, errors='mina-windows-1252')


def query_pairs(text):
    """Name and value pairs of a query string or form body, decoded like :func:`percent_decoded`."""
    return urllib.parse.parse_qsl(text, keep_blank_values=True, errors='mina-windows-1252')


def header_text(raw):
    """A received header value. Headers have no declared character set: UTF-8 when the bytes are UTF-8, else Latin-1."""
    if raw.isascii():
        return raw.decode('ascii')
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return raw.decode('latin-1')


def header_bytes(text):
    """The bytes that :func:`header_text` reads back: Latin-1 (the HTTP default) where that is clear, else UTF-8."""
    try:
        raw = text.encode('latin-1')
        if header_text(raw) == text:
            return raw
    except UnicodeEncodeError:
        pass
    return utf8_bytes(text, 'The header value')


def _json_escape(error):
    if not isinstance(error, UnicodeEncodeError):
        raise error
    units = error.object[error.start:error.end].encode('utf-16-be', 'surrogatepass')
    return ''.join(f'\\u{units[index]:02x}{units[index + 1]:02x}' for index in range(0, len(units), 2)), error.end


codecs.register_error('mina-json-escape', _json_escape)


def text_bytes(text, media='', configured=None):
    """Message text as bytes in the configured encoding, else the charset of ``media``, else the XML declaration, else UTF-8.

    A character that this encoding does not have is written as its XML reference
    or JSON escape in those formats; other text gives a clear ValueError."""
    parameter = re.search(r';\s*charset\s*=\s*"?([^";\s]+)', media or '', re.I)
    family = media.split(';', 1)[0].strip().lower() if media else ''
    xml, json_text = family.endswith(('/xml', '+xml')), family.endswith(('/json', '+json'))
    declared = _XML_DECLARED.match(text[:256].encode('utf-8', 'replace')) if xml else None
    name = str(configured or (parameter and parameter[1]) or (declared and declared[1].decode()) or 'utf-8')
    try:
        if json_text and not codecs.lookup(name).name.startswith('utf'):
            return text.encode('ascii', 'mina-json-escape')  # right for receivers that read the charset and for those that expect UTF-8
        return text.encode(name)
    except LookupError:
        raise ValueError(f'Unknown character set {name!r}') from None
    except UnicodeEncodeError as error:
        if json_text:
            return text.encode(name, 'mina-json-escape')
        if xml and '<![CDATA[' not in text and not re.search('[\ud800-\udfff]', text):
            return text.encode(name, 'xmlcharrefreplace')
        raise ValueError(unencodable(text, name, error)) from None


def received_text(raw, charset=None, configured=None):
    """Text of a received body. A declared or configured character set is authoritative; without one see :func:`decode_received`."""
    name = charset or configured
    if not name:
        return decode_received(raw)
    try:
        if codecs.lookup(name).name == 'ascii':
            return decode_received(raw, 'utf-8')  # every ASCII text is UTF-8; many senders keep the old label
        return raw.decode(name)
    except LookupError:
        raise ValueError(f'unknown character set {name!r}') from None
    except UnicodeDecodeError as error:
        raise ValueError(f'byte 0x{raw[error.start]:02X} at position {error.start} is not valid {name}') from None


def split_lines(text):
    """Lines of data. ``str.splitlines`` also splits at U+2028, U+0085 and U+000B, which are characters of the data."""
    lines = _LINE_BREAK.split(text)
    if lines[-1] == '':
        lines.pop()
    return lines


def json_surrogates(text):
    """JSON text that UTF-8 can carry: half of an emoji is written as its JSON escape."""
    if text.isascii():
        return text
    try:
        text.encode('utf-8')
        return text
    except UnicodeEncodeError:
        return text.encode('utf-8', 'backslashreplace').decode('utf-8')


def unencodable(text, encoding, error, where='The text'):
    """The message for a character that ``encoding`` cannot write."""
    code = ord(text[error.start])
    if 0xD800 <= code <= 0xDFFF:
        return (f'{where} has U+{code:04X} at position {error.start}, half of an emoji, which {encoding} cannot write; '
                'correct the source that cut the text, or send it as JSON')
    return (f'{where} has the character U+{code:04X} at position {error.start} that {encoding} cannot write; '
            'choose another encoding such as UTF-8')


def utf8_bytes(text, where='The text'):
    """UTF-8 bytes, or the clear message for half of an emoji."""
    try:
        return text.encode('utf-8')
    except UnicodeEncodeError as error:
        raise ValueError(unencodable(text, 'UTF-8', error, where)) from None


# ---------------------------------------------------- messages of Python itself
_HALF_EMOJI = re.compile(r"'[\w-]+' codec can't encode characters? .*?surrogates not allowed")
_NO_CHARACTER = re.compile(r"'([\w-]+)' codec can't encode character '(.*?)' in position (\d+): .*")
_PLAIN = [(re.compile(pattern, re.S), text) for pattern, text in (
    (r"invalid literal for int\(\) with base 10: (.*)", r'\1 is not a whole number'),
    (r"could not convert string to float: (.*)", r'\1 is not a number'),
    (r"cannot convert float (?:NaN|infinity) to integer", 'The value is not a whole number'),
    (r"(?:int\(\)|float\(\)) argument must be .*not '(\w+)'", r'A number is needed, but the value is a \1'),
    (r"(?:timestamp|timeout)? ?(?:is )?too large to convert to C _?PyTime_t|timeout doesn't fit into C timeval|timestamp out of range for C _?PyTime_t", 'The timeout is too large'),
    (r"argument should be a str or an os\.PathLike object.*not '(\w+)'", r'A path is needed as text, but the value is a \1'),
    (r"(?:\w+: )?embedded null (?:character|byte)(?: in \w+)?", 'A path, name or command cannot contain the NUL character U+0000'),
    (r"'(\w+)' object has no attribute '(?:lower|upper|strip|lstrip|rstrip|split|rsplit|splitlines|encode|startswith|endswith|replace)'",
     r'Text is needed, but the value is a \1'),
    (r"(?:argument of type )?'(\w+)'(?: object)? is not (?:a container or )?iterable", r'A list is needed, but the value is a \1'),
    (r"(?:cannot use '\w+' as an? \w+ \w+ \()?unhashable type: '(\w+)'\)?", r'One value is needed, but the setting is a \1'),
)]
_KINDS = {'dict': 'object', 'NoneType': 'blank', 'bool': 'true/false value', 'int': 'number', 'float': 'number', 'Decimal': 'number',
          'str': 'text', 'bytes': 'binary value', 'bytearray': 'binary value', 'tuple': 'list'}


def plain_message(text):
    """An error that only Python developers understand, in words for the person who builds the flow.

    Only messages that are entirely such an error change, so the text of a
    server, a script or another system stays exactly as it was written."""
    text = str(text)
    if _HALF_EMOJI.fullmatch(text):
        return ('The text has half of an emoji, which cannot be written as bytes; '
                'correct the source that cut the text')
    if found := _NO_CHARACTER.fullmatch(text):
        return (f"The text has the character '{found[2]}' at position {found[3]} that {found[1]} cannot write; "
                'choose another encoding such as UTF-8')
    for pattern, plain in _PLAIN:
        if found := pattern.fullmatch(text):
            result = found.expand(plain)
            if found.lastindex and found[found.lastindex] in _KINDS and result.endswith(' a ' + found[found.lastindex]):
                kind = _KINDS[found[found.lastindex]]
                result = result[:-len(' a ' + found[found.lastindex])] + (
                    ' blank' if kind == 'blank' else f' an {kind}' if kind[0] in 'aeiou' else ' text' if kind == 'text' else f' a {kind}')
            return result
    return text


# ------------------------------------------------------------------- XML
def xml_problem(text, owner):
    """The message for the first character of ``text`` that XML does not allow, or None."""
    found = XML_ILLEGAL.search(text)
    if found is None:
        return None
    return (f'XML {owner} contains character U+{ord(found.group()):04X} at position {found.start()}, which XML 1.0 does not allow. '
            'Set "Characters not allowed in XML" to Escape to send it as _xHHHH_, or replace it in the mapping')


def escape_xml_value(value):
    """``value`` with every character XML does not allow as ``_xHHHH_`` (a literal ``_x0041_`` as ``_x005F_x0041_``)."""
    if isinstance(value, str):
        value = _ESCAPED.sub(lambda match: '_x005F' + match.group(), value)
        return XML_ILLEGAL.sub(lambda match: f'_x{ord(match.group()):04X}_', value)
    if isinstance(value, dict):
        return {key: escape_xml_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [escape_xml_value(item) for item in value]
    return value


def unescape_xml_value(value):
    """The reverse of :func:`escape_xml_value`."""
    if isinstance(value, str):
        return _ESCAPED.sub(lambda match: chr(int(match.group(1), 16)), value) if '_x' in value else value
    if isinstance(value, dict):
        return {key: unescape_xml_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [unescape_xml_value(item) for item in value]
    return value


def reference_illegal(xml):
    """XML text with raw characters XML does not allow as numeric references, the form :func:`tolerant_xml` reads."""
    return XML_ILLEGAL.sub(lambda match: f'&#x{ord(match.group()):X};', xml)


def named_xml_errors(build):
    """Name the element or attribute when lxml refuses a character (``build`` takes the name and the value first)."""
    @functools.wraps(build)
    def wrapper(name, value, *args, **kwargs):
        try:
            return build(name, value, *args, **kwargs)
        except XmlCharacterError:
            raise
        except ValueError:
            for key, item in value.items() if isinstance(value, dict) else ((None, value),):
                if isinstance(item, str):
                    owner = (f'element {name!r}' if key is None or key in ('#text', '$') else
                             f'{"attribute" if str(key).startswith("@") else "element"} {str(key).removeprefix("@")!r}')
                    if problem := xml_problem(item, owner):
                        raise XmlCharacterError(problem) from None
            raise
    return wrapper


def refused_character(document):
    """The first character in ``document`` (a :class:`TolerantXml`) that XML does not allow, or None."""
    return next(iter(document.characters), None)


class TolerantXml:
    """A document in which stand-ins replace the characters XML does not allow."""

    def __init__(self, text, characters):
        self.text, self.characters = text, characters
        self._back = {ord(mark): char for char, mark in characters.items()}
        self._references = {ord(mark): f'&#x{ord(char):X};' for char, mark in characters.items()}

    def value(self, item):
        """A parsed value with the real characters."""
        if isinstance(item, str):
            return item.translate(self._back)
        if isinstance(item, dict):
            return {self.value(key): self.value(entry) for key, entry in item.items()}
        if isinstance(item, list):
            return [self.value(entry) for entry in item]
        return item

    def xml(self, text):
        """Serialized XML with the characters as numeric references."""
        return text.translate(self._references)

    def element_tree(self):
        """An ElementTree root with the real characters."""
        root = ElementTree.fromstring(self.text)
        for node in root.iter():
            if node.text: node.text = node.text.translate(self._back)
            if node.tail: node.tail = node.tail.translate(self._back)
            for key, item in node.attrib.items():
                node.attrib[key] = item.translate(self._back)
        return root


def stand_in_value(value):
    """``value`` with stand-ins for the characters XML does not allow, and the :class:`TolerantXml` that turns them back."""
    characters: dict[str, str] = {}

    def replace(item):
        if isinstance(item, str):
            return XML_ILLEGAL.sub(lambda found: characters.setdefault(found.group(), chr(0xF0000 + len(characters))), item)
        if isinstance(item, dict):
            return {key: replace(entry) for key, entry in item.items()}
        if isinstance(item, (list, tuple)):
            return [replace(entry) for entry in item]
        return item
    if not _has_illegal(value):
        return value, TolerantXml('', {})
    return replace(value), TolerantXml('', characters)


def _has_illegal(value):
    if isinstance(value, str):
        return XML_ILLEGAL.search(value) is not None
    if isinstance(value, dict):
        return any(_has_illegal(item) for item in value.values())
    return isinstance(value, (list, tuple)) and any(_has_illegal(item) for item in value)


def xml_source_text(source):
    """The characters of an XML document: byte order mark, then declaration, then UTF-8."""
    if isinstance(source, str):
        return source
    raw = bytes(source)
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        return raw.decode('utf-16')
    if raw.startswith(b'\xef\xbb\xbf'):
        return raw.decode('utf-8-sig')
    declared = _XML_DECLARED.match(raw[:256])
    if declared:
        # Python's Windows-1252 has five undefined bytes; expat and lxml read them as control characters.
        name = declared[1].decode()
        return raw.decode(name, 'mina-windows-1252' if codecs.lookup(name).name == 'cp1252' else 'strict')
    return raw.decode('utf-8', 'mina-windows-1252')


def tolerant_xml(source):
    """Read a document that an XML parser refused.

    Some systems (SAP, old Java programs) send control characters in XML, raw
    or as ``&#x1;``, an emoji as two surrogate references, or Windows-1252
    bytes without a declaration. Returns None when that is not the problem."""
    try:
        original = xml_source_text(source)
    except (UnicodeError, LookupError):
        return None
    characters: dict[str, str] = {}
    free = (chr(code) for code in range(0xF0000, 0xFFFFE) if chr(code) not in original)

    def mark(char):
        if char not in characters:
            characters[char] = next(free)
        return characters[char]

    def token(match):
        whole = match.group()
        number = int(match[1], 16) if match[1] else int(match[2]) if match[2] else None
        if number is None:
            # In CDATA and comments "&#x1;" is ordinary text, but a raw character is still not allowed.
            return XML_ILLEGAL.sub(lambda found: mark(found.group()), whole)
        if number > 0x10FFFF or not XML_ILLEGAL.match(chr(number)):
            return whole
        return mark(chr(number))

    def pair(match):
        high, low = (int(part[1:], 16) if part[0] in 'xX' else int(part) for part in match.groups())
        if 0xD800 <= high < 0xDC00 <= low < 0xE000:
            return chr(0x10000 + (high - 0xD800 << 10) + low - 0xDC00)
        return match.group()
    text = original
    if '&#' in text:
        parts = re.split(r'(<!\[CDATA\[.*?\]\]>|<!--.*?-->|<\?.*?\?>)', text, flags=re.S)
        parts[::2] = [re.sub(r'&#(x[dD][89abAB][0-9a-fA-F]{2}|5[56][0-9]{3});&#(x[dD][c-fC-F][0-9a-fA-F]{2}|5[67][0-9]{3});', pair, part)
                      for part in parts[::2]]
        text = ''.join(parts)
    text = _XML_TOKEN.sub(token, text)
    if re.search(r'<!\s*(DOCTYPE|ENTITY)\b', text, re.I):
        return None
    if text == original and (isinstance(source, str) or _decodes(source)):
        return None
    # The text is decoded now, so its declaration must not name another encoding.
    text = re.sub(r"""^(\ufeff?<\?xml\s+[^?]*?\bencoding\s*=\s*)(['"])[^'"]+\2""", r'\1"UTF-8"', text, count=1)
    return TolerantXml(text, characters)


def _decodes(raw):
    """Whether an XML parser reads these bytes itself."""
    try:
        bytes(raw).decode('utf-8')
        return True
    except UnicodeDecodeError:
        return bool(bytes(raw).startswith((b'\xff\xfe', b'\xfe\xff')) or _XML_DECLARED.match(bytes(raw)[:256]))


def element_tree(source):
    """``ElementTree.fromstring`` that also reads documents with characters XML does not allow. The caller checks for a DTD."""
    try:
        return ElementTree.fromstring(source)
    except (ElementTree.ParseError, ValueError, LookupError):
        document = tolerant_xml(source)
        if document is None:
            raise
        return document.element_tree()
