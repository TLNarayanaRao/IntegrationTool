"""Apache Avro container and single-datum activities."""

import base64
from datetime import date, datetime, time, timezone
from decimal import Decimal
from io import BytesIO
import json
import math
from uuid import UUID

from .faults import MinaFault
from .json_exact import scalar_text


MAX_BYTES = 64 * 1024 * 1024
MAX_RECORDS = 100_000
# Compressed container blocks may expand; bound the decoded binary size.
MAX_DECODED_BYTES = 256 * 1024 * 1024
CONTAINER_MAGIC = b'Obj\x01'


def _read_long(data, position):
    shift = result = 0
    while True:
        if position >= len(data):
            raise ValueError('Truncated Avro container header or block')
        byte = data[position]
        position += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return (result >> 1) ^ -(result & 1), position
        shift += 7
        if shift > 63:
            raise ValueError('Invalid Avro variable-length integer')


def _read_bytes(data, position):
    size, position = _read_long(data, position)
    if size < 0 or position + size > len(data):
        raise ValueError('Truncated Avro container header or block')
    return bytes(data[position:position + size]), position + size


def _zero_width_arrays(schema):
    """Reject arrays whose items encode in zero bytes.

    Such an array declares its item count in a few bytes, so a tiny payload
    could otherwise expand to billions of values.
    """
    named = dict(schema.get('__named_schemas') or {}) if isinstance(schema, dict) else {}

    def collect(node):
        if isinstance(node, list):
            for item in node: collect(item)
        elif isinstance(node, dict):
            if node.get('type') in ('record', 'error', 'enum', 'fixed') and isinstance(node.get('name'), str):
                named.setdefault(node['name'], node)
            for key in ('type', 'items', 'values'):
                if isinstance(node.get(key), (dict, list)): collect(node[key])
            for field in node.get('fields') or ():
                if isinstance(field, dict): collect(field.get('type'))

    def zero(node, active):
        if isinstance(node, str):
            if node == 'null': return True
            if node in named and node not in active: return zero(named[node], active | {node})
            return False
        if not isinstance(node, dict): return False  # A union writes its branch index.
        kind = node.get('type')
        if isinstance(kind, (dict, list)): return zero(kind, active)
        if kind == 'null': return True
        if kind == 'fixed': return node.get('size') == 0
        if kind in ('record', 'error'):
            active = active | {node.get('name')}
            return all(zero(field.get('type'), active) for field in node.get('fields') or ())
        return False

    def check(node, seen):
        if isinstance(node, list):
            for item in node: check(item, seen)
        elif isinstance(node, str):
            if node in named and node not in seen:
                seen.add(node)
                check(named[node], seen)
        elif isinstance(node, dict):
            if node.get('type') == 'array' and zero(node.get('items'), frozenset()):
                raise ValueError('Avro arrays of zero-byte items (null, empty records or zero-size fixed) are not supported')
            for key in ('type', 'items', 'values'):
                if key in node: check(node[key], seen)
            for field in node.get('fields') or ():
                if isinstance(field, dict): check(field.get('type'), seen)

    collect(schema)
    check(schema, set())


def _check_container(data):
    """Bound record counts and decompressed block sizes before fastavro decodes blocks."""
    if bytes(data[:4]) != CONTAINER_MAGIC:
        return None  # fastavro reports the invalid header.
    position, metadata = 4, {}
    while True:
        count, position = _read_long(data, position)
        if count == 0: break
        if count < 0:
            count = -count
            _, position = _read_long(data, position)
        for _ in range(count):
            key, position = _read_bytes(data, position)
            value, position = _read_bytes(data, position)
            metadata[key] = value
    position += 16
    codec = metadata.get(b'avro.codec', b'null').decode('utf-8', errors='replace') or 'null'
    if codec not in ('null', 'deflate', 'bzip2', 'xz', 'lz4'):
        raise ValueError(f'Avro container codec {codec!r} is not supported; use null, deflate, bzip2, xz or lz4')
    records = decoded = 0
    while position < len(data):
        count, position = _read_long(data, position)
        if count < 0:
            raise ValueError('Invalid Avro container block record count')
        block, position = _read_bytes(data, position)
        position += 16
        records += count
        if records > MAX_RECORDS:
            raise ValueError('Avro input exceeds 100,000 records')
        remaining = MAX_DECODED_BYTES - decoded
        if codec == 'null':
            size = len(block)
        elif codec == 'lz4':
            size = int.from_bytes(block[:4], 'little') if len(block) >= 4 else 0
        else:
            if codec == 'deflate':
                import zlib
                decoder = zlib.decompressobj(-15)
            elif codec == 'bzip2':
                import bz2
                decoder = bz2.BZ2Decompressor()
            else:
                import lzma
                decoder = lzma.LZMADecompressor()
            try:
                size = len(decoder.decompress(block, remaining + 1))
            except Exception as error:
                raise ValueError(f'Invalid {codec} Avro container block: {error}') from None
        decoded += size
        if decoded > MAX_DECODED_BYTES:
            raise ValueError('Decompressed Avro container exceeds 256 MiB')
    schema = metadata.get(b'avro.schema')
    return json.loads(schema.decode('utf-8')) if schema else None


