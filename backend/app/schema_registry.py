"""Avro keys and values in the Schema Registry wire format (magic byte 0, 4-byte schema ID, Avro datum)."""
import json
import struct
import threading
from io import BytesIO
from time import monotonic
from urllib.parse import quote

from .avro_activity import _studio_value, _writer_value
from .faults import MinaFault

LATEST_SECONDS = 300.0
_MAX_CACHED = 1000
_lock = threading.Lock()
_by_id: dict[tuple, tuple] = {}
_by_subject: dict[tuple, tuple] = {}


def _fault(message, cause=None):
    return MinaFault(message, fault_type='KafkaSchemaRegistryException', cause=type(cause).__name__ if cause else None)


def _remember(cache, key, value):
    with _lock:
        if len(cache) >= _MAX_CACHED:
            cache.pop(next(iter(cache)))
        cache[key] = value


class SchemaRegistry:
    def __init__(self, connection: dict, activity: dict):
        text = str(activity.get('useRegistry')).strip().lower()
        if text in ('false', '0', 'no', 'off') and not activity.get('schemaRegistryUrl'):
            raise _fault('Avro Schema needs "Use Schema Registry" turned on')
        url = str(activity.get('schemaRegistryUrl') or connection.get('schemaRegistryUrl') or '').strip().rstrip('/')
        if not url.lower().startswith(('http://', 'https://')):
            raise _fault('Avro Schema needs a Schema Registry URL (http:// or https://) on the Kafka connection or the activity')
        if str(connection.get('schemaRegistryVendor') or '').strip().lower() == 'apicurio' and '/apis/' not in url:
            url += '/apis/ccompat/v7'  # Apicurio's Confluent-compatible API
        self.url = url
        user = str(connection.get('schemaRegistryUsername') or '')
        self.auth = (user, str(connection.get('schemaRegistryPassword') or '')) if user else None
        self.verify = str(connection.get('schemaRegistryCaLocation') or '').strip()
        self.scope = (url, user)
        self.activity = activity

    def _get(self, path):
        import httpx
        verify = True
        if self.verify:
            import ssl
            try:
                verify = ssl.create_default_context()
                verify.load_verify_locations(self.verify)
            except OSError as exc:
                raise _fault(f'The Schema Registry CA file cannot be read: {self.verify}', exc) from exc
        try:
            with httpx.Client(timeout=15, auth=self.auth, verify=verify) as client:
                response = client.get(self.url + path, headers={'Accept': 'application/vnd.schemaregistry.v1+json, application/json'})
        except httpx.HTTPError as exc:
            raise _fault(f'The Schema Registry could not be reached: {exc}', exc) from exc
        if response.status_code != 200:
            try:
                detail = response.json().get('message')
            except (ValueError, AttributeError):
                detail = None
            raise _fault(f'The Schema Registry returned {response.status_code} for {path}: {detail or response.reason_phrase}')
        try:
            value = response.json()
        except ValueError as exc:
            raise _fault(f'The Schema Registry returned invalid JSON for {path}', exc) from exc
        if not isinstance(value, dict):
            raise _fault(f'The Schema Registry returned an unexpected answer for {path}')
        return value

    def _parse(self, entry):
        kind = str(entry.get('schemaType') or 'AVRO').upper()
        if kind != 'AVRO':
            raise _fault(f'The registered schema is {kind}, not Avro')
        import fastavro
        named: dict = {}
        seen = set()

        def load_references(references):
            for item in references or ():
                key = (item.get('subject'), item.get('version'))
                if key in seen:
                    continue
                seen.add(key)
                child = self._get(f"/subjects/{quote(str(key[0]), safe='')}/versions/{key[1]}")
                load_references(child.get('references'))
                fastavro.parse_schema(json.loads(child['schema']), named_schemas=named)

        try:
            load_references(entry.get('references'))
            return fastavro.parse_schema(json.loads(entry['schema']), named_schemas=named), named
        except MinaFault:
            raise
        except Exception as exc:
            raise _fault(f'The registered Avro schema is not valid: {exc}', exc) from exc

    def schema_by_id(self, schema_id: int):
        key = (*self.scope, schema_id)
        found = _by_id.get(key)
        if found is None:
            found = self._parse(self._get(f'/schemas/ids/{schema_id}'))
            _remember(_by_id, key, found)
        return found

    def schema_for_subject(self, topic: str, part: str):
        """The schema ID, schema and named types to write with: `subject : version`, default `<topic>-value`."""
        setting = str(self.activity.get(f'{part}SchemaSubject') or '').strip()
        subject, separator, version = setting.rpartition(':')
        version = version.strip().lower()
        if not separator or not (version == 'latest' or version.isdigit()):
            subject, version = setting, 'latest'
        subject = subject.strip() or f'{topic}-{part}'
        key = (*self.scope, subject, version)
        found = _by_subject.get(key)
        if found is None or version == 'latest' and monotonic() - found[1] > LATEST_SECONDS:
            entry = self._get(f"/subjects/{quote(subject, safe='')}/versions/{version}")
            schema_id = int(entry['id'])
            by_id = (*self.scope, schema_id)
            parsed = _by_id.get(by_id) or self._parse(entry)
            _remember(_by_id, by_id, parsed)
            found = ((schema_id, *parsed), monotonic())
            _remember(_by_subject, key, found)
        return found[0]

    def encode(self, value, topic: str, part: str):
        if value is None:
            return None
        schema_id, schema, named = self.schema_for_subject(topic, part)
        import fastavro
        if isinstance(value, str) and not (isinstance(schema, str) or isinstance(schema, dict) and schema.get('type') in ('string', 'bytes', 'enum')):
            try:
                value = json.loads(value)  # a JSON document mapped as text
            except ValueError:
                pass
        stream = BytesIO()
        stream.write(b'\0' + struct.pack('>I', schema_id))
        try:
            fastavro.schemaless_writer(stream, schema, _numbers(_writer_value(schema, value, named), schema, named),
                                       strict_allow_default=True)
        except Exception as exc:
            raise MinaFault(f'The Kafka {part} does not match its Avro schema: {exc}',
                            fault_type='KafkaSerializationException', cause=type(exc).__name__) from exc
        return stream.getvalue()

    def decode(self, raw, part: str):
        if raw is None:
            return None
        if len(raw) < 5 or raw[0] != 0:
            raise MinaFault(f'The Kafka {part} is not in the Schema Registry Avro format', fault_type='KafkaSerializationException')
        schema, _ = self.schema_by_id(struct.unpack('>I', raw[1:5])[0])
        import fastavro
        try:
            with BytesIO(raw[5:]) as stream:
                value = fastavro.schemaless_reader(stream, schema, None)
                if stream.read(1):
                    raise ValueError('unexpected bytes after the record')
        except Exception as exc:
            raise MinaFault(f'The Kafka {part} could not be read with its Avro schema: {exc}',
                            fault_type='KafkaSerializationException', cause=type(exc).__name__) from exc
        return _studio_value(value)


