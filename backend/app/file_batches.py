"""Task-local streaming cursors with bounded records and no handles between batches."""
import codecs
from collections import deque
import csv
import io
import json
import math
import os
from pathlib import Path
import re
import stat
from threading import Lock
from xml.parsers import expat
from xml.sax.saxutils import XMLGenerator

from .json_exact import exact_float


OPERATIONS = {'read_batch_delimited', 'read_batch_text', 'read_batch_xml', 'read_batch_json'}
DEFAULT_BATCH_BYTES = 8 * 1024**2
MAX_RECORD_BYTES = 4 * 1024**2
# A string token ends at its closing quote (group 1) or at the chunk end,
# where group 2 records a trailing backslash that escapes the next chunk's byte.
JSON_LEXEME = re.compile(rb'"[^"\\]*(?:\\.[^"\\]*)*(?:(")|(\\)?\Z)|[\[\]{},]', re.S)
JSON_STRING_REST = re.compile(rb'[^"\\]*(?:\\.[^"\\]*)*(?:(")|(\\)?\Z)', re.S)
JSON_WHITESPACE = b' \t\r\n'
MISSING = object()
# Each record is checked against its own lower byte budget before csv.reader sees it.
csv.field_size_limit(max(csv.field_size_limit(), 64 * 1024**2))


class FileBatchReadError(ValueError):
    fault_type = 'FILE_BATCH_READ'


def _limit(value, default, maximum):
    if value in (None, ''):
        return default
    if isinstance(value, bool) or not str(value).strip().isascii() or not str(value).strip().isdecimal():
        raise ValueError('File batch limits must be positive whole numbers')
    number = int(value)
    if not 1 <= number <= maximum:
        raise ValueError(f'File batch limit must be between 1 and {maximum}')
    return number


def _flag(value, default=False):
    if value is None or value == '':
        return default
    return str(value).strip().lower() in {'true', '1', 'yes', 'on'}


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


class Source:
    def __init__(self):
        self.position = 0
        self.stream = None
        self.cancel = None

    def checkpoint(self):
        if self.cancel is not None and self.cancel.is_set():
            raise InterruptedError('File reader cancelled')

    def read(self, size, *, line=False):
        self.checkpoint()
        reader = self.stream.readline if line else self.stream.read
        chunk = reader(size)
        self.position += len(chunk)
        return chunk


def _encoding(value):
    """UTF-8, or an encoding in which every line ends with the byte LF."""
    name = str(value or 'utf-8').strip() or 'utf-8'
    try: codec = codecs.lookup(name)
    except LookupError: raise ValueError(f'Unsupported text encoding: {name}') from None
    if codec.name in ('utf-8', 'utf-8-sig'): return 'utf-8'
    try: compatible = bytes(range(128)).decode(codec.name) == ''.join(map(chr, range(128))) and len(bytes(range(160, 256)).decode(codec.name, 'replace')) == 96
    except (LookupError, UnicodeError): compatible = False
    if not compatible:
        raise ValueError(f'File batch readers support UTF-8 and single-byte encodings such as windows-1252, not {name}')
    return codec.name


def _lines(source, maximum, encoding='utf-8'):
    while True:
        start = source.position
        raw = source.read(maximum + 1, line=True)
        if not raw:
            return
        if len(raw) > maximum:
            raise ValueError('File record exceeds the configured maximum bytes')
        try:
            text = raw.decode(encoding if encoding != 'utf-8' else 'utf-8-sig' if start == 0 else 'utf-8')
        except UnicodeDecodeError as error:
            if encoding != 'utf-8':
                raise ValueError(f'Invalid {encoding} text at byte offset {start + error.start}') from None
            raise ValueError(f'Invalid UTF-8 at byte offset {start + error.start}; '
                             'file batch readers require UTF-8 text (convert the file or use Transcode Text)') from None
        yield text, len(raw)