class AvroBuffer(BytesIO):
    def write(self, data):
        if self.tell() + len(data) > MAX_BYTES:
            raise ValueError('Avro output exceeds 64 MiB')
        return super().write(data)


def _bytes(value):
    if isinstance(value, dict):
        value = next((value[key] for key in ('avroBytes', 'bytes', 'binaryContent', 'content', 'body')
                      if value.get(key) is not None), None)
    if isinstance(value, str):
        if len(value) > ((MAX_BYTES + 2) // 3) * 4:
            raise ValueError('Avro input exceeds 64 MiB')
        value = base64.b64decode(value, validate=True)
    if not isinstance(value, (bytes, bytearray, memoryview)) or len(value) > MAX_BYTES:
        raise ValueError('Map Avro bytes or base64 content up to 64 MiB')
    return value


def _studio_value(value):
    if isinstance(value, dict):
        return {key: _studio_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_studio_value(item) for item in value]
    if isinstance(value, bytes):
        return base64.b64encode(value).decode('ascii')
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (Decimal, UUID)):
        return str(value)
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def _writer_value(schema, value, named):
    """Restore the logical and binary values represented as text in Studio."""
    if isinstance(schema, list):
        concrete = [item for item in schema if item != 'null' and item != {'type': 'null'}]
        if value is not None and len(concrete) == 1:
            return _writer_value(concrete[0], value, named)
        if not any(isinstance(item, dict) and item.get('logicalType') for item in concrete):
            # A database value in a union of plain types: the number or text it stands for.
            if isinstance(value, Decimal):
                whole = value.is_finite() and value == value.to_integral_value() and ('long' in concrete or 'int' in concrete)
                return int(value) if whole else float(value)
            if 'string' in concrete and not isinstance(value, (bytes, bytearray)):
                return scalar_text(value) or value
        return value
    if isinstance(schema, str):
        if schema in named:
            return _writer_value(named[schema], value, named)
        schema = {'type': schema}
    kind = schema['type']
    logical_type = schema.get('logicalType') or ''
    if logical_type == 'decimal' and isinstance(value, (int, float)) and not isinstance(value, bool):
        return Decimal(str(value))  # a JSON number
    if isinstance(value, Decimal) and logical_type != 'decimal':
        if kind in ('float', 'double'):
            return float(value)
        if kind in ('int', 'long') and value.is_finite() and value == value.to_integral_value():
            return int(value)
    if kind == 'string' and isinstance(value, (datetime, date, time, UUID)):
        return scalar_text(value)
    if isinstance(value, str):
        if logical_type == 'decimal':
            return Decimal(value)
        if logical_type == 'date':
            if len(value) > 10 and datetime.fromisoformat(value).time() == time():
                return datetime.fromisoformat(value).date()  # a database date with its 00:00:00
            return date.fromisoformat(value)
        if logical_type.startswith('time-'):
            return time.fromisoformat(value)
        if logical_type.startswith(('timestamp-', 'local-timestamp-')):
            value = datetime.fromisoformat(value)
        if kind in ('bytes', 'fixed'):
            return base64.b64decode(value, validate=True)
        if kind in ('float', 'double') and value in ('nan', 'inf', '-inf'):
            return float(value)
    if isinstance(value, datetime) and value.tzinfo is None and logical_type.startswith('timestamp-'):
        # The Avro library reads such a time as UTC on Windows and as local time on Linux. It is always UTC here.
        return value.replace(tzinfo=timezone.utc)
    if kind in ('record', 'error') and isinstance(value, dict):
        fields = {field['name']: field['type'] for field in schema['fields']}
        return {key: _writer_value(fields[key], item, named) if key in fields else item for key, item in value.items()}
    if kind == 'map' and isinstance(value, dict):
        return {key: _writer_value(schema['values'], item, named) for key, item in value.items()}
    if kind == 'array' and isinstance(value, list):
        return [_writer_value(schema['items'], item, named) for item in value]
    return value


