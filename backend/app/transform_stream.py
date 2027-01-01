"""Bounded record readers and atomic, file-backed transformation writers."""
from .json_exact import dumps_exact, exact_float
import csv
import json
import os
from pathlib import Path
import tempfile
import time
import math
from contextlib import contextmanager
from xml.etree import ElementTree

from .data_formats import DataFormats, xml_from_value
from .file_batches import Source, iter_xml_records
from .retry_policy import retry_boolean
from .script_transform import csv_objects


def invalid_constant(value):
    raise ValueError('Non-finite values are not valid streamed JSON: ' + value)


def json_array_records(source, maximum):
    # Amounts keep every written digit, exactly as a non-streamed JSON document does.
    decoder = json.JSONDecoder(parse_constant=invalid_constant, parse_float=exact_float)
    buffer = ''; ended = False
    def fill():
        nonlocal buffer, ended
        chunk = source.read(min(65536, maximum + 1))
        if not chunk: ended = True
        buffer += chunk
    def whitespace():
        nonlocal buffer
        buffer = buffer.lstrip()
        while not buffer and not ended:
            fill(); buffer = buffer.lstrip()
    whitespace()
    if not buffer.startswith('['): raise ValueError('Streaming JSON input must be a top-level array')
    buffer = buffer[1:]; first = True
    while True:
        whitespace()
        if buffer.startswith(']'):
            buffer = buffer[1:]
            whitespace()
            if buffer: raise ValueError('Trailing data after streamed JSON array')
            return
        if not first:
            if not buffer.startswith(','): raise ValueError('Expected comma in streamed JSON array')
            buffer = buffer[1:]; whitespace()
            if buffer.startswith(']'): raise ValueError('Trailing comma in streamed JSON array')
        while True:
            try: value, end = decoder.raw_decode(buffer)
            except json.JSONDecodeError:
                if ended: raise ValueError('Invalid or incomplete streamed JSON record') from None
                if len(buffer.encode()) > maximum: raise ValueError('JSON record exceeds stream record limit')
                fill(); continue
            if end == len(buffer) and not ended:
                fill(); continue
            if end < len(buffer) and not (buffer[end].isspace() or buffer[end] in ',]'):
                if not ended:
                    if len(buffer.encode()) > maximum: raise ValueError('JSON record exceeds stream record limit')
                    fill(); continue
                raise ValueError('Invalid streamed JSON record separator')
            if len(buffer[:end].encode()) > maximum: raise ValueError('JSON record exceeds stream record limit')
            buffer = buffer[end:]
            yield value
            first = False
            break


def records(path, format, maximum, selector='', check=None):
    if format == 'xml':
        class XmlSource(Source):
            def checkpoint(self):
                if check is not None:
                    check()

        reader = XmlSource()
        with Path(path).open('rb') as reader.stream:
            for xml, _ in iter_xml_records(reader, maximum, selector):
                yield DataFormats.xml_element_value(ElementTree.fromstring(xml), nil_as_null=True)
        return
    with Path(path).open('r', encoding='utf-8-sig', newline='') as source:
        if format == 'csv':
            # csv permits quoted multiline fields; bound each logical record as well as each field.
            class Lines:
                def __init__(self): self.size = 0
                def __iter__(self): return self
                def __next__(self):
                    if check is not None:
                        check()
                    line = source.readline(maximum + 1)
                    if not line: raise StopIteration
                    self.size += len(line.encode('utf-8'))
                    if self.size > maximum: raise ValueError('CSV record exceeds stream record limit')
                    return line
            lines = Lines()
            def reset_record():
                lines.size = 0
            yield from csv_objects(lines, reset_record)
        elif format == 'jsonl':
            while True:
                line = source.readline(maximum + 1)
                if not line: break
                if len(line.encode('utf-8')) > maximum: raise ValueError('JSONL record exceeds stream record limit')
                if line.strip(): yield json.loads(line, parse_constant=invalid_constant, parse_float=exact_float)
        elif format == 'json':
            yield from json_array_records(source, maximum)
        else: raise ValueError('Streaming input supports json, jsonl, csv or xml')


