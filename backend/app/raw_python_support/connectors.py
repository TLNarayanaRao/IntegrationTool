"""Python-native connector implementations for generated applications.

Optional client packages are imported only when their connector is used.
No MINA runtime, bridge, DSL, or project descriptor is required.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any
from .observability import inject_messaging
from ..google_pubsub import create_client as create_pubsub_client, project_id as pubsub_project_id, publisher_batch_delay


_MEMORY_KAFKA: dict[str, asyncio.Queue] = {}
_KAFKA_PRODUCERS: dict[tuple[int, str], Any] = {}
_KAFKA_PRODUCER_LOCKS: dict[tuple[int, str], asyncio.Lock] = {}
_PUBSUB_PUBLISHERS: dict[str, Any] = {}
_PUBSUB_EXECUTOR: ThreadPoolExecutor | None = None
_MEMORY_JMS: dict[tuple[str, str], asyncio.Queue] = {}
_JMS_LISTENERS: dict[str, Any] = {}
_MEMORY_ACKS: dict[str, tuple[asyncio.Queue, Any]] = {}
_AMQP_SETTLEMENTS: dict[str, Any] = {}


def _track_delivery(ctx, ack_id, settle):
    if ctx is None:
        raise RuntimeError('A generated receiver requires its own delivery context')
    pending = ctx.transport.setdefault('brokerDeliveries', {})
    key = str(ack_id)
    if key in pending:
        raise RuntimeError('A generated receiver returned a duplicate acknowledgement handle')
    pending[key] = settle


async def close_kafka() -> None:
    """Flush and stop cached async producers on their owning event loop."""
    producers = list(_KAFKA_PRODUCERS.values())
    _KAFKA_PRODUCERS.clear()
    _KAFKA_PRODUCER_LOCKS.clear()
    if producers:
        await asyncio.gather(*(producer.stop() for producer in producers), return_exceptions=True)


async def close_pubsub() -> None:
    """Flush and close cached Google publishers without blocking the loop."""
    global _PUBSUB_EXECUTOR
    executor, _PUBSUB_EXECUTOR = _PUBSUB_EXECUTOR, None
    if executor is not None:
        await asyncio.to_thread(executor.shutdown, wait=True, cancel_futures=True)
    publishers = list(_PUBSUB_PUBLISHERS.values())
    _PUBSUB_PUBLISHERS.clear()
    def close(client):
        try: client.stop()
        except Exception: pass
        try: client.transport.close()
        except Exception: pass
    if publishers: await asyncio.gather(*(asyncio.to_thread(close, client) for client in publishers))


async def jms(kind: str, operation: str, connection: dict, cfg: dict, payload: Any, ctx=None) -> dict:
    """Direct Python task to JMS bridge; licensed provider JARs remain external."""
    if kind == 'ems' and operation == 'queue_sender':
        operation = 'send'
    receive = operation in {'queue_receiver', 'topic_subscriber', 'receive_message', 'get_queue_message', 'wait_request'}
    send = operation in {'send', 'publish', 'send_message', 'reply', 'reply_message'}
    request_reply = operation == 'request_reply'
    if not (receive or send or request_reply): raise NotImplementedError(f'{kind.upper()} {operation} is unsupported')
    transport = ctx.transport if ctx is not None else {}
    destination = str(cfg.get('destination') or cfg.get('queue') or cfg.get('topic') or (transport.get('replyTo') if send else '') or '')
    if not destination: raise ValueError(f'{kind.upper()} destination is required')
    client_ack = cfg.get('confirmOnSuccess') or str(cfg.get('acknowledgeMode') or 'Auto').strip().lower() not in {'auto', 'automatic'}
    if connection.get('mode') == 'memory':
        queue = _MEMORY_JMS.setdefault((kind, destination), asyncio.Queue())
        if send:
            await queue.put({'body': payload, 'correlationId': cfg.get('correlationId') or transport.get('correlationId'), 'replyTo': cfg.get('replyTo')})
            return {'destination': destination, 'published': True}
        if request_reply:
            from uuid import uuid4
            correlation_id, reply_to = str(cfg.get('correlationId') or uuid4()), str(cfg.get('replyTo') or f'_mina.reply.{uuid4()}')
            await queue.put({'body': payload, 'correlationId': correlation_id, 'replyTo': reply_to})
            reply_queue = _MEMORY_JMS.setdefault((kind, reply_to), asyncio.Queue())
            timeout = max(.001, float(cfg.get('receiveTimeout') or cfg.get('timeoutMs') or 30000) / 1000)
            try:
                while True:
                    reply = await asyncio.wait_for(reply_queue.get(), timeout=timeout)
                    envelope = reply if isinstance(reply, dict) else {'body': reply}
                    if not envelope.get('correlationId') or envelope.get('correlationId') == correlation_id: break
            except asyncio.TimeoutError: return {'destination': destination, 'received': False, 'body': None, 'count': 0}
            return {'destination': destination, 'received': True, 'body': envelope.get('body'), 'count': 1,
                    'headers': {'JMSCorrelationID': envelope.get('correlationId')}}
        try:
            value = await asyncio.wait_for(queue.get(), timeout=max(0.001, float(cfg.get('receiveTimeout') or 30000) / 1000))
        except asyncio.TimeoutError:
            return {'destination': destination, 'body': None, 'count': 0, 'messages': []}
        envelope = value if isinstance(value, dict) and 'body' in value else {'body': value}
        output = {'destination': destination, 'body': envelope.get('body'), 'count': 1,
                  'headers': {'JMSCorrelationID': envelope.get('correlationId'), 'JMSReplyTo': envelope.get('replyTo')},
                  'properties': envelope.get('properties') or {}, 'messages': [{'data': envelope.get('body')}],
                  'correlationId': envelope.get('correlationId'), 'replyTo': envelope.get('replyTo')}
        if client_ack:
            from uuid import uuid4
            delivery_id = str(uuid4())
            _MEMORY_ACKS[delivery_id] = (queue, value)
            output['ackId'] = delivery_id
            if cfg.get('confirmOnSuccess'):
                async def settle(success):
                    acknowledge_jms('memory', delivery_id, success)
                _track_delivery(ctx, delivery_id, settle)
            else:
                output.update(_jmsDeliveryId=delivery_id, _jmsListenerKey='memory')
        return output
    from .native.java_bridge import execute_jms, start_jms_listener, settle_jms_delivery
    options = dict(cfg)
    options['topic'] = operation in {'publish', 'topic_subscriber'} or str(cfg.get('messagingStyle') or '').lower() == 'topic'
    if receive and (client_ack or operation == 'wait_request'):
        key = f'{kind}:{cfg.get("_activityId") or destination}:{destination}'
        listener = _JMS_LISTENERS.get(key)
        if listener is None or listener.process.poll() is not None:
            if listener is not None: listener.close()
            listener = await asyncio.to_thread(start_jms_listener, connection, destination, options)
            _JMS_LISTENERS[key] = listener
        output = await listener.next_event()
        if output.get('event') == 'listening':
            return {'destination': destination, 'body': None, 'count': 0, 'messages': [], 'listening': True}
        body = output.get('body')
        try: body = json.loads(body) if isinstance(body, str) else body
        except ValueError: pass
        delivery_id = str(output.get('deliveryId') or '')
        if not delivery_id: raise RuntimeError('JMS bridge did not return a delivery identifier')
        if cfg.get('confirmOnSuccess'):
            async def settle(success):
                await settle_jms_delivery(listener, delivery_id, success)
            _track_delivery(ctx, delivery_id, settle)
            output.pop('deliveryId', None)
        else:
            output.update(_jmsDeliveryId=delivery_id, _jmsListenerKey=key)
        return {**output, 'body': body, 'count': 1, 'messages': [{'data': body}],
                'replyTo': (output.get('headers') or {}).get('JMSReplyTo'),
                'correlationId': (output.get('headers') or {}).get('JMSCorrelationID'),
                'ackId': delivery_id}
    if send and operation in {'reply', 'reply_message'} and transport.get('listenerKey') and transport.get('deliveryId'):
        listener = _JMS_LISTENERS.get(str(transport['listenerKey']))
        if listener is None: raise RuntimeError('Persistent JMS request session is no longer available')
        listener.reply_jms(str(transport['deliveryId']), payload); transport['completed'] = True
        return {'destination': transport.get('replyTo'), 'correlationId': transport.get('correlationId'), 'replied': True, 'published': True}
    native_operation = 'request' if request_reply else 'receive' if receive else 'send'
    if (send or request_reply) and isinstance(options.get('properties', {}), dict):
        properties = inject_messaging(dict(options.get('properties') or {}))
        if properties:
            options['properties'] = properties
    if send:
        options['correlationId'] = cfg.get('correlationId') or transport.get('correlationId')
        options['replyTo'] = cfg.get('replyTo') or transport.get('replyTo')
    output = await asyncio.to_thread(execute_jms, connection, native_operation, destination,
                                     None if receive else payload, options)
    if receive:
        if not output.get('received'):
            return {'destination': destination, 'body': None, 'count': 0, 'messages': []}
        records = []
        for native in output.get('messages') or [output]:
            body = native.get('body')
            try: body = json.loads(body) if isinstance(body, str) else body
            except ValueError: pass
            records.append({'data': body})
        return {**output, 'body': records[0]['data'], 'count': len(records), 'messages': records}
    if request_reply:
        body = output.get('body')
        try: body = json.loads(body) if isinstance(body, str) else body
        except ValueError: pass
        return {**output, 'body': body, 'count': 1 if output.get('received') else 0}
    return {**output, 'destination': destination, 'published': True}


def acknowledge_jms(listener_key: str, delivery_id: str, success: bool) -> None:
    if listener_key == 'memory':
        queue, value = _MEMORY_ACKS.pop(delivery_id)
        if not success: queue.put_nowait(value)
        return
    listener = _JMS_LISTENERS.get(listener_key)
    if listener is None: raise RuntimeError('Persistent JMS listener is no longer available')
    listener.acknowledge(delivery_id, success)


def close_jms() -> None:
    for listener in _JMS_LISTENERS.values(): listener.close()
    _JMS_LISTENERS.clear()


_SAP_ADAPTER = None


async def jdbc(connection: dict, cfg: dict, transaction=None) -> dict:
    from .native.jdbc import jdbc_adapter
    return await asyncio.to_thread(jdbc_adapter.execute, connection, cfg, transaction, transaction is None)


async def snowflake(operation: str, connection: dict, cfg: dict, payload: Any) -> dict:
    from .native.snowflake import snowflake_adapter
    return await asyncio.to_thread(snowflake_adapter.execute, connection, {**cfg, 'operation': operation}, payload)


async def amqp(operation: str, connection: dict, cfg: dict, payload: Any, ctx=None) -> dict:
    from .native.amqp import amqp_adapter, receive_message
    if cfg.get('confirmOnSuccess'):
        cfg = {**cfg, 'acknowledgeMode': 'Client'}
    destination = str(cfg.get('queueName') or cfg.get('topicName') or cfg.get('entityName') or connection.get('entityName') or 'default')
    if connection.get('mode') == 'memory':
        queue = _MEMORY_JMS.setdefault(('amqp', destination), asyncio.Queue())
        if operation == 'send':
            await queue.put(cfg.get('body', cfg.get('message', payload)))
            return {'sendResult': True, 'destination': destination}
        if operation in {'get', 'receive'}:
            try: body = await asyncio.wait_for(queue.get(), timeout=max(.001, float(cfg.get('receiveTimeout') or 30000) / 1000))
            except asyncio.TimeoutError: return {'received': False, 'body': None, 'UserProperties': {}, 'MessageProperties': {}}
            output = {'received': True, 'body': body, 'destination': destination, 'UserProperties': {}, 'MessageProperties': {}}
            if cfg.get('confirmOnSuccess'):
                from uuid import uuid4
                token = str(uuid4())
                async def settle(success):
                    if not success: queue.put_nowait(body)
                _track_delivery(ctx, token, settle)
                output['ackId'] = token
            return output
    if operation == 'send':
        activity = {**cfg, 'body': cfg.get('body', cfg.get('message', payload))}
        return await asyncio.to_thread(amqp_adapter.send, connection, activity)
    if operation in {'get', 'receive'}:
        message, callback = await receive_message(connection, cfg)
        if not message: return {'received': False, 'body': None, 'UserProperties': {}, 'MessageProperties': {}}
        if callback:
            from uuid import uuid4
            token = str(uuid4())
            if cfg.get('confirmOnSuccess') or getattr(callback, 'workflow_managed', False):
                async def settle(success):
                    await asyncio.shield(asyncio.to_thread(callback if success else callback.release))
                async def reject():
                    await asyncio.shield(asyncio.to_thread(callback, True))
                settle.dead_letter = reject
                _track_delivery(ctx, token, settle)
            else:
                _AMQP_SETTLEMENTS[token] = callback
            message['settlementToken'] = token; message['ackId'] = token
        return {'received': True, **message}
    if operation == 'dead_letter':
        token = str(cfg.get('settlementToken') or cfg.get('ackId') or '')
        pending = ctx.transport.get('brokerDeliveries', {}) if ctx is not None else {}
        if reject := getattr(pending.get(token), 'dead_letter', None):
            pending.pop(token)
            await reject()
            return {'status': 'Success', 'settlementToken': token}
        callback = _AMQP_SETTLEMENTS.pop(token, None)
        if not callback: raise RuntimeError('AMQP settlement token was not found or expired')
        result = callback(True)
        if asyncio.iscoroutine(result): await result
        return {'status': 'Success', 'settlementToken': token}
    raise ValueError(f'Unsupported AMQP operation: {operation}')


async def sap(operation: str, connection: dict, cfg: dict, payload: Any, ctx=None) -> dict:
    """Reuse the standalone SAP Python adapter with an externally installed JCo runtime."""
    global _SAP_ADAPTER
    if _SAP_ADAPTER is None:
        from .native.sap import SapAdapter
        _SAP_ADAPTER = SapAdapter()
    merged = {**connection, **cfg}
    if operation in {'idoc_listener', 'rfc_bapi_listener'}:
        return await _SAP_ADAPTER.receive_idoc(merged)
    if operation == 'reply_rfc_bapi':
        delivery = ctx.transport if ctx is not None else {}
        delivery_id, listener_key = delivery.get('deliveryId'), delivery.get('listenerKey')
        if not delivery_id or not listener_key:
            raise RuntimeError('Reply from RFC/BAPI requires an active inbound RFC delivery')
        response = payload if isinstance(payload, dict) else {'RESULT': payload}
        await asyncio.to_thread(_SAP_ADAPTER.acknowledge_idoc, listener_key, delivery_id, True, response)
        delivery['completed'] = True
        return {'replied': True, 'response': response}
    return await asyncio.to_thread(_SAP_ADAPTER.execute, operation, merged, payload)


def acknowledge_sap(listener_key: str, delivery_id: str, success: bool) -> None:
    if _SAP_ADAPTER is not None:
        _SAP_ADAPTER.acknowledge_idoc(listener_key, delivery_id, success)


async def settle_sap_delivery(transport: dict, success: bool) -> None:
    async def send_decision():
        await asyncio.to_thread(acknowledge_sap, transport['listenerKey'], transport['deliveryId'], success)
        transport['completed'] = True

    # A cancelled asyncio wait cannot interrupt a write already happening in a
    # thread. Let it finish so cleanup never sends rollback after commit.
    operation = asyncio.create_task(send_decision())
    cancelled = None
    while not operation.done():
        try:
            await asyncio.shield(operation)
        except asyncio.CancelledError as error:
            cancelled = error
        except Exception:
            break
    if cancelled is not None:
        try:
            operation.result()
        except Exception as error:
            raise cancelled from error
        raise cancelled
    operation.result()


def close_sap() -> None:
    if _SAP_ADAPTER is not None:
        _SAP_ADAPTER.close_all()


async def kafka(operation: str, connection: dict, cfg: dict, payload: Any, ctx=None) -> dict:
    operation = {'send': 'publish', 'get': 'receive'}.get(operation, operation)
    if cfg.get('confirmOnSuccess'):
        cfg = {**cfg, 'maxMessages': 1}
    topic = str(cfg.get('destination') or cfg.get('topic') or connection.get('topic') or '')
    if not topic: raise ValueError('Kafka topic is required')
    if connection.get('mode') == 'memory':
        queue = _MEMORY_KAFKA.setdefault(topic, asyncio.Queue())
        if operation == 'publish':
            message = cfg.get('message', payload)
            await queue.put(message)
            return {'topic': topic, 'published': True, 'message': message}
        if operation == 'receive':
            count = max(1, int(cfg.get('maxMessages') or 1))
            values = [await queue.get()]
            for _ in range(count - 1):
                if queue.empty(): break
                values.append(queue.get_nowait())
            if cfg.get('confirmOnSuccess'):
                from uuid import uuid4
                token = str(uuid4())
                async def settle(success):
                    if not success:
                        for value in values: queue.put_nowait(value)
                _track_delivery(ctx, token, settle)
                return {'topic': topic, 'count': len(values), 'messages': [{'data': value} for value in values], 'ackId': token}
            return {'topic': topic, 'count': len(values), 'messages': values}
    try:
        from aiokafka import AIOKafkaProducer, AIOKafkaConsumer
    except ImportError as error:
        raise RuntimeError('Kafka requires the optional aiokafka package') from error
    servers = connection.get('bootstrapServers') or connection.get('bootstrap_servers') or 'localhost:9092'
    if operation == 'publish':
        from ..kafka_payload import encode_kafka_value

        publish_started = asyncio.get_running_loop().time()
        options = {
            'bootstrap_servers': servers,
            'client_id': connection.get('clientId') or 'mina-python',
            'acks': cfg.get('acks', 'all'),
            'linger_ms': int(cfg.get('lingerMs') or 0),
            'request_timeout_ms': int(connection.get('requestTimeoutMilliseconds') or 30000),
            'retry_backoff_ms': int(connection.get('retryBackoffMilliseconds') or 100),
        }
        if connection.get('securityProtocol'): options['security_protocol'] = connection['securityProtocol']
        if connection.get('saslMechanism'): options['sasl_mechanism'] = connection['saslMechanism']
        if connection.get('username'): options['sasl_plain_username'] = connection['username']
        if connection.get('password'): options['sasl_plain_password'] = connection['password']
        loop = asyncio.get_running_loop()
        fingerprint = hashlib.sha256(json.dumps(options, sort_keys=True, default=str).encode()).hexdigest()
        producer_key = (id(loop), fingerprint)
        lock_key = (id(loop), str(int(fingerprint, 16) % 64))
        lock = _KAFKA_PRODUCER_LOCKS.setdefault(lock_key, asyncio.Lock())
        one_shot = False
        producer_reused = False
        async with lock:
            producer = _KAFKA_PRODUCERS.get(producer_key)
            if producer is None or getattr(producer, '_closed', False):
                producer = AIOKafkaProducer(**options)
                try:
                    await producer.start()
                except BaseException:
                    # Failed/cancelled startup may already own sockets/tasks.
                    # It has not entered the cache, so shutdown cannot find it.
                    try: await producer.stop()
                    except Exception: pass
                    raise
                one_shot = len(_KAFKA_PRODUCERS) >= 32
                if not one_shot: _KAFKA_PRODUCERS[producer_key] = producer
            else:
                producer_reused = True
        try:
            producer_ready = loop.time()
            message = cfg.get('data', cfg.get('message', payload))
            data = encode_kafka_value(message, cfg.get('valueSerializer'))
            key_bytes = encode_kafka_value(cfg.get('key'), cfg.get('keySerializer'))
            active_headers = inject_messaging(dict(cfg.get('headers') or {}))
            headers = [(str(name), value if isinstance(value, bytes) else str(value).encode()) for name, value in active_headers.items()]
            raw_wait = cfg.get('waitForDelivery', False)
            wait_for_delivery = raw_wait if isinstance(raw_wait, bool) else str(raw_wait).strip().lower() in {'1', 'true', 'yes', 'on'}
            raw_partition = cfg.get('assignCustomPartition', False)
            custom_partition = raw_partition if isinstance(raw_partition, bool) else str(raw_partition).strip().lower() in {'1', 'true', 'yes', 'on'}
            partition_options = {'partition': int(cfg.get('partitionId') or 0)} if custom_partition else {}
            if wait_for_delivery:
                metadata = await producer.send_and_wait(topic, data, key=key_bytes, headers=headers, **partition_options)
                return {'topic': topic, 'partition': metadata.partition, 'offset': metadata.offset, 'published': True,
                        'queued': True, 'deliveryConfirmed': True,
                        'producerReused': producer_reused,
                        'producerSetupMs': round((producer_ready - publish_started) * 1000, 3),
                        'sendAndWaitMs': round((loop.time() - producer_ready) * 1000, 3),
                        'publishLatencyMs': round((loop.time() - publish_started) * 1000, 3)}
            # AIOKafkaProducer batches in the background. Awaiting send() applies
            # local buffer backpressure but deliberately does not await the broker
            # delivery future, preserving high-throughput publisher semantics.
            await producer.send(topic, data, key=key_bytes, headers=headers, **partition_options)
            return {'topic': topic, 'published': True, 'queued': True, 'deliveryConfirmed': False,
                    'producerReused': producer_reused,
                    'producerSetupMs': round((producer_ready - publish_started) * 1000, 3),
                    'sendAndWaitMs': round((loop.time() - producer_ready) * 1000, 3),
                    'publishLatencyMs': round((loop.time() - publish_started) * 1000, 3)}
        finally:
            if one_shot: await producer.stop()
    if operation == 'receive':
        from ..kafka_payload import decode_kafka_value

        custom = cfg.get('assignCustomPartition', False)
        custom = custom if isinstance(custom, bool) else str(custom).lower() in ('true', '1', 'yes', 'on')
        managed = (bool(cfg.get('confirmOnSuccess')) or cfg.get('acknowledge') is False
                   or str(cfg.get('acknowledgeMode', '')).strip().lower()
                   in {'client', 'manual', 'explicit client', 'explicit client dups ok'})
        group_id = cfg.get('groupId') or connection.get('groupId') or 'mina'
        security = {name: connection[key] for name, key in (
            ('security_protocol', 'securityProtocol'), ('sasl_mechanism', 'saslMechanism'),
            ('sasl_plain_username', 'username'), ('sasl_plain_password', 'password')) if connection.get(key)}
        consumer = AIOKafkaConsumer(*([] if custom else [topic]), bootstrap_servers=servers,
                                   group_id=group_id,
                                   auto_offset_reset=cfg.get('autoOffsetReset', cfg.get('offsetReset', 'earliest')),
                                   enable_auto_commit=False if managed else bool(cfg.get('enableAutoCommit', cfg.get('autoCommit', True))),
                                   **security)
        handed_off = False
        try:
            await consumer.start()
            if custom:
                from aiokafka import TopicPartition
                tokens = str(cfg.get('partitionIds') or cfg.get('partitionId') or '0').replace(';', ',').split(',')
                partitions = [TopicPartition(topic, int(value.strip())) for value in tokens if value.strip()]
                consumer.assign(partitions)
                position = str(cfg.get('seekPosition') or '').lower()
                if position == 'custom':
                    for partition in partitions: consumer.seek(partition, int(cfg.get('customOffset') or 0))
                elif position == 'beginning': await consumer.seek_to_beginning(*partitions)
                else: await consumer.seek_to_end(*partitions)
            timeout_ms = cfg.get('timeoutMs')
            if timeout_ms in (None, ''):
                timeout_ms = float(cfg.get('timeout', 1)) * 1000
            batch = await consumer.getmany(timeout_ms=max(0, int(timeout_ms)),
                                           max_records=max(1, min(10000, int(cfg.get('maxMessages') or 1))))
            records = [record for partition in batch.values() for record in partition]
            messages = [
                {'id': f'{record.topic}:{record.partition}:{record.offset}',
                 'topic': record.topic, 'partition': record.partition, 'offset': record.offset,
                 'timestamp': record.timestamp, 'headers': dict(record.headers or ()),
                 'key': decode_kafka_value(record.key, cfg.get('keyDeserializer')),
                 'data': decode_kafka_value(record.value, cfg.get('valueDeserializer'))}
                for record in records
            ]
            result = {'topic': topic, 'count': len(messages), 'messages': messages, 'ackId': None, 'ackIds': []}
            if managed and records:
                from aiokafka import TopicPartition
                from uuid import uuid4
                remaining = len(records)

                async def settle(success, record):
                    nonlocal remaining
                    try:
                        if success:
                            await consumer.commit({TopicPartition(record.topic, record.partition): record.offset + 1})
                    finally:
                        remaining -= 1
                        if remaining == 0:
                            await consumer.stop()

                for record, message in zip(records, messages):
                    token = str(uuid4())
                    _track_delivery(ctx, token, partial(settle, record=record))
                    message['ackId'] = token
                    result['ackIds'].append(token)
                result['ackId'] = result['ackIds'][0]
                handed_off = True
            if len(records) == 1:
                from .observability import messaging_carrier
                carrier = messaging_carrier({'headers': dict(getattr(records[0], 'headers', ()) or ())})
                if carrier:
                    result['headers'] = carrier
            return result
        finally:
            if not handed_off:
                await consumer.stop()
    raise ValueError(f'Unsupported Kafka operation: {operation}')


async def pubsub(operation: str, connection: dict, cfg: dict, payload: Any, ctx=None) -> dict:
    global _PUBSUB_EXECUTOR
    operation = 'pull' if operation == 'subscribe' else operation
    if cfg.get('confirmOnSuccess'):
        cfg = {**cfg, 'acknowledgeMode': 'Client', 'maxMessages': 1}
    try:
        from google.cloud import pubsub_v1
    except ImportError as error:
        raise RuntimeError('Pub/Sub requires google-cloud-pubsub and google-auth') from error
    connection = {**connection, 'projectId': cfg.get('projectId') or connection.get('projectId')}
    if not connection.get('serviceAccountJson') and connection.get('serviceAccount'):
        connection['serviceAccountJson'] = connection['serviceAccount']
    if not connection.get('authenticationType') and not connection.get('emulatorHost'):
        credential_fields = ('serviceAccountJson', 'credentialsJson', 'credentialsFile', 'serviceAccountJsonFile')
        if not any(connection.get(key) for key in credential_fields):
            # Older generated flows used ADC when no credential fields were saved.
            connection['authenticationType'] = 'ADC'
    project_id = pubsub_project_id(connection)
    if operation == 'publish':
        loop = asyncio.get_running_loop(); publish_started = loop.time()
        topic = str(cfg.get('topic') or '')
        publisher_config = {
            **connection,
            'projectId': project_id,
            'enableMessageOrdering': bool(cfg.get('orderingKey')),
            'batchMaxMessages': int(cfg.get('batchMaxMessages') or connection.get('batchMaxMessages') or 100),
            'batchMaxBytes': int(cfg.get('batchMaxBytes') or connection.get('batchMaxBytes') or 1048576),
            'batchDelayThresholdMilliseconds': publisher_batch_delay(cfg, connection),
            'flowControlMaxMessages': int(cfg.get('flowControlMaxMessages') or connection.get('flowControlMaxMessages') or 1000),
            'flowControlMaxBytes': int(cfg.get('flowControlMaxBytes') or connection.get('flowControlMaxBytes') or 10485760),
        }
        fingerprint = hashlib.sha256(json.dumps(publisher_config, sort_keys=True, default=str).encode()).hexdigest()
        one_shot = False
        client = _PUBSUB_PUBLISHERS.get(fingerprint)
        if client is None:
            client = create_pubsub_client(pubsub_v1.PublisherClient, publisher_config, publisher=True)
            one_shot = len(_PUBSUB_PUBLISHERS) >= 32
            if not one_shot: _PUBSUB_PUBLISHERS[fingerprint] = client
        try:
            path = topic if topic.startswith('projects/') else client.topic_path(project_id, topic)
            value = cfg.get('data', cfg.get('message', payload))
            data = value if isinstance(value, bytes) else value.encode() if isinstance(value, str) else json.dumps(value, default=str).encode()
            attributes = {str(key): str(value) for key, value in (cfg.get('attributes') or {}).items()}
            inject_messaging(attributes)
            if _PUBSUB_EXECUTOR is None:
                _PUBSUB_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix='mina-pubsub-send')
            enqueue = partial(client.publish, path, data, ordering_key=str(cfg.get('orderingKey') or ''), **attributes)
            future = await loop.run_in_executor(_PUBSUB_EXECUTOR, enqueue)
            raw_wait = True if one_shot else cfg.get('waitForDelivery', False)
            wait_for_delivery = raw_wait if isinstance(raw_wait, bool) else str(raw_wait).strip().lower() in {'1', 'true', 'yes', 'on'}
            provider_message_id = None
            if wait_for_delivery:
                from concurrent.futures import Future as ConcurrentFuture
                if isinstance(future, ConcurrentFuture):
                    waiter = asyncio.wrap_future(future)
                    waiter.add_done_callback(lambda done: None if done.cancelled() else done.exception())
                    provider_message_id = await asyncio.wait_for(asyncio.shield(waiter), float(cfg.get('publishTimeout') or 60))
                else:
                    provider_message_id = await asyncio.to_thread(future.result, timeout=float(cfg.get('publishTimeout') or 60))
            if not wait_for_delivery and hasattr(future, 'add_done_callback'):
                future.add_done_callback(lambda completed: completed.exception())
            from uuid import uuid4
            message_id = provider_message_id or str(uuid4())
            return {'topic': path, 'messageId': message_id, 'providerMessageId': provider_message_id,
                    'published': True, 'queued': True, 'deliveryConfirmed': wait_for_delivery,
                    'publishLatencyMs': round((loop.time() - publish_started) * 1000, 3)}
        finally:
            if one_shot:
                def close():
                    try: client.stop()
                    finally: client.transport.close()
                await asyncio.to_thread(close)
    if operation == 'pull':
        subscription = str(cfg.get('subscription') or '')
        client = create_pubsub_client(pubsub_v1.SubscriberClient, connection, publisher=False)
        handed_off = False
        try:
            path = subscription if subscription.startswith('projects/') else client.subscription_path(project_id, subscription)
            response = await asyncio.to_thread(client.pull, request={'subscription': path, 'max_messages': max(1, min(1000,int(cfg.get('maxMessages') or 1)))}, timeout=float(cfg.get('receiveTimeout') or cfg.get('timeoutSeconds') or cfg.get('timeout') or 30))
            values = []
            for item in response.received_messages:
                message = item.message
                message_id = getattr(message, 'message_id', None)
                published = getattr(message, 'publish_time', None)
                values.append({'id': message_id, 'messageId': message_id,
                               'data': message.data.decode(errors='replace'), 'ackId': item.ack_id,
                               'attributes': dict(getattr(message, 'attributes', None) or {}),
                               'publishTime': published.isoformat() if published else None})
            mode = str(cfg.get('acknowledgeMode') or 'Auto').strip().lower()
            manual = mode in ('client', 'manual', 'explicit client', 'explicit client dups ok') or cfg.get('acknowledge') is False
            if not manual and response.received_messages:
                await asyncio.to_thread(client.acknowledge, request={'subscription':path,
                    'ack_ids':[item.ack_id for item in response.received_messages]})
            if manual and values and ctx is not None:
                from uuid import uuid4

                outstanding = len(values)

                async def settle(success, native_handle):
                    nonlocal outstanding
                    try:
                        request = {'subscription': path, 'ack_ids': [native_handle]}
                        if success:
                            await asyncio.to_thread(client.acknowledge, request=request)
                        else:
                            await asyncio.to_thread(client.modify_ack_deadline, request={**request, 'ack_deadline_seconds': 0})
                    finally:
                        outstanding -= 1
                        if outstanding == 0:
                            await asyncio.to_thread(client.transport.close)

                for record in values:
                    handle = uuid4().hex
                    _track_delivery(ctx, handle, partial(settle, native_handle=record['ackId']))
                    record['ackId'] = handle
                handed_off = True
            first = values[0] if values else {}
            result = {'subscription': path, 'count': len(values), 'messages': values,
                      'MessageID': first.get('messageId'), 'PublishTime': first.get('publishTime'),
                      'Data': first.get('data'), 'Attributes': first.get('attributes', {}),
                      'AckID': first.get('ackId'), 'ackId': first.get('ackId')}
            if len(values) == 1:
                from .observability import messaging_carrier
                carrier = messaging_carrier({'attributes': first['attributes']})
                if carrier:
                    result['attributes'] = carrier
            return result
        finally:
            if not handed_off:
                await asyncio.to_thread(client.transport.close)
    raise ValueError(f'Unsupported Pub/Sub operation: {operation}')