def run_avro(operation, config, context):
    fault = 'AvroParseException' if operation == 'parse' else 'AvroRenderException'
    try:
        import fastavro
    except ImportError as error:
        raise MinaFault('Install fastavro to use Avro activities', fault_type=fault) from error

    def schema(key, names=None):
        value = config.get(key)
        schema_id = config.get(key + 'Id')
        if value in (None, '') and schema_id:
            value = (config.get('_avroSchemaAssets') or {}).get(schema_id)
            if value is None:
                assets = getattr(context.get('project'), 'schemas', ())
                from .models import find_schema
                selected = find_schema(assets, schema_id)
                value = selected.content if selected else None
            if value is None:
                raise ValueError(f'Avro project schema was not found: {schema_id}')
        if value is None or value == '':
            return None
        if isinstance(value, str) and value.lstrip().startswith(('{', '[', '"')):
            value = json.loads(value)
        if not isinstance(value, (dict, list, str)):
            raise ValueError('An Avro schema must be an object, union array, or primitive name')
        try:
            return fastavro.parse_schema(value, named_schemas=names)
        except fastavro.schema.UnknownType as error:
            raise ValueError(f'The Avro schema uses the type {str(error)!r}, which is not an Avro type and is not defined in the schema') from error
        except KeyError as error:
            raise ValueError(f'The Avro schema is not valid: {error} is missing') from error
        except (TypeError, AttributeError) as error:
            raise ValueError('The Avro schema is not valid') from error

    def single_object_header(writer_schema):
        canonical = fastavro.schema.to_parsing_canonical_form(writer_schema)
        return b'\xc3\x01' + bytes.fromhex(fastavro.schema.fingerprint(canonical, 'CRC-64-AVRO'))

    cancelled = context.get('_formatCancelled')

    def check_cancelled():
        if cancelled and cancelled():
            raise ValueError('Avro processing was cancelled')

    try:
        if operation not in ('parse', 'render'):
            raise ValueError('Avro operation must be parse or render')
        mode = str(config.get('avroMode') or 'container').strip().lower()
        if mode not in ('container', 'datum', 'single-object'):
            raise ValueError('Avro mode must be container, datum, or single-object')
        named_schemas = {}
        writer_schema = schema('avroSchema', named_schemas)
        if operation == 'parse':
            data = _bytes(config.get('avroBytes', context['last']))
            if mode == 'container':
                embedded = _check_container(data)
                if embedded is not None:
                    _zero_width_arrays(fastavro.parse_schema(embedded))
            elif writer_schema is not None:
                _zero_width_arrays(writer_schema)
            with BytesIO(data) as stream:
                reader_schema = schema('avroReaderSchema')
                if mode != 'container':
                    if writer_schema is None:
                        raise ValueError('Parsing a binary datum requires its writer schema')
                    if mode == 'single-object' and stream.read(10) != single_object_header(writer_schema):
                        raise ValueError('Avro single-object header does not match the writer schema fingerprint')
                    value = fastavro.schemaless_reader(stream, writer_schema, reader_schema)
                    if stream.read(1):
                        raise ValueError('Trailing bytes after the Avro datum')
                    return {'value': _studio_value(value), 'recordCount': 1}
                records = []
                for record in fastavro.reader(stream, reader_schema=reader_schema or writer_schema):
                    check_cancelled()
                    if len(records) == MAX_RECORDS:
                        raise ValueError('Avro input exceeds 100,000 records')
                    records.append(_studio_value(record))
                return {'value': records, 'recordCount': len(records)}

        if writer_schema is None:
            raise ValueError('Rendering Avro requires a writer schema')
        value = config.get('value', context['last'])
        codec = str(config.get('avroCodec') or 'null').strip().lower()
        if codec not in ('null', 'deflate') or mode != 'container' and codec != 'null':
            raise ValueError('Use null or deflate compression for containers, and null for a single value')
        with AvroBuffer() as stream:
            if mode != 'container':
                if mode == 'single-object':
                    stream.write(single_object_header(writer_schema))
                fastavro.schemaless_writer(stream, writer_schema, _writer_value(writer_schema, value, named_schemas), strict_allow_default=True)
                count = 1
            else:
                values = value if isinstance(value, list) else [value]
                count = len(values)
                if count > MAX_RECORDS:
                    raise ValueError('Avro output exceeds 100,000 records')

                def records():
                    for item in values:
                        check_cancelled()
                        yield _writer_value(writer_schema, item, named_schemas)

                fastavro.writer(stream, writer_schema, records(), codec=codec, strict_allow_default=True)
            return {'avroBytes': base64.b64encode(stream.getbuffer()).decode('ascii'),
                    'byteCount': stream.tell(), 'recordCount': count}
    except Exception as error:
        # fastavro has separate exception families for schema parsing, resolution and binary decoding.
        message = str(error) or ('The Avro data ends before the value is complete' if isinstance(error, EOFError) else type(error).__name__)
        raise MinaFault(message, fault_type=fault, cause=type(error).__name__) from error