@contextmanager
def stable_input(source, freeze, check):
    if not freeze:
        yield source
        return
    with tempfile.TemporaryDirectory(prefix='mina-stream-') as directory:
        staged = Path(directory) / 'input'
        with source.open('rb') as original, staged.open('wb') as snapshot:
            before = os.fstat(original.fileno())
            while chunk := original.read(1024 * 1024):
                check()
                snapshot.write(chunk)
            after = os.fstat(original.fileno())
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError('Streaming input changed while the snapshot was being captured')
        yield staged


def execute_file(config, transform, cancelled=None):
    """Consume and write one record at a time; failed output never replaces the target."""
    source = Path(str(config.get('streamInputFile') or '')).expanduser().resolve()
    target = Path(str(config.get('streamOutputFile') or '')).expanduser().resolve()
    if not config.get('streamInputFile') or not config.get('streamOutputFile'): raise ValueError('Streaming input and output paths are required')
    if source == target: raise ValueError('Streaming input and output must be different files')
    maximum = int(config.get('streamMaxRecordBytes') or 1048576)
    if not 256 <= maximum <= 8388608: raise ValueError('Stream record limit must be between 256 bytes and 8 MiB')
    input_format = config.get('streamInputFormat') or 'jsonl'
    output_format = config.get('streamOutputFormat') or 'jsonl'
    if output_format not in ('jsonl', 'json', 'csv', 'xml'):
        raise ValueError('Streaming output supports jsonl, json, csv or xml')
    if output_format == 'xml':
        from lxml import etree

        root = str(config.get('streamOutputRoot') or 'records')
        record_tag = str(config.get('streamOutputRecord') or 'record')
        if any(etree.QName(name).namespace for name in (root, record_tag)):
            raise ValueError('XML output wrapper and record require unqualified element names')
    count = 0
    started = time.monotonic()
    timeout, record_limit = (default if config.get(name) in (None, '') else kind(config[name])
                             for name, kind, default in (('streamTimeoutSeconds', float, 600.0), ('streamMaxRecords', int, 1000000)))
    if not math.isfinite(timeout) or timeout <= 0 or record_limit <= 0: raise ValueError('Positive finite streaming timeout and record limit are required')
    def check():
        if cancelled and cancelled(): raise ValueError('Streaming transformation cancelled')
        if time.monotonic() - started > timeout: raise ValueError('Streaming transformation deadline exceeded')
    descriptor, temporary = tempfile.mkstemp(prefix='.mina-transform-', suffix='.tmp', dir=target.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8', newline='') as sink, \
                stable_input(source, retry_boolean(config.get('streamFreezeInput', False)), check) as input_path:
            writer = None
            if output_format == 'json': sink.write('[')
            if output_format == 'xml': sink.write(f'<?xml version="1.0" encoding="UTF-8"?>\n<{root}>\n')
            for item in records(input_path, input_format, maximum, str(config.get('streamRecordElement') or '').strip(), check):
                check()
                if count >= record_limit: raise ValueError('Streaming record count limit exceeded')
                try:
                    value = transform(item)
                except (ValueError, TypeError, ArithmeticError) as exc:
                    raise ValueError(f'Stream record {count + 1}: {exc}') from exc
                rendered = (etree.tostring(xml_from_value(record_tag, value), encoding='unicode') if output_format == 'xml'
                            else dumps_exact(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')))
                if len(rendered.encode()) > maximum: raise ValueError('Output record exceeds stream record limit')
                if output_format == 'csv':
                    if not isinstance(value, dict): raise ValueError('CSV streaming output requires object records')
                    if writer is None:
                        writer = csv.DictWriter(sink, fieldnames=list(value), lineterminator='\n')
                        writer.writeheader()
                    # Nested values are written as JSON, never as a Python repr.
                    writer.writerow({key: dumps_exact(item, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
                                     if isinstance(item, (dict, list)) else item for key, item in value.items()})
                else:
                    if output_format == 'json' and count: sink.write(',')
                    sink.write(rendered)
                    if output_format in ('jsonl', 'xml'): sink.write('\n')
                count += 1
            if output_format == 'json': sink.write(']')
            if output_format == 'xml': sink.write(f'</{root}>\n')
            sink.flush(); os.fsync(sink.fileno())
        check()
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)
    return {'streamed': True, 'recordsWritten': count, 'outputFile': str(target), 'outputFormat': output_format}
