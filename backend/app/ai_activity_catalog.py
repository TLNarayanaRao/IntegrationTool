"""AI Build activity eligibility, backed by the Studio palette contracts."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from .mapper import activity_occurrence_rules
from .models import CONTINUOUS_EVENT_OPERATIONS, transport_placeholder_message


PALETTE = json.loads(Path(__file__).with_suffix('.json').read_text(encoding='utf-8'))
ACTIVITIES = {(row['type'], row['operation']): row for row in PALETTE}
ALIASES = {('ems', 'queue_sender'): ('ems', 'send'), ('kafka', 'publish'): ('kafka', 'send'),
           ('transform', 'map'): ('mapper', 'map'), ('ai_transform', 'map'): ('mapper', 'map')}
MANUAL = {('java', 'invoke'), ('python', 'invoke'), ('basic', 'external_command')}
BOUNDARIES = {'start', 'end', 'http_response', 'catch', 'throw', 'rethrow', 'call_task'}
HTTP_ENTRIES = {('http_listener', 'listen'), ('rest', 'receiver'), ('soap', 'service')}
CONTEXTUAL = HTTP_ENTRIES | {('confirm', 'acknowledge'), ('sap', 'reply_rfc_bapi'),
                            ('basic', 'sqs_ack'), ('basic', 'cdc_ack'), ('amqp', 'dead_letter')}


def definition(kind, operation):
    key = (kind, operation)
    return ACTIVITIES.get(ALIASES.get(key, key))


def eligibility(row):
    pair = (row['type'], row['operation'])
    if pair in MANUAL:
        return 'manual'
    if pair[0] in BOUNDARIES or pair in CONTEXTUAL or pair[1] in CONTINUOUS_EVENT_OPERATIONS.get(pair[0], ()):
        return 'contextual'
    return 'draftable'


def review_activities(tasks, *, model_generated=False, resources=None):
    resource_types = {resource.id: resource.type for resource in resources or ()}
    for task in tasks:
        for item in task.activities:
            operation = item.config.get('operation') or ''
            if transport_placeholder_message(item.config):
                role = item.config['aiTransportPlaceholder']['role']
                if model_generated or (item.type, operation) != (
                        ('start', 'start') if role == 'source' else ('basic', 'empty')):
                    raise ValueError(f'{task.name} / {item.name}: invalid AI Build transport placeholder.')
                continue
            row = definition(item.type, operation) if isinstance(operation, str) else None
            if not row and operation == '':
                options = [row for row in PALETTE if row['type'] == item.type]
                if len(options) == 1:
                    row = options[0]
                    item.config['operation'] = row['operation']
            if not row:
                raise ValueError(f'{task.name} / {item.name}: unsupported AI Build operation {item.type}/{operation}.')
            if model_generated and eligibility(row) == 'manual':
                raise ValueError(f'{task.name} / {item.name}: add {row["label"]} in Studio with your implementation.')
            mappings = item.config.get('inputMappings') or {}
            if model_generated and (not isinstance(mappings, dict) or any(
                    field == 'operation' or field.startswith(('operation.', 'operation['))
                    for field in [*mappings, *(str(rule.get('target', '')) for rule in activity_occurrence_rules(mappings))])):
                raise ValueError(f'{task.name} / {item.name}: choose a fixed operation and keep Input mappings on data fields.')
            reference = item.config.get('resourceId')
            if reference and (not isinstance(reference, str) or
                              resources is not None and reference not in resource_types or
                              reference in resource_types and row.get('resource') and resource_types[reference] != row['resource']):
                raise ValueError(f'{task.name} / {item.name}: select a compatible {row.get("resource") or "shared"} connection.')


def publication_operation(pair):
    row = definition(*pair)
    if not row:
        return False
    kind, op = row['type'], row['operation']
    return (
        kind == 'file' and op in ('write', 'delete', 'rename', 'copy', 'mkdir')
        or kind in ('ftp', 'sftp') and op in ('put', 'delete')
        or kind in ('jdbc', 'snowflake') and op in ('insert', 'update', 'delete', 'truncate', 'bulk_load')
        or kind in ('amqp', 'jms', 'ems', 'kafka', 'pubsub') and op in ('send', 'send_message', 'publish', 'reply', 'reply_message', 'dead_letter')
        or kind == 'sap' and op in ('post_idoc', 'reply_rfc_bapi', 'idoc_confirmation', 'idoc_acknowledgment')
        or kind == 'basic' and op in ('as2_send', 'as2_mdn_deliver', 's3_put', 'sqs_send', 'sqs_ack', 'cdc_ack', 'mllp_reply')
        or kind == 'basic' and op in ('email_send', 'ldap_modify')
    )


SOURCE_OUTPUTS = {
    ('file', 'read'): 'textContent',
    ('ftp', 'get'): 'content', ('sftp', 'get'): 'content',
    ('http_listener', 'listen'): 'body', ('rest', 'receiver'): 'body', ('soap', 'service'): 'body',
    ('ems', 'queue_receiver'): 'body', ('ems', 'topic_subscriber'): 'body',
    ('jms', 'receive_message'): 'body', ('jms', 'get_queue_message'): 'body',
    ('kafka', 'receive'): 'messages.0.data', ('kafka', 'get'): 'messages.0.data',
    ('pubsub', 'subscribe'): 'Data', ('amqp', 'receive'): 'body', ('amqp', 'get'): 'body',
    ('basic', 'sqs_receive'): 'body',
    ('basic', 's3_event'): 'body', ('basic', 'mllp_receive'): 'message',
}


EXTRA_REQUIREMENTS = {
    ('kafka', 'receive'): {'topic': 'Kafka source topic'},
    ('pubsub', 'publish'): {'topic': 'Pub/Sub target topic'},
    ('pubsub', 'subscribe'): {'subscription': 'Pub/Sub subscription ID'},
    ('kafka', 'publish'): {'topic': 'Kafka target topic'},
    ('http', 'request'): {'url': 'Request URL or shared base URL'},
    ('rest', 'invoke'): {'url': 'Request URL or shared base URL'},
    ('http', 'sse_read'): {'url': 'Event stream URL'},
    ('http', 'websocket_exchange'): {'url': 'WebSocket URL'},
    ('soap', 'request_reply'): {'url': 'SOAP URL or shared base URL'},
    ('excel', 'read'): {'filePath': 'Workbook file path'},
    ('script_transform', 'transform'): {'script': 'Transform script'},
    ('basic', 'asyncapi_validate'): {'asyncApiDocument': 'AsyncAPI document', 'operationId': 'AsyncAPI operation ID'},
    ('basic', 'cloudevent_encode'): {'eventAttributes': 'CloudEvents type and source attributes'},
    ('basic', 'assign'): {'variable': 'Task variable name'},
    ('basic', 'get_process_variable'): {'variable': 'Task variable name'},
    ('basic', 's3_get'): {'bucket': 'S3 bucket', 'objectKey': 'S3 object key'},
    ('basic', 's3_put'): {'bucket': 'S3 bucket', 'objectKey': 'S3 object key'},
    ('basic', 's3_list'): {'bucket': 'S3 bucket'},
    ('basic', 'sqs_send'): {'queueUrl': 'SQS queue URL'},
    ('basic', 'sqs_receive'): {'queueUrl': 'SQS queue URL'},
    ('basic', 's3_event'): {'queueUrl': 'S3 notification queue URL'},
    ('basic', 'cdc_receive'): {'channel': 'PostgreSQL change channel'},
    ('basic', 'email_send'): {'to': 'Recipient email address'},
    ('basic', 'graphql_invoke'): {'url': 'GraphQL endpoint URL or shared base URL'},
    ('basic', 'odata_query'): {'url': 'OData service URL or shared base URL'},
    ('basic', 'ldap_search'): {'baseDn': 'LDAP search base DN'},
    ('sap', 'rfc_bapi_listener'): {'functionName': 'RFC / BAPI function name'},
}


CONNECTION_GAP, TRANSPORT_GAP, REPLY_GAP = '@connection', '@transport', '@reply'

# Key material that Security activities need before they can run. AI Build never
# drafts keys; each must be bound in Studio to a protected environment property.
SECURITY_KEYS = {
    'jwt_sign': lambda cfg: ('jwtSecret', 'JWT HMAC secret property') if str(cfg.get('jwtAlgorithm') or 'RS256').startswith('HS')
    else ('privateKey', 'JWT private key property'),
    'jwt_verify': lambda cfg: ('jwksUrl', 'JWKS URL') if cfg.get('keySource') == 'jwks'
    else ('jwtSecret', 'JWT HMAC secret property') if str(cfg.get('allowedAlgorithms') or 'RS256').strip().startswith('HS')
    else ('publicKey', 'JWT verification public key'),
    'encrypt_payload': lambda cfg: ('recipientPublicKey', 'Recipient public key') if cfg.get('encryptionMode') == 'RSA-OAEP-256'
    else ('encryptionSecret', 'AES-256 key property'),
    'decrypt_payload': lambda cfg: ('', '') if cfg.get('privateKey') else ('encryptionSecret', 'Decryption key property'),
    'sign_payload': lambda cfg: ('signingSecret', 'HMAC signing secret property') if str(cfg.get('signatureAlgorithm') or 'HMAC').startswith('HMAC')
    else ('privateKey', 'Signing private key property'),
    'verify_signature': lambda cfg: ('signingSecret', 'HMAC signing secret property') if str(cfg.get('signatureAlgorithm') or 'HMAC').startswith('HMAC')
    else ('publicKey', 'Signer public key'),
    'webhook_verify': lambda cfg: ('signingSecret', 'Webhook signing secret property'),
    'webhook_sign': lambda cfg: ('signingSecret', 'Webhook signing secret property'),
}


def setup_gaps(task, item, resources):
    """Return (field key, label) pairs an activity still needs before it can run.

    Field keys are editor config keys. CONNECTION_GAP, TRANSPORT_GAP and
    REPLY_GAP mark connection settings, an AI Build transport placeholder and a
    missing companion activity. ``resources`` maps connection IDs to configs.
    """
    cfg = item['config']
    if message := transport_placeholder_message(cfg):
        return [(TRANSPORT_GAP, message)]
    row = definition(item['type'], cfg.get('operation', ''))
    if not row:
        return []
    kind, op = row['type'], row['operation']
    required = {**row['required'], **EXTRA_REQUIREMENTS.get((kind, op), {})}
    if kind == 'pubsub' and op == 'subscribe' and cfg.get('sourceTopic'):
        required['subscription'] = f"Subscription ID connected to {cfg['sourceTopic']}"
    if kind == 'jdbc' and op not in ('metadata', 'health_check', 'truncate'):
        required['sql'] = 'SQL statement'
    if kind == 'timer':
        if cfg.get('scheduleMode') == 'cron':
            required['cronExpression'] = 'Schedule cron expression'
        else:
            required['scheduledDateTime'] = 'First scheduled date/time for deployment'
    bindings = cfg.get('inputMappings')
    if not isinstance(bindings, dict):
        bindings = {}
    reference = cfg.get('resourceId')
    shared = resources.get(reference, {}) if isinstance(reference, str) else {}
    gaps = [(key, label) for key, label in required.items()
            if all(value is None or value == '' for value in (cfg.get(key), bindings.get(key), shared.get(key)))
            and not (key == 'url' and shared.get('baseUrl'))]
    attributes = cfg.get('eventAttributes')
    if (op == 'cloudevent_encode' and not bindings.get('eventAttributes') and isinstance(attributes, dict)
            and not (attributes.get('type') and attributes.get('source'))):
        gaps.append(('eventAttributes', required['eventAttributes']))
    if kind == 'basic' and op in SECURITY_KEYS:
        key, label = SECURITY_KEYS[op](cfg)
        if key and all(value in (None, '') for value in (cfg.get(key), bindings.get(key))):
            gaps.append((key, label))
    if row.get('resource') and not any(key not in ('connectorMode', 'operation') and value not in ('', None)
                                       for key, value in shared.items()):
        gaps.append((CONNECTION_GAP, f'{row["resource"].upper()} connection settings'))
    if kind == 'avro' and cfg.get('avroSchemaId'):
        gaps = [gap for gap in gaps if gap[1] != 'Avro writer schema']
    if (kind, op) == ('sap', 'rfc_bapi_listener') and not any(
            step['type'] == 'sap' and step['config'].get('operation') == 'reply_rfc_bapi'
            for step in task['activities']):
        gaps.append((REPLY_GAP, 'RFC/BAPI Reply for synchronous requests'))
    return gaps


def activity_review(project):
    counts = Counter(map(eligibility, PALETTE))
    resources = {resource['id']: resource.get('config', {}) for resource in project.get('resources', [])}
    findings = []
    for task in project['tasks']:
        for item in task['activities']:
            todo = [label for _, label in setup_gaps(task, item, resources)]
            if todo:
                findings.append({'task': task['name'], 'activity': item['name'], 'fields': list(dict.fromkeys(todo))})
    return {'total': len(PALETTE), **dict(counts), 'setup': findings}
