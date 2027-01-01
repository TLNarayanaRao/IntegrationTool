"""Cloud object/queue operations and leased PostgreSQL change events."""
from .json_exact import dumps_exact
from .text_safety import XML_ILLEGAL, utf8_bytes
import base64
import json
import os
import uuid
from contextlib import closing


def _required(config, key):
    value = config.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{key} is required')
    return value


def _bounded(config, key, default, minimum, maximum):
    raw = config.get(key)
    if raw is None or raw == '':
        raw = default  # a cleared field has the default
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)) or (
            isinstance(raw, float) and not raw.is_integer()):
        raise ValueError(f'{key} must be an integer')
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f'{key} must be an integer') from None
    if not minimum <= value <= maximum:
        raise ValueError(f'{key} must be between {minimum} and {maximum}')
    return value


def _aws(service, config):
    try:
        import boto3
        from botocore.config import Config
    except ImportError as exc:
        raise ValueError('Install boto3 to use AWS activities') from exc
    return boto3.session.Session().client(service, region_name=config.get('region') or None, config=Config(
        connect_timeout=5, read_timeout=30, retries={'mode': 'standard', 'total_max_attempts': 2}))


def _s3(operation, config, payload):
    bucket = _required(config, 'bucket')
    with closing(_aws('s3', config)) as client:
        if operation == 's3_list':
            args = {'Bucket': bucket, 'Prefix': config.get('prefix') or '',
                    'MaxKeys': _bounded(config, 'limit', 100, 1, 1000)}
            if config.get('continuationToken'):
                args['ContinuationToken'] = config['continuationToken']
            result = client.list_objects_v2(**args)
            return {'objects': [{'key': item['Key'], 'size': item['Size'], 'etag': item.get('ETag'),
                                 'lastModified': item['LastModified'].isoformat() if item.get('LastModified') else None}
                                for item in result.get('Contents', [])],
                    'continuationToken': result.get('NextContinuationToken')}
        args = {'Bucket': bucket, 'Key': _required(config, 'objectKey')}
        limit = _bounded(config, 'maxBytes', 1048576, 1, 16777216)
        if operation == 's3_get':
            result = client.get_object(**args)
            with closing(result['Body']) as stream:
                expected = result.get('ContentLength')
                if expected is not None and expected > limit:
                    raise ValueError('S3 object exceeds the configured byte limit')
                content = bytearray()
                while True:
                    chunk = stream.read(min(65536, limit + 1 - len(content)))
                    if not chunk:
                        break
                    if len(content) + len(chunk) > limit:
                        raise ValueError('S3 object exceeds the configured byte limit')
                    content.extend(chunk)
                if expected is not None and len(content) != expected:
                    raise ValueError('S3 object length does not match ContentLength')
            return {'key': args['Key'], 'contentBase64': base64.b64encode(content).decode('ascii'),
                    'contentType': result.get('ContentType'), 'size': len(content), 'etag': result.get('ETag')}
        if operation != 's3_put':
            raise ValueError('Unsupported S3 operation')
        if config.get('contentBase64') is not None:
            encoded = config['contentBase64']
            if len(encoded) > 4 * ((limit + 2) // 3):
                raise ValueError('S3 upload exceeds the configured byte limit')
            content = base64.b64decode(encoded, validate=True)
        elif isinstance(payload, (bytes, bytearray, memoryview)):
            content = bytes(payload)
        elif isinstance(payload, str):
            content = utf8_bytes(payload, 'The S3 content')
        else:
            content = dumps_exact(payload, ensure_ascii=False, allow_nan=False).encode()
        if len(content) > limit:
            raise ValueError('S3 upload exceeds the configured byte limit')
        if config.get('contentType'):
            args['ContentType'] = config['contentType']
        protection = '' if config.get('ifAbsent') is None else str(config['ifAbsent']).strip().lower()
        if protection in ('true', '1', 'yes', 'on'):
            args['IfNoneMatch'] = '*'
        elif protection not in ('false', '0', 'no', 'off', ''):
            raise ValueError('ifAbsent must be a boolean')
        result = client.put_object(**args, Body=content)
        return {'key': args['Key'], 'etag': result.get('ETag'), 'versionId': result.get('VersionId')}


def _sqs(operation, config, payload):
    args = {'QueueUrl': _required(config, 'queueUrl')}
    with closing(_aws('sqs', config)) as client:
        if operation == 'sqs_send':
            if isinstance(payload, (bytes, bytearray, memoryview)):
                # SQS message bodies are text. Send UTF-8 bytes as text; other
                # binary content must be Base64-encoded by the flow first.
                try:
                    body = bytes(payload).decode('utf-8')
                except UnicodeDecodeError:
                    raise ValueError('SQS message body must be UTF-8 text; Base64-encode binary payloads first') from None
            else:
                body = payload if isinstance(payload, str) else dumps_exact(payload, ensure_ascii=False, allow_nan=False)
                if not isinstance(payload, str) and XML_ILLEGAL.search(body):
                    body = dumps_exact(payload, allow_nan=False)  # as JSON escapes
            if refused := XML_ILLEGAL.search(body):
                raise ValueError(f'Amazon SQS does not accept the character U+{ord(refused[0]):04X} (position {refused.start()}) in a message. '
                                 'Send the text inside a JSON object, or Base64-encode it first')
            if config.get('messageGroupId'):
                args['MessageGroupId'] = config['messageGroupId']
            if config.get('deduplicationId'):
                args['MessageDeduplicationId'] = config['deduplicationId']
            result = client.send_message(**args, MessageBody=body)
            return {'messageId': result['MessageId']}
        if operation == 'sqs_ack':
            client.delete_message(**args, ReceiptHandle=_required(config, 'receiptHandle'))
            return {'acknowledged': True}
        if operation not in {'sqs_receive', 's3_event'}:
            raise ValueError('Unsupported SQS operation')
        result = client.receive_message(**args, MaxNumberOfMessages=1, AttributeNames=['ApproximateReceiveCount'],
            WaitTimeSeconds=_bounded(config, 'waitSeconds', 10, 0, 20),
            VisibilityTimeout=_bounded(config, 'visibilitySeconds', 120, 1, 43200))
        messages = result.get('Messages') or []
        if not messages:
            return {'received': False}
        message = messages[0]
        output = {'received': True, 'messageId': message['MessageId'],
                  'body': message['Body'], 'receiptHandle': message['ReceiptHandle'],
                  'receiveCount': int((message.get('Attributes') or {}).get('ApproximateReceiveCount') or 1)}
        if operation == 's3_event':
            event = json.loads(output['body'])
            if not isinstance(event, dict):
                raise ValueError('Expected an S3 bucket notification')
            if event.get('Type') == 'Notification' and isinstance(event.get('Message'), str):
                event = json.loads(event['Message'])  # the bucket notifies an SNS topic that feeds the queue
                if not isinstance(event, dict):
                    raise ValueError('Expected an S3 bucket notification')
            if event.get('Event') == 's3:TestEvent':
                output['records'] = []
            else:
                from urllib.parse import unquote_plus
                records = event.get('Records')
                if not isinstance(records, list) or not records:
                    raise ValueError('Expected S3 bucket notification records')
                output['records'] = [{'eventName': record['eventName'], 'bucket': record['s3']['bucket']['name'],
                                      'key': unquote_plus(record['s3']['object']['key']),
                                      'versionId': record['s3']['object'].get('versionId')}
                                     for record in records if record.get('eventSource') == 'aws:s3']
                if len(output['records']) != len(records):
                    raise ValueError('Only S3 notifications are supported')
        return output


def _cdc(operation, config):
    dsn = os.environ.get('MINA_POSTGRES_CDC_DSN')
    if not dsn:
        raise ValueError('Set MINA_POSTGRES_CDC_DSN to use PostgreSQL change capture')
    channel = _required(config, 'channel')
    if operation == 'cdc_ack':
        if config.get('changeId') in (None, ''):
            raise ValueError('changeId is required')
        change_id = _bounded(config, 'changeId', None, 1, 2 ** 63 - 1)
        lease_token = _required(config, 'leaseToken')
    import psycopg
    try:
        with psycopg.connect(dsn, connect_timeout=5, options='-c statement_timeout=10000') as db:
            if operation == 'cdc_ack':
                changed = db.execute(
                    "DELETE FROM mina_cdc.changes WHERE channel=%s AND id=%s AND lease_token=%s AND lease_until>clock_timestamp()",
                    (channel, change_id, lease_token)).rowcount
                if not changed:
                    raise ValueError('Change receipt expired or was already acknowledged')
                return {'acknowledged': True}
            if operation != 'cdc_receive':
                raise ValueError('Unsupported PostgreSQL change capture operation')
            token = str(uuid.uuid4())
            row = db.execute("""
                WITH candidate AS (
                    SELECT id FROM mina_cdc.changes WHERE channel=%s AND lease_until<=clock_timestamp()
                    ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1
                )
                UPDATE mina_cdc.changes AS change SET lease_token=%s,
                    lease_until=clock_timestamp()+make_interval(secs => %s)
                FROM candidate WHERE change.id=candidate.id
                RETURNING change.id,change.operation,change.source_table,change.old_row,change.new_row
                """, (channel, token, _bounded(config, 'visibilitySeconds', 120, 1, 86400))).fetchone()
            if row is None:
                return {'received': False}
            return {'received': True, 'changeId': row[0], 'operation': row[1], 'table': row[2],
                    'before': row[3], 'after': row[4], 'leaseToken': token}
    except psycopg.Error:
        raise ValueError('PostgreSQL change capture is unavailable. Check the connection and mina_cdc schema.') from None


def execute(operation, config, payload):
    try:
        if operation == 's3_event' or operation.startswith('sqs_'):
            return _sqs(operation, config, payload)
        if operation.startswith('s3_'):
            return _s3(operation, config, payload)
        return _cdc(operation, config)
    except Exception as error:
        # The activity contract declares ActivityError. Keep the original
        # exception (and its AWS response metadata) for retry fault matching.
        if not getattr(error, 'fault_type', None):
            try:
                error.fault_type = 'ActivityError'
            except AttributeError:
                pass
        raise
