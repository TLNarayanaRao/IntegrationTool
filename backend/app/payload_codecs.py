"""Bounded compression and text transcoding for in-flight integration payloads."""

import base64
import binascii
import gzip
import io
import stat
import struct
import unicodedata
import zipfile
import zlib


class PayloadCodecError(ValueError):
    fault_type = 'PayloadCodecError'


DEFAULT_LIMIT = 16 * 1024**2
MAX_LIMIT = 64 * 1024**2
CHUNK = 64 * 1024
ENCODINGS = {
    'utf-8': 'utf-8', 'utf-16le': 'utf-16-le', 'utf-16be': 'utf-16-be',
    'iso-8859-1': 'iso-8859-1', 'windows-1252': 'cp1252', 'ebcdic-cp037': 'cp037',
}
WRAPPERS = {'gzip': 16 + zlib.MAX_WBITS, 'zlib': zlib.MAX_WBITS}
ZIP_METHODS = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
ZIP_DIRECTORY_LIMIT = 2 * 1024**2
WINDOWS_DEVICE_NAMES = {'con', 'prn', 'aux', 'nul', *(f'com{i}' for i in '123456789¹²³'),
                        *(f'lpt{i}' for i in '123456789¹²³')}


def _integer(value, default, minimum, maximum, name):
    if value in (None, ''):
        return default
    text = str(value).strip()
    if len(text) > 8 or not text.isascii() or not text.isdecimal():
        raise PayloadCodecError(f'{name} must be an integer between {minimum} and {maximum}')
    number = int(text)
    if not minimum <= number <= maximum:
        raise PayloadCodecError(f'{name} must be between {minimum} and {maximum}')
    return number


def _encoding(config, key):
    value = str(config.get(key) or 'UTF-8').strip().lower()
    if value not in ENCODINGS:
        raise PayloadCodecError(f'Unsupported {key} character encoding')
    return value


def _encode(value, encoding, maximum, label):
    if not isinstance(value, str):
        raise PayloadCodecError('Map a text string or select the Base64 input format')
    if len(value) > maximum:
        raise PayloadCodecError(f'Payload exceeds the {label} byte limit')
    result = bytearray()
    for offset in range(0, len(value), CHUNK):
        try:
            result.extend(value[offset:offset + CHUNK].encode(ENCODINGS[encoding]))
        except UnicodeEncodeError as error:
            raise PayloadCodecError(f'Text cannot be represented in {encoding} at character {offset + error.start + 1}') from None
        if len(result) > maximum:
            raise PayloadCodecError(f'Payload exceeds the {label} byte limit')
    return result


def _decode(data, encoding):
    try:
        text = data.decode(ENCODINGS[encoding])
    except UnicodeDecodeError as error:
        raise PayloadCodecError(f'Invalid {encoding} text at byte {error.start + 1}') from None
    # A leading byte-order mark is an encoding signature, not text: keeping it
    # would fail conversion to single-byte targets such as ISO-8859-1.
    return text[1:] if encoding.startswith('utf-') and text.startswith('\ufeff') else text