def _tabular(source, maximum, delimiter, has_header, encoding='utf-8'):
    # csv.reader pulls additional physical lines only when parsing a multiline record.
    size = 0

    def input_lines():
        nonlocal size
        for line, length in _lines(source, maximum, encoding):
            size += length
            if size > maximum:
                raise ValueError('Delimited record exceeds the configured maximum bytes')
            yield line

    columns = None
    reader = csv.reader(input_lines(), delimiter=delimiter, strict=True)
    while True:
        try:
            values = next(reader, None)
        except csv.Error as error:
            raise ValueError(f'Delimited line {reader.line_num}: {error}') from None
        if values is None:
            return
        length, size = size, 0
        if not values:
            continue
        if has_header and columns is None:
            if any(not name.strip() for name in values) or len(set(values)) != len(values):
                raise ValueError('Delimited headers must be nonempty and unique')
            columns = values
        elif columns is not None:
            if len(values) != len(columns):
                raise ValueError(f'Delimited line {reader.line_num} has {len(values)} columns; '
                                 f'the header has {len(columns)}')
            yield dict(zip(columns, values)), length
        else:
            yield values, length


def _json_value(raw):
    def invalid(_):
        raise ValueError('JSON record contains a non-finite number')

    def number(value):
        result = float(value)
        # Same exact-decimal policy as Parse JSON: never round written amounts.
        return exact_float(value, result) if math.isfinite(result) else invalid(value)

    return json.loads(raw, parse_float=number, parse_constant=invalid)


def _json_array(source, maximum):
    started = ended = quoted = comma = escaped = False
    depth = 0
    record = bytearray()

    def append(chunk):
        if not record:
            chunk = chunk.lstrip(JSON_WHITESPACE)
        if len(record) + len(chunk) > maximum:
            raise ValueError('JSON record exceeds the configured maximum bytes')
        record.extend(chunk)

    while chunk := source.read(65536):
        if source.position == len(chunk):
            chunk = chunk.removeprefix(b'\xef\xbb\xbf')
        cursor = 0
        if not started:
            trimmed = chunk.lstrip(JSON_WHITESPACE)
            if not trimmed:
                continue
            if not trimmed.startswith(b'['):
                raise ValueError('Read JSON Batches expects a top-level array or JSON Lines')
            cursor = len(chunk) - len(trimmed) + 1
            started = True
        if ended:
            if chunk.strip(JSON_WHITESPACE):
                raise ValueError('Unexpected content after the JSON array')
            continue
        position = cursor
        if quoted:
            # Continue a string that crossed the previous chunk boundary.
            match = JSON_STRING_REST.match(chunk, 1 if escaped else 0)
            quoted, escaped = match.group(1) is None, match.group(2) is not None
            position = match.end()
        if not quoted:
            # Whole strings are single regex tokens, so string content never
            # reaches the Python loop.
            for match in JSON_LEXEME.finditer(chunk, position):
                index = match.start()
                token = chunk[index]
                if token == 34:
                    if match.group(1) is None:
                        quoted, escaped = True, match.group(2) is not None
                elif token in (91, 123):
                    depth += 1
                    if depth > 128:
                        raise ValueError('JSON file record nesting exceeds 128 levels')
                elif depth and token in (93, 125):
                    depth -= 1
                elif not depth and token in (44, 93):
                    append(chunk[cursor:index])
                    cursor = index + 1
                    value = record.rstrip(JSON_WHITESPACE)
                    if value:
                        yield _json_value(value.decode('utf-8')), len(value)
                    elif comma or token == 44:
                        raise ValueError('Missing item in the JSON array')
                    record.clear()
                    comma = token == 44
                    if not comma:
                        ended = True
                        if chunk[cursor:].strip(JSON_WHITESPACE):
                            raise ValueError('Unexpected content after the JSON array')
                        break
        if not ended:
            append(chunk[cursor:])
    if not ended:
        raise ValueError('JSON array ended before the closing bracket')


class _XmlRecord(io.StringIO):
    def __init__(self, maximum):
        super().__init__()
        self.maximum = maximum
        self.size = 0

    def write(self, value):
        self.size += len(value) if value.isascii() else len(value.encode('utf-8'))
        if self.size > self.maximum:
            raise ValueError('XML record exceeds the configured maximum bytes')
        return super().write(value)


