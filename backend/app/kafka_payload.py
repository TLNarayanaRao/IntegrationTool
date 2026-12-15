"""Kafka key and value conversions shared by Studio and direct Python exports."""

import base64
import json

from .faults import MinaFault


def encode_kafka_value(value, serializer='String'):
    if value is None:
        return None
    kind = str(serializer or 'String').lower()
    if kind == 'json':
        return json.dumps(value, separators=(',', ':')).encode()
    if kind == 'byte array':
        if isinstance(value, bytes):
            return value
        try:
            return base64.b64decode(value, validate=True) if isinstance(value, str) else bytes(value)
        except (ValueError, TypeError):
            return str(value).encode()
    if kind == 'avro schema':
        raise MinaFault('Avro Schema serialization requires the configured Schema Registry runtime',
                        fault_type='KafkaSchemaRegistryException')
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(',', ':')).encode()
    return value if isinstance(value, bytes) else str(value).encode()


def decode_kafka_value(raw, deserializer='String'):
    if raw is None:
        return None
    kind = str(deserializer or 'String').lower()
    if kind == 'byte array':
        return base64.b64encode(raw).decode()
    if kind == 'json':
        return json.loads(raw.decode())
    if kind == 'avro schema':
        raise MinaFault('Avro Schema deserialization requires the configured Schema Registry runtime',
                        fault_type='KafkaSchemaRegistryException')
    return raw.decode(errors='replace')
