"""Apache Avro container and single-datum activities."""

import base64
from datetime import date, datetime, time
from decimal import Decimal
from io import BytesIO
import json
import math
from uuid import UUID

from .faults import MinaFault


MAX_BYTES = 64 * 1024 * 1024
MAX_RECORDS = 100_000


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
        return _writer_value(concrete[0], value, named) if value is not None and len(concrete) == 1 else value
    if isinstance(schema, str):
        if schema in named:
            return _writer_value(named[schema], value, named)
        schema = {'type': schema}
    kind = schema['type']
    if isinstance(value, str):
        logical_type = schema.get('logicalType') or ''
        if logical_type == 'decimal':
            return Decimal(value)
        if logical_type == 'date':
            return date.fromisoformat(value)
        if logical_type.startswith('time-'):
            return time.fromisoformat(value)
        if logical_type.startswith(('timestamp-', 'local-timestamp-')):
            return datetime.fromisoformat(value)
        if kind in ('bytes', 'fixed'):
            return base64.b64decode(value, validate=True)
        if kind in ('float', 'double') and value in ('nan', 'inf', '-inf'):
            return float(value)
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
        return fastavro.parse_schema(value, named_schemas=names)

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
            with BytesIO(_bytes(config.get('avroBytes', context['last']))) as stream:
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
        raise MinaFault(str(error), fault_type=fault, cause=type(error).__name__) from error