def _binary(value, maximum):
    if isinstance(value, (bytes, bytearray, memoryview)):
        if memoryview(value).nbytes > maximum:
            raise PayloadCodecError('Payload exceeds the input byte limit')
        return bytes(value)
    elif isinstance(value, str):
        if len(value) > 4 * ((maximum + 2) // 3):
            raise PayloadCodecError('Payload exceeds the input byte limit')
        try:
            data = base64.b64decode(value, validate=True)
        except (ValueError, binascii.Error):
            raise PayloadCodecError('Payload must be standard Base64 with valid padding') from None
    else:
        raise PayloadCodecError('Map a Base64 string or binary data')
    if len(data) > maximum:
        raise PayloadCodecError('Payload exceeds the input byte limit')
    return data


def _decompress(data, algorithm, maximum):
    decoder = zlib.decompressobj(WRAPPERS[algorithm])
    result = bytearray()
    members = 1
    for offset in range(0, len(data), CHUNK):
        chunk = data[offset:offset + CHUNK]
        while chunk:
            if decoder.eof:
                if algorithm != 'gzip':
                    raise PayloadCodecError('Unexpected data after the zlib stream')
                if members == 1024:
                    raise PayloadCodecError('Gzip stream exceeds 1024 members')
                decoder = zlib.decompressobj(WRAPPERS[algorithm])
                members += 1
            try:
                result.extend(decoder.decompress(chunk, maximum - len(result) + 1))
            except zlib.error:
                raise PayloadCodecError(f'Invalid or corrupted {algorithm} stream') from None
            if len(result) > maximum:
                raise PayloadCodecError('Payload exceeds the output byte limit')
            chunk = decoder.unused_data if decoder.eof else decoder.unconsumed_tail
    if not decoder.eof:
        raise PayloadCodecError(f'Incomplete {algorithm} stream')
    return result


class _ZipBuffer(io.BytesIO):
    def __init__(self, maximum):
        super().__init__()
        self.maximum = maximum

    def write(self, data):
        if self.tell() + len(data) > self.maximum:
            raise PayloadCodecError('ZIP exceeds the output byte limit')
        return super().write(data)


class _ZipNames:
    def __init__(self):
        self.entries = set()
        self.files = set()
        self.directories = set()

    def add(self, name, directory=False):
        path = name.removesuffix('/') if directory else name
        parts = path.split('/')
        if len(path) > 1024 or len(parts) > 32 or any(
            not part or part in ('.', '..') or part.endswith((' ', '.'))
            or part.split('.', 1)[0].rstrip().casefold() in WINDOWS_DEVICE_NAMES
            or any(char in '\\:<>"|?*' or unicodedata.category(char) in ('Cc', 'Cs')
                   # Joined emoji and Persian names need format characters; only those that disguise a name are refused.
                   or char in '\u200b\u2060\ufeff' or '\u202a' <= char <= '\u202e' or '\u2066' <= char <= '\u2069' for char in part)
            for part in parts
        ):
            raise PayloadCodecError('ZIP entry paths must be safe relative file or directory names using forward slashes')
        normalized = unicodedata.normalize('NFC', path).casefold()
        ancestors = set()
        parent, _, _ = normalized.rpartition('/')
        while parent:
            ancestors.add(parent)
            parent, _, _ = parent.rpartition('/')
        if normalized in self.entries or ancestors & self.files or (not directory and normalized in self.directories):
            raise PayloadCodecError('ZIP contains duplicate entry paths or a file/directory collision')
        self.entries.add(normalized)
        self.directories.update(ancestors)
        (self.directories if directory else self.files).add(normalized)
        return path


def _pack_zip(config, payload, input_limit, output_limit, entry_limit):
    entries = config.get('entries', payload.get('entries') if isinstance(payload, dict) else payload)
    if not isinstance(entries, list):
        raise PayloadCodecError('Map ZIP entries as an array of file records')
    if len(entries) > entry_limit:
        raise PayloadCodecError('ZIP exceeds the entry count limit')
    level = _integer(config.get('payloadCompressionLevel'), 6, 0, 9, 'Compression level')
    method = zipfile.ZIP_DEFLATED if level else zipfile.ZIP_STORED
    input_bytes = 0
    directory_bytes = 0
    names = _ZipNames()
    with _ZipBuffer(output_limit) as stream:
        with zipfile.ZipFile(stream, 'w', compression=method, compresslevel=level, allowZip64=False) as archive:
            for index, entry in enumerate(entries, 1):
                if not isinstance(entry, dict) or not isinstance(entry.get('entryPath'), str):
                    raise PayloadCodecError(f'ZIP entry {index} requires an entry path')
                name = names.add(entry['entryPath'])
                directory_bytes += 46 + len(name.encode('utf-8'))
                if directory_bytes > ZIP_DIRECTORY_LIMIT:
                    raise PayloadCodecError('ZIP exceeds the directory metadata limit')
                text = entry.get('textContent')
                binary = entry.get('binaryContent')
                if (text is None) == (binary is None):
                    raise PayloadCodecError(f'ZIP entry {index} requires exactly one of Text content or Base64 content')
                remaining = input_limit - input_bytes
                data = _encode(text, 'utf-8', remaining, 'input') if text is not None else _binary(binary, remaining)
                input_bytes += len(data)
                archive.writestr(zipfile.ZipInfo(name), data, compress_type=method, compresslevel=level)
        output_bytes = stream.tell()
        with stream.getbuffer() as archive_bytes:
            binary_content = base64.b64encode(archive_bytes).decode('ascii')
    return {'binaryContent': binary_content, 'entryCount': len(entries),
            'inputBytes': input_bytes, 'outputBytes': output_bytes}


def _check_zip_directory(data, entry_limit):
    # Bound central-directory metadata before ZipFile allocates its entry index.
    signature = data.rfind(b'PK\x05\x06', max(0, len(data) - 65557))
    if signature < 0 or signature + 22 > len(data):
        raise PayloadCodecError('Invalid ZIP central directory')
    disk, directory_disk, disk_entries, entries, size, offset, comment = struct.unpack_from('<4H2IH', data, signature + 4)
    if disk or directory_disk or disk_entries != entries or entries == 65535 or size == 0xFFFFFFFF or offset == 0xFFFFFFFF:
        raise PayloadCodecError('ZIP64 and split ZIP archives are unsupported for payload activities')
    if signature + 22 + comment != len(data) or offset + size > signature:
        raise PayloadCodecError('Invalid ZIP central directory')
    if entries > entry_limit:
        raise PayloadCodecError('ZIP exceeds the entry count limit')
    if size > ZIP_DIRECTORY_LIMIT:
        raise PayloadCodecError('ZIP exceeds the directory metadata limit')
    return entries


def _unpack_zip(payload, input_limit, output_limit, entry_limit):
    if isinstance(payload, dict):
        payload = payload.get('binaryContent')
    data = _binary(payload, input_limit)
    expected_entries = _check_zip_directory(data, entry_limit)
    output_bytes = 0
    entries = []
    files = []
    names = _ZipNames()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if len(archive.infolist()) > entry_limit:
            raise PayloadCodecError('ZIP exceeds the entry count limit')
        if len(archive.infolist()) != expected_entries:
            raise PayloadCodecError('ZIP entry count does not match the central directory')
        for info in archive.infolist():
            directory = info.is_dir()
            name = names.add(info.orig_filename, directory)
            mode = stat.S_IFMT(info.external_attr >> 16) if info.create_system == 3 else 0
            if mode not in (0, stat.S_IFDIR if directory else stat.S_IFREG):
                raise PayloadCodecError('ZIP entries must be regular files or directories')
            if info.flag_bits & 1 or info.compress_type not in ZIP_METHODS:
                raise PayloadCodecError('ZIP entries must use Store or Deflate without encryption')
            if directory:
                if info.file_size:
                    raise PayloadCodecError('ZIP directories cannot include file data')
                continue
            if info.file_size > output_limit - output_bytes:
                raise PayloadCodecError('Expanded ZIP exceeds the output byte limit')
            output_bytes += info.file_size
            files.append((info, name))
        for info, name in files:
            with archive.open(info) as entry:
                raw = entry.read(info.file_size + 1)
            if len(raw) != info.file_size:
                raise PayloadCodecError('ZIP entry size does not match the central directory')
            entries.append({'entryPath': name, 'binaryContent': base64.b64encode(raw).decode('ascii'), 'byteCount': len(raw)})
    return {'entries': entries, 'entryCount': len(entries), 'inputBytes': len(data), 'outputBytes': output_bytes}


def execute(operation, config, payload):
    input_limit = _integer(config.get('maxPayloadInputBytes'), DEFAULT_LIMIT, 1, MAX_LIMIT, 'Input byte limit')
    output_limit = _integer(config.get('maxPayloadOutputBytes'), DEFAULT_LIMIT, 1, MAX_LIMIT, 'Output byte limit')
    if operation in {'pack_zip_payload', 'unpack_zip_payload'}:
        entry_limit = _integer(config.get('maxArchiveEntries'), 256, 1, 4096, 'ZIP entry count limit')
        try:
            if operation == 'pack_zip_payload':
                return _pack_zip(config, payload, input_limit, output_limit, entry_limit)
            return _unpack_zip(payload, input_limit, output_limit, entry_limit)
        except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, NotImplementedError, zlib.error, UnicodeError) as error:
            raise PayloadCodecError('ZIP archive or compressed entry is invalid or unsupported') from error
    if operation == 'transcode_payload_text':
        source, target = _encoding(config, 'sourceEncoding'), _encoding(config, 'targetEncoding')
        data = _binary(payload, input_limit)
        text = _decode(data, source)
        output = _encode(text, target, output_limit, 'output')
        metadata = {'text': text, 'sourceEncoding': source, 'targetEncoding': target}
    else:
        algorithm = str(config.get('payloadCompression') or 'GZIP').lower()
        if algorithm not in WRAPPERS:
            raise PayloadCodecError('Choose GZIP or Zlib compression')
        metadata = {'payloadCompression': 'GZIP' if algorithm == 'gzip' else 'Zlib'}
        if operation == 'compress_payload':
            source_format = config.get('payloadSourceFormat') or 'Text'
            if source_format == 'Text':
                data = _encode(payload, _encoding(config, 'sourceEncoding'), input_limit, 'input')
            elif source_format == 'Base64':
                data = _binary(payload, input_limit)
            else:
                raise PayloadCodecError('Choose Text or Base64 input')
            level = _integer(config.get('payloadCompressionLevel'), 6, 0, 9, 'Compression level')
            output = gzip.compress(data, compresslevel=level, mtime=0) if algorithm == 'gzip' else zlib.compress(data, level)
            if len(output) > output_limit:
                raise PayloadCodecError('Payload exceeds the output byte limit')
        elif operation == 'decompress_payload':
            data = _binary(payload, input_limit)
            output = _decompress(data, algorithm, output_limit)
            result_format = config.get('payloadResultFormat') or 'Base64'
            if result_format == 'Text':
                target = _encoding(config, 'targetEncoding')
                metadata.update(text=_decode(output, target), targetEncoding=target)
            elif result_format != 'Base64':
                raise PayloadCodecError('Choose Base64 or Text output')
        else:
            raise PayloadCodecError('Unknown payload operation')
    return {**metadata, 'binaryContent': base64.b64encode(output).decode('ascii'),
            'inputBytes': len(data), 'outputBytes': len(output)}