def iter_xml_records(source, maximum, selector):
    parser = expat.ParserCreate(namespace_separator=' ')
    parser.namespace_prefixes = True
    namespaces = []
    declarations = {}
    pending = deque()
    record_depth = 0
    record = writer = None

    def qualified(name):
        parts = name.split(' ')
        return f'{parts[2]}:{parts[1]}' if len(parts) == 3 else parts[-1]

    def declare(prefix, uri):
        declarations[f'xmlns:{prefix}' if prefix else 'xmlns'] = uri or ''

    def start(name, attrs):
        nonlocal record_depth, record, writer
        # Scopes are shared until an element declares a namespace.
        scope = namespaces[-1] if namespaces else {}
        if declarations:
            scope = {**scope, **declarations}
            if len(scope) > 256 or sum(len(key) + len(value) for key, value in scope.items()) > 4096:
                raise ValueError('XML file exceeds the nesting or namespace limit')
        namespaces.append(scope)
        depth = len(namespaces)
        if depth > 128:
            raise ValueError('XML file exceeds the nesting or namespace limit')
        parts = name.split(' ')
        if not record_depth:
            uri, local = parts[:2] if len(parts) > 1 else ('', name)
            if selector in (local, f'{{{uri}}}{local}') if selector else depth == 2:
                record_depth = depth
                record = _XmlRecord(maximum)
                writer = XMLGenerator(record, encoding='utf-8', short_empty_elements=True)
                writer.startElement(qualified(name), {**scope, **{qualified(key): value for key, value in attrs.items()}})
            declarations.clear()
            return
        writer.startElement(f'{parts[2]}:{parts[1]}' if len(parts) == 3 else parts[-1],
                            {**declarations, **{qualified(key): value for key, value in attrs.items()}} if declarations or attrs else {})
        declarations.clear()

    def end(name):
        nonlocal record_depth, record, writer
        if writer is not None:
            writer.endElement(qualified(name))
            if len(namespaces) == record_depth:
                pending.append((record.getvalue(), record.size))
                record_depth, record, writer = 0, None, None
        namespaces.pop()

    def characters(text):
        if writer is not None:
            writer.characters(text)

    def reject_doctype(*_):
        raise ValueError('DOCTYPE declarations are disabled for XML file readers')

    parser.StartElementHandler = start
    parser.StartNamespaceDeclHandler = declare
    parser.EndElementHandler = end
    parser.CharacterDataHandler = characters
    parser.StartDoctypeDeclHandler = reject_doctype
    while True:
        chunk = source.read(8192)
        parser.Parse(chunk, not chunk)
        if chunk and source.position - parser.CurrentByteIndex > maximum + len(chunk):
            raise ValueError('XML token exceeds the configured maximum bytes')
        while pending:
            yield pending.popleft()
        if not chunk:
            break


class Cursor:
    def __init__(self):
        self.lock = Lock()
        self.signature = self.identity = None
        self.rows = None
        self.pending = MISSING
        self.done = self.failed = False
        self.delivered = 0
        self.source = Source()

    def reset(self, signature, maximum, settings):
        operation, *_ = signature
        self.signature, self.identity = signature, None
        self.pending = MISSING
        self.done = self.failed = False
        self.delivered = 0
        self.source = Source()
        if operation == 'read_batch_delimited':
            self.rows = _tabular(self.source, maximum, *settings)
        elif operation == 'read_batch_xml':
            self.rows = iter_xml_records(self.source, maximum, *settings)
        elif operation == 'read_batch_json' and settings[0] == 'Array':
            self.rows = _json_array(self.source, maximum)
        else:
            lines = _lines(self.source, maximum, *(settings if operation == 'read_batch_text' else ()))
            self.rows = ((_json_value(text), length) for text, length in lines if text.strip()) if operation == 'read_batch_json' else (
                (text.removesuffix('\n').removesuffix('\r'), length) for text, length in lines)

    def take(self, source_path, count, budget, cancel):
        batch, used = [], 0
        self.reading = self.delivered + 1
        before = source_path.stat()
        if not stat.S_ISREG(before.st_mode):
            raise ValueError('File batch reader requires a regular file')
        with source_path.open('rb') as handle:
            identity = _identity(os.fstat(handle.fileno()))
            if _identity(before) != identity or self.identity not in (None, identity):
                raise ValueError('Input file changed between batches')
            self.identity = identity
            self.source.stream, self.source.cancel = handle, cancel
            try:
                handle.seek(self.source.position)
                while True:
                    self.source.checkpoint()
                    if self.pending is MISSING:
                        self.reading = self.delivered + len(batch) + 1
                        self.pending = next(self.rows, MISSING)
                    if self.pending is MISSING:
                        self.done = True
                        self.rows = None
                        break
                    value, length = self.pending
                    if len(batch) == count or used + length > budget:
                        break
                    batch.append(value)
                    used += length
                    self.pending = MISSING
                if _identity(os.fstat(handle.fileno())) != identity or _identity(source_path.stat()) != identity:
                    raise ValueError('Input file changed while reading a batch')
            finally:
                self.source.stream = self.source.cancel = None
        return batch