def _numbers(value, schema, named):
    """Exact JSON decimals become floats, except where the schema has a decimal field."""
    from decimal import Decimal
    if isinstance(schema, str):
        schema = named.get(schema, {'type': schema})
    if isinstance(schema, list):
        if isinstance(value, Decimal):
            types = [named.get(item, {'type': item}) if isinstance(item, str) else item for item in schema]
            return value if any(item.get('logicalType') == 'decimal' for item in types) else float(value)
        if isinstance(value, (dict, list)):
            wanted = ('record', 'error', 'map') if isinstance(value, dict) else ('array',)
            branches = [item for item in (named.get(item, {'type': item}) if isinstance(item, str) else item for item in schema)
                        if item.get('type') in wanted]
            return _numbers(value, branches[0], named) if len(branches) == 1 else value
        return value
    if isinstance(value, Decimal):
        return value if schema.get('logicalType') == 'decimal' else float(value)
    kind = schema.get('type')
    if isinstance(kind, (dict, list)):
        return _numbers(value, kind, named)
    if kind in ('record', 'error') and isinstance(value, dict):
        fields = {field['name']: field['type'] for field in schema['fields']}
        return {key: _numbers(item, fields[key], named) if key in fields else item for key, item in value.items()}
    if kind == 'map' and isinstance(value, dict):
        return {key: _numbers(item, schema['values'], named) for key, item in value.items()}
    if kind == 'array' and isinstance(value, list):
        return [_numbers(item, schema['items'], named) for item in value]
    return value
