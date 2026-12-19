"""Kafka key and value conversions shared by Studio and Engine Python."""

import base64
import re
from collections import deque
from threading import Lock
import json

from .faults import MinaFault


def kafka_number(value, field, maximum=2147483647):
    text = str(value).strip()
    if not re.fullmatch(r'[0-9]{1,19}', text) or int(text) > maximum:
        raise MinaFault(f'Kafka {field} must be an integer between 0 and {maximum}', fault_type='ValidationException')
    return int(text)


def kafka_assignment(cfg, custom, topic_count=1):
    partition, offset = cfg.get('partition'), cfg.get('offset')
    if not custom and partition in (None, '') and offset in (None, ''):
        return None
    if partition in (None, ''):
        partition = cfg.get('partitionIds')
        if partition in (None, ''):
            partition = cfg.get('partitionId') or 0
    partitions = {}
    for token in re.split('[,;]', str(partition)):
        if not token.strip():
            continue
        first, separator, last = token.partition('-')
        start = kafka_number(first, 'partition')
        end = kafka_number(last, 'partition') if separator else start
        if start > end or (len(partitions) + end - start + 1) * max(topic_count, 1) > 10000:
            raise MinaFault('Kafka partition ranges must be ascending and limited to 10000 assignments', fault_type='ValidationException')
        partitions.update(dict.fromkeys(range(start, end + 1)))
    if not partitions:
        raise MinaFault('Specify a Kafka partition', fault_type='ValidationException')
    seek = str(cfg.get('seekPosition') or ('end' if custom else 'current')).strip().lower()
    positions = {'current': -1000, 'beginning': -2, 'end': -1}
    if offset not in (None, '') or seek == 'custom':
        offset = kafka_number(offset if offset not in (None, '') else cfg.get('customOffset'), 'offset', 9223372036854775807)
    elif seek in positions:
        offset = positions[seek]
    else:
        raise MinaFault('Invalid Kafka seek position', fault_type='ValidationException')
    return set(partitions), offset


def kafka_batch_output(topic, records):
    first = records[0] if records else {}
    return {'topic': first.get('topic', topic), 'messages': records, 'count': len(records),
            'partition': first.get('partition'), 'offset': first.get('offset'),
            'timestamp': first.get('timestamp'), 'headers': first.get('headers', {}),
            'ackId': first.get('ackId'), 'ackIds': [r['ackId'] for r in records if r.get('ackId')]}


class KafkaBatch:
    """Only advance past a confirmed prefix of each partition's delivered records."""
    def __init__(self, consumer, messages):
        self.consumer = consumer
        self.lock = Lock()
        self.remaining = len(messages)
        self.queues = {}
        self.confirmed = set()
        for message in messages:
            self.queues.setdefault((message.topic(), message.partition()), deque()).append(message)

    def settle(self, message, confirm):
        with self.lock:
            try:
                if not confirm:
                    return  # Leave a gap so this and every later offset can be redelivered.
                queue = self.queues[message.topic(), message.partition()]
                self.confirmed.add(id(message))
                last = None
                while queue and id(queue[0]) in self.confirmed:
                    last = queue.popleft()
                    self.confirmed.remove(id(last))
                if last is not None:
                    try:
                        result = self.consumer.commit(message=last, asynchronous=False)
                        if any(part.error for part in result or ()):
                            raise RuntimeError('Kafka offset commit was rejected by the broker')
                    except Exception:
                        # Never advance the partition again following a failed commit.
                        queue.appendleft(last)
                        raise
            finally:
                self.remaining -= 1
                if self.remaining == 0:
                    self.consumer.close()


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