def read_file_batch(operation, config, cursors, activity_id, *, cancel=None):
    if operation not in OPERATIONS:
        raise ValueError('Unknown file batch reader')
    raw_path = config.get('path') or config.get('filePath')
    if not raw_path:
        raise ValueError('File path is required')
    path = Path(str(raw_path).strip()).expanduser().absolute()
    count = _limit(config.get('batchSize'), 500, 10000)
    budget = _limit(config.get('maxBatchBytes'), DEFAULT_BATCH_BYTES, 64 * 1024**2)
    maximum = _limit(config.get('maxRecordBytes'), min(1024**2, budget), min(MAX_RECORD_BYTES, budget))
    settings = ()
    if operation == 'read_batch_delimited':
        delimiter = {r'\t': '\t', 'Tab': '\t'}.get(config.get('delimiter'), config.get('delimiter') or ',')
        if not isinstance(delimiter, str) or len(delimiter) != 1 or delimiter in ('\r', '\n', '"', '\x00'):
            raise ValueError('Delimiter must be one character, such as a comma or tab')
        settings = delimiter, _flag(config.get('hasHeader')), _encoding(config.get('encoding'))
    elif operation == 'read_batch_text':
        settings = (_encoding(config.get('encoding')),)
    elif operation == 'read_batch_xml':
        settings = (str(config.get('recordElement') or '').strip(),)
    elif operation == 'read_batch_json':
        layout = config.get('jsonLayout') or 'Array'
        if layout not in ('Array', 'JSON Lines'):
            raise ValueError('JSON layout must be Array or JSON Lines')
        settings = (layout,)
    signature = operation, path, maximum, settings
    cursor = cursors.setdefault(activity_id, Cursor())
    with cursor.lock:
        if cursor.signature is None or _flag(config.get('restartReader')) or (cursor.done and cursor.signature != signature):
            cursor.reset(signature, maximum, settings)
        elif cursor.signature != signature:
            raise ValueError('File or parser settings changed before the reader reached end of file')
        if cursor.failed:
            raise ValueError('File reader failed in this task invocation; restart the reader to read from the beginning')
        offset = cursor.delivered
        try:
            if cursor.pending is not MISSING and cursor.pending[1] > budget:
                raise ValueError('Pending record exceeds the current batch byte limit')
            records = [] if cursor.done else cursor.take(path, count, budget, cancel)
        except (OSError, ValueError, csv.Error, expat.ExpatError, RecursionError) as error:
            cursor.failed = True
            cursor.rows = None
            cursor.pending = MISSING
            if isinstance(error, InterruptedError):
                raise
            failed = getattr(cursor, 'reading', offset + 1) if not isinstance(error, OSError) else offset + 1
            location = f'record {failed}' if failed == offset + 1 else f'record {failed} (batch starting at record {offset + 1})'
            raise FileBatchReadError(f'File batch {location}: {error}') from error
        cursor.delivered += len(records)
        return {'records': records, 'count': len(records), 'startRecord': offset,
                'endOfFile': cursor.done, 'path': str(path)}
