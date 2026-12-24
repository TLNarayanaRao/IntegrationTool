"""Deterministic plain-English understanding for AI Build.

``understand(text)`` turns a free-form integration requirement into a structured
interpretation: sources, destinations, trigger and schedule, business rules,
routing, retries, error handling, enrichment, operations, field mappings,
formats, acknowledgements, assumptions and open questions. It works offline
and never calls a model.

Techniques: text normalization, typo tolerance (Damerau-Levenshtein distance
against a domain vocabulary), a system and synonym lexicon, sentence and clause
segmentation, verb/preposition role resolution, coreference of it/them to the
last named system, condition and number parsing, schedule-to-cron parsing and
field-mapping phrase extraction.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

# ---------------------------------------------------------------------------
# Systems lexicon. Each alias is a regular expression over normalized lowercase
# text. ``weak`` aliases are generic nouns (API, database, folder) that yield to
# a specific system named in the same phrase.

_V = 'vendor'
SYSTEMS: dict[str, dict] = {
    'kafka': {'label': 'Kafka', 'aliases': [r'(?:apache\s+|confluent\s+)?kafka'], 'event': True,
              'source': ('kafka', 'receive'), 'target': ('kafka', 'publish'), 'protocol': 'kafka'},
    'pubsub': {'label': 'Google Pub/Sub', 'aliases': [r'(?:(?:gcp|google(?:\s+cloud)?)\s+)?pub\s*/\s*sub', r'pubsub', r'pub\s+sub'],
               'event': True, 'source': ('pubsub', 'subscribe'), 'target': ('pubsub', 'publish'), 'protocol': 'pub/sub'},
    'ems': {'label': 'EMS', 'aliases': [r'ems'], 'event': True,
            'source': ('ems', 'queue_receiver'), 'target': ('ems', 'queue_sender'), 'protocol': 'ems'},
    'jms': {'label': 'JMS / IBM MQ', 'aliases': [r'jms', r'ibm\s+mq', r'websphere\s+mq', r'active\s*mq', r'mq\s*series', r'mq'],
            'event': True, 'source': ('jms', 'receive_message'), 'target': ('jms', 'send_message'), 'protocol': 'jms'},
    'amqp': {'label': 'AMQP / RabbitMQ', 'aliases': [r'rabbit\s*mq', r'rabbit', r'amqp', r'(?:azure\s+)?service\s+bus', r'asb'],
             'event': True, 'source': ('amqp', 'receive'), 'target': ('amqp', 'send'), 'protocol': 'amqp'},
    'sqs': {'label': 'Amazon SQS', 'aliases': [r'(?:amazon\s+|aws\s+)?sqs'], 'event': True,
            'source': ('basic', 'sqs_receive'), 'target': ('basic', 'sqs_send'), 'protocol': 'sqs'},
    's3': {'label': 'Amazon S3', 'aliases': [r'(?:amazon\s+|aws\s+)?s3'],
           'source': ('basic', 's3_get'), 'target': ('basic', 's3_put'), 'protocol': 's3'},
    'sftp': {'label': 'SFTP', 'aliases': [r'sftp'], 'source': ('sftp', 'get'), 'target': ('sftp', 'put'), 'protocol': 'sftp'},
    'ftp': {'label': 'FTP', 'aliases': [r'ftps?'], 'source': ('ftp', 'get'), 'target': ('ftp', 'put'), 'protocol': 'ftp'},
    'file': {'label': 'File system', 'aliases': [r'(?:local|shared|network)\s+(?:folder|directory|drive|disk)', r'file\s+share',
                                                  r'nas(?:\s+share)?', r'file\s*system', r'on\s+disk'],
             'weak_aliases': [r'folder', r'directory', r'local\s+(?:path|file)', r'(?:the\s+)?local\s+disk',
                              # A bare file path names the local file system ("write them to /exports/sales.csv").
                              r'/(?:[\w{}.$-]+/)*[\w{}$-][\w{}.$-]*\.(?:csv|tsv|json|jsonl|ndjson|xml|txt|dat|edi|pdf|gz|zip|parquet|avro|log|out)',
                              r'[a-z]:\\(?:[\w .$-]+\\)*[\w$-][\w.$-]*\.(?:csv|tsv|json|jsonl|ndjson|xml|txt|dat|edi|pdf|gz|zip|parquet|avro|log|out)'],
             'source': ('file', 'read'), 'target': ('file', 'write'), 'protocol': 'file'},
    'http': {'label': 'HTTP / REST', 'aliases': [r'(?:get|post|put|patch|delete)\s+/[\w{}./-]+'],
             'weak_aliases': [r'rest(?:ful)?\s+(?:api|endpoint|service)', r'web\s*hooks?', r'apis?', r'endpoints?', r'micro-?services?',
                              r'https?(?:\s+endpoint)?', r'(?<!the\s)(?<!all\s)rest(?!\s+of\b)'],
             'source': ('rest', 'receiver'), 'target': ('http', 'request'), 'protocol': 'rest'},
    'soap': {'label': 'SOAP', 'aliases': [r'soap'], 'source': ('soap', 'service'), 'target': ('soap', 'request_reply'), 'protocol': 'soap'},
    'graphql': {'label': 'GraphQL', 'aliases': [r'graph\s*ql'], 'source': ('basic', 'graphql_invoke'),
                'target': ('basic', 'graphql_invoke'), 'protocol': 'graphql'},
    'email': {'label': 'Email', 'aliases': [r'e-?mails?', r'mailbox', r'inbox', r'smtp', r'imap', r'[\w.+-]+@[\w-]+\.[\w.-]+'],
              'event': True, 'source': ('basic', 'email_receive'), 'target': ('basic', 'email_send'), 'protocol': 'email'},
    'ldap': {'label': 'LDAP / Active Directory', 'aliases': [r'ldap(?:\s+directory)?', r'active\s+directory'],
             'source': ('basic', 'ldap_search'), 'target': ('basic', 'ldap_modify'), 'protocol': 'ldap'},
    'jdbc': {'label': 'Database (JDBC)', 'aliases': [r'postgre(?:s|sql)?', r'psql', r'oracle', r'my\s*sql', r'sql\s+server', r'mssql',
                                                       r'db2', r'maria\s*db', r'sybase', r'jdbc', r'rdbms', r'sqlite3?',
                                                       r'(?:amazon\s+|aws\s+)?redshift', r'(?:amazon\s+|aws\s+)?aurora', r'teradata',
                                                       r'azure\s+sql(?:\s+database)?', r'cockroach\s*db', r'timescale\s*db', r'greenplum',
                                                       r'click\s*house', r'informix', r'hana\s+(?:db|database)'],
             'weak_aliases': [r'databases?', r'dbs?', r'tables?'],
             'source': ('jdbc', 'query'), 'target': ('jdbc', 'insert'), 'protocol': 'jdbc'},
    'snowflake': {'label': 'Snowflake', 'aliases': [r'snowflake'], 'source': ('snowflake', 'query'),
                  'target': ('snowflake', 'insert'), 'protocol': 'snowflake'},
    'sap_rfc': {'label': 'SAP RFC/BAPI', 'aliases': [r'(?:sap\s+)?rfc(?:\s*/\s*bapi)?', r'bapi'],
                'source': ('sap', 'invoke_rfc_bapi'), 'target': ('sap', 'invoke_rfc_bapi'), 'protocol': 'rfc/bapi'},
    'sap': {'label': 'SAP (IDoc)', 'aliases': [r'sap(?:\s+(?:erp|ecc|s/4\s*hana|s/4|s4\s*hana))?', r's/4\s*hana', r's/4', r's4\s*hana',
                                                r'ecc', r'idocs?'],
            'event': True, 'source': ('sap', 'idoc_listener'), 'target': ('sap', 'post_idoc'), 'protocol': 'sap'},
    'as2': {'label': 'AS2', 'aliases': [r'as2'], 'source': ('basic', 'as2_receive'), 'target': ('basic', 'as2_send'), 'protocol': 'as2'},
    'excel': {'label': 'Excel workbook', 'aliases': [r'excel(?:\s+(?:workbook|spreadsheet|file))?', r'xlsx', r'spreadsheets?', r'workbooks?'],
              'weak_aliases': [r'/(?:[\w{}.$-]+/)*[\w{}$-][\w{}.$-]*\.xlsx?'],
              'source': ('excel', 'read'), 'target': ('excel', 'write'), 'protocol': 'excel'},
    'websocket': {'label': 'WebSocket', 'aliases': [r'web\s*sockets?'], 'event': True,
                  'source': ('http', 'websocket_exchange'), 'target': ('http', 'websocket_exchange'), 'protocol': 'websocket'},
    'sse': {'label': 'Server-sent events', 'aliases': [r'server[- ]sent\s+events?', r'sse'], 'event': True,
            'source': ('http', 'sse_read'), 'target': ('http', 'request'), 'protocol': 'sse'},
    'cdc': {'label': 'Change data capture', 'aliases': [r'cdc', r'change\s+data\s+capture', r'change\s+feed'], 'event': True,
            'source': ('basic', 'cdc_receive'), 'target': None, 'protocol': 'cdc'},
    # SaaS and stores without a native MINA connector: REST fallback.
    'sns': {'label': 'Amazon SNS', 'aliases': [r'(?:amazon\s+|aws\s+)?sns'], 'kind': _V},
    'gcs': {'label': 'Google Cloud Storage', 'aliases': [r'gcs', r'google\s+cloud\s+storage', r'cloud\s+storage'], 'kind': _V},
    'azure_blob': {'label': 'Azure Blob Storage', 'aliases': [r'(?:azure\s+)?blob(?:\s+storage)?', r'adls(?:\s*gen2)?', r'azure\s+data\s+lake'],
                   'kind': _V},
    'salesforce': {'label': 'Salesforce', 'aliases': [r'salesforce', r'sfdc'], 'kind': _V},
    'servicenow': {'label': 'ServiceNow', 'aliases': [r'service\s*now', r'snow\s+(?:api|instance)'], 'kind': _V},
    'workday': {'label': 'Workday', 'aliases': [r'workday'], 'kind': _V},
    'netsuite': {'label': 'NetSuite', 'aliases': [r'net\s*suite'], 'kind': _V},
    'dynamics': {'label': 'Microsoft Dynamics 365', 'aliases': [r'(?:microsoft\s+|ms\s+)?dynamics(?:\s+365|\s+crm|\s+ax|\s+nav)?', r'd365'],
                 'kind': _V},
    'shopify': {'label': 'Shopify', 'aliases': [r'shopify'], 'kind': _V},
    'stripe': {'label': 'Stripe', 'aliases': [r'stripe'], 'kind': _V},
    'zendesk': {'label': 'Zendesk', 'aliases': [r'zendesk'], 'kind': _V},
    'hubspot': {'label': 'HubSpot', 'aliases': [r'hub\s*spot'], 'kind': _V},
    'slack': {'label': 'Slack', 'aliases': [r'slack'], 'kind': _V},
    'teams': {'label': 'Microsoft Teams', 'aliases': [r'(?:microsoft|ms)\s+teams', r'teams\s+(?:channel|chat|webhook)'], 'kind': _V},
    'jira': {'label': 'Jira', 'aliases': [r'jira'], 'kind': _V},
    'mongodb': {'label': 'MongoDB', 'aliases': [r'mongo\s*db', r'mongo'], 'kind': _V},
    'elasticsearch': {'label': 'Elasticsearch', 'aliases': [r'elastic\s*search', r'elastic', r'open\s*search'], 'kind': _V},
    'bigquery': {'label': 'BigQuery', 'aliases': [r'big\s*query'], 'kind': _V},
    'dynamodb': {'label': 'DynamoDB', 'aliases': [r'dynamo\s*db', r'dynamo'], 'kind': _V},
    'eventhubs': {'label': 'Azure Event Hubs', 'aliases': [r'(?:azure\s+)?event\s*hubs?'], 'kind': _V, 'event': True},
    'kinesis': {'label': 'Amazon Kinesis', 'aliases': [r'(?:amazon\s+|aws\s+)?kinesis'], 'kind': _V, 'event': True},
    # Stores and brokers reached through their REST or HTTP gateway APIs.
    'cosmosdb': {'label': 'Azure Cosmos DB', 'aliases': [r'(?:azure\s+)?cosmos\s*(?:db)?'], 'kind': _V},
    'cassandra': {'label': 'Apache Cassandra', 'aliases': [r'(?:apache\s+)?cassandra', r'scylla\s*(?:db)?', r'astra\s*db'], 'kind': _V},
    'redis': {'label': 'Redis', 'aliases': [r'redis(?:\s+streams?)?'], 'kind': _V},
    'nats': {'label': 'NATS', 'aliases': [r'nats(?:\s+jetstream)?', r'jetstream'], 'kind': _V, 'event': True},
    'eventgrid': {'label': 'Azure Event Grid', 'aliases': [r'(?:azure\s+)?event\s*grid'], 'kind': _V, 'event': True},
    'pulsar': {'label': 'Apache Pulsar', 'aliases': [r'(?:apache\s+)?pulsar'], 'kind': _V, 'event': True},
    'sap_successfactors': {'label': 'SAP SuccessFactors', 'aliases': [r'success\s*factors'], 'kind': _V},
    'twilio': {'label': 'Twilio', 'aliases': [r'twilio'], 'kind': _V},
    'sendgrid': {'label': 'SendGrid', 'aliases': [r'send\s*grid'], 'kind': _V},
    'github': {'label': 'GitHub', 'aliases': [r'git\s*hub'], 'kind': _V},
    'google_sheets': {'label': 'Google Sheets', 'aliases': [r'google\s+sheets?', r'gsheets?'], 'kind': _V},
    'airtable': {'label': 'Airtable', 'aliases': [r'airtable'], 'kind': _V},
    'quickbooks': {'label': 'QuickBooks', 'aliases': [r'quick\s*books', r'qbo'], 'kind': _V},
    'xero': {'label': 'Xero', 'aliases': [r'xero'], 'kind': _V},
    'marketo': {'label': 'Marketo', 'aliases': [r'marketo'], 'kind': _V},
    'okta': {'label': 'Okta', 'aliases': [r'okta'], 'kind': _V},
}
for _system in SYSTEMS.values():
    _system.setdefault('kind', 'native')
    _system.setdefault('weak_aliases', [])
    if _system['kind'] == _V:
        _system.update(source=('rest', 'invoke'), target=('rest', 'invoke'), protocol='rest')
VENDOR_SYSTEMS = {key for key, row in SYSTEMS.items() if row['kind'] == _V}
EVENT_SYSTEMS = {key for key, row in SYSTEMS.items() if row.get('event')}
NAMES = {key: row['label'] for key, row in SYSTEMS.items()}

OPERATION_ACTIVITIES = {
    'aggregate': ('basic', 'aggregate_messages'), 'split': ('basic', 'split_records'), 'deduplicate': ('basic', 'deduplicate'),
    'validate_document': ('basic', 'validate_document'), 'encrypt': ('basic', 'encrypt_payload'),
    'decrypt': ('basic', 'decrypt_payload'), 'sign': ('basic', 'sign_payload'), 'verify_signature': ('basic', 'verify_signature'),
    'jwt_sign': ('basic', 'jwt_sign'), 'jwt_verify': ('basic', 'jwt_verify'), 'mask': ('basic', 'data_mask'),
    'compress': ('basic', 'compress_payload'), 'decompress': ('basic', 'decompress_payload'), 'zip': ('basic', 'pack_zip_payload'),
    'unzip': ('basic', 'unpack_zip_payload'), 'cache': ('basic', 'cache_put'), 'rate_limit': ('basic', 'rate_limit'),
    'claim_check': ('basic', 'claim_check_store'), 'resequence': ('basic', 'resequence'), 'join': ('basic', 'join_records'),
    'edi_parse': ('basic', 'edi_parse'), 'edi_render': ('basic', 'edi_render'), 'edi_ack': ('basic', 'edi_ack_create'),
    'cloudevent': ('basic', 'cloudevent_encode'), 'watermark': ('basic', 'watermark_read'),
    'webhook_verify': ('basic', 'webhook_verify'), 'webhook_sign': ('basic', 'webhook_sign'), 'hash': ('basic', 'hash_payload'),
    'schedule_window': ('basic', 'schedule_window'), 'template': ('basic', 'render_template'),
    'json_patch': ('basic', 'json_patch'), 'odata': ('basic', 'odata_query'),
}

# ---------------------------------------------------------------------------
# Normalization and typo tolerance

TYPOS = {
    'evry': 'every', 'evey': 'every', 'mapp': 'map', 'emial': 'email', 'emai': 'email', 'midnite': 'midnight', 'postgre': 'postgres',
    'tabel': 'table', 'minuts': 'minutes', 'mins': 'minutes', 'min': 'minute', 'hrs': 'hours', 'hr': 'hour', 'secs': 'seconds',
    'sec': 'second', 'thru': 'through', 'pls': 'please', 'plz': 'please', 'msgs': 'messages', 'msg': 'message', 'db': 'db',
    'ques': 'queue', 'que': 'queue', 'recv': 'receive', 'evnts': 'events', 'nite': 'night', 'tonite': 'tonight',
    'oracel': 'oracle', 'kafak': 'kafka', 'postgress': 'postgres', 'postgresl': 'postgresql', 'kakfa': 'kafka', 'pubsb': 'pubsub', 'weekdys': 'weekdays',
}
VOCABULARY = sorted({
    'kafka', 'postgres', 'postgresql', 'oracle', 'mysql', 'salesforce', 'snowflake', 'rabbitmq', 'rabbit', 'elasticsearch', 'elastic',
    'search', 'servicenow', 'workday', 'netsuite', 'dynamics', 'shopify', 'stripe', 'zendesk', 'hubspot', 'slack', 'jira', 'mongodb',
    'bigquery', 'dynamodb', 'kinesis', 'pubsub', 'graphql', 'websocket', 'server', 'bucket', 'database', 'databse', 'table', 'folder',
    'directory', 'archive', 'schedule', 'scheduled', 'every', 'minutes', 'minute', 'hours', 'seconds', 'second', 'daily', 'weekly',
    'nightly', 'midnight', 'morning', 'evening', 'receive', 'received', 'subscribe', 'subscription', 'publish', 'published', 'events',
    'email', 'emails', 'mailbox', 'active', 'customer', 'customers', 'address', 'shipments', 'shipment', 'fields', 'field', 'mapping',
    'retry', 'retries', 'insert', 'upload', 'upsert', 'webhook', 'webhooks', 'endpoint', 'storage', 'azure', 'amazon', 'google',
    'message', 'messages', 'queue', 'topic', 'attachment', 'enrich', 'lookup', 'weekdays', 'weekends', 'monday', 'tuesday',
    'wednesday', 'thursday', 'friday', 'saturday', 'sunday', 'hourly', 'records', 'invoices', 'orders', 'excel', 'spreadsheet',
    'workbook', 'filter', 'reject', 'validate', 'acknowledge', 'notification', 'notifications', 'failure', 'failed', 'consume',
    'listen', 'transform', 'exponential', 'backoff', 'deliver', 'forward', 'oracle', 'teams', 'microsoft', 'activemq',
    'decrypt', 'encrypt', 'compress', 'decompress', 'deduplicate', 'aggregate', 'resequence', 'sequence', 'signature',
    'cancelled', 'payload', 'payloads', 'transaction', 'transactions', 'employees', 'inventory', 'warehouse', 'snapshot',
    'cassandra', 'redis', 'cosmos', 'redshift', 'sqlite', 'teradata', 'pulsar', 'jetstream', 'twilio', 'sendgrid', 'airtable',
    'quickbooks', 'marketo', 'enumerate', 'weekday',
})
COMMON = set(r'''
a about above after again against all also always am an and any are as at be because been before being below between both but by
can could did do does doing down during each few for from further had has have having he her here hers him his how i if in into is it
its itself just me more most my no nor not now of off on once only or other our ours out over own same she should so some such than
that the their theirs them then there these they this those through to too under until up very was we were what when where which
while who whom why will with would you your event even ever post posts most cost host hosts stable able file files five fine mile tile
white write wrote data date dates rate rates state states store stored score more sure user users used uses order older other under
over error errors hour four flour fail fails mail sale sales scale same some send sent sends tend end ends sync link line lines item
items time times team term them then than these those there their they when where with without within from into onto upon also only
once twice each every after before since until daily records record report reports export import insert update delete create read
reads load loads dump push pull fetch poll polls client clients service services server servers queue queues topic topics field
fields value values valid invalid amount total status region country product products invoice payment payments account accounts
contact contacts ticket tickets change changes event events message messages process rows row table tables batch batches folder
folders path paths share shared local remote cloud active archive attach catalog claims claim patient patients ledger logs log login
alert alerts notify page case cases base phase place plan plans sever sell tell well wall call calls hall feed feeds need needs seed
leads lead load read real deal team note notes node nodes code codes mode modes type types tape vote zone done gone none tone bone
cone hone lone home come some name names game came same tame dame fame lame frame trade trades grade grades made fade wade blade
week weeks seek peek seem seems deem then than thin this thus plus bus buses must just dust rust trust list lists lost cost costs post
transport transports delivery deliveries dispatch carrier carriers shipment shipments customer customers vendor vendors supplier
suppliers partner partners employee member members student students document documents request requests response responses
transfer transfers platform system systems source sources target targets format formats inform perform performs reform
'''.split())
COMMON |= set(VOCABULARY)


def _distance(a: str, b: str, limit: int) -> int:
    """Damerau-Levenshtein (optimal string alignment) distance with an early exit."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    previous2, previous = None, list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cost = ca != cb
            current[j] = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost)
            if previous2 is not None and i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                current[j] = min(current[j], previous2[j - 2] + 1)
        if min(current) > limit:
            return limit + 1
        previous2, previous = previous, current
    return previous[-1]


@lru_cache(maxsize=4096)
def correct_word(word: str) -> str:
    """Return the vocabulary word a misspelled token most likely means, or the token itself."""
    lower = word.lower()
    if lower in TYPOS:
        return TYPOS[lower]
    if len(lower) < 5 or lower in COMMON or not lower.isalpha():
        return lower
    # Inflected forms of known words are not typos ("encrypted", "uploads").
    for suffix in ('ing', 'ed', 'es', 's', 'd', 'er', 'ers', 'ly', 'ion', 'ions'):
        stem = lower[:-len(suffix)]
        if lower.endswith(suffix) and len(stem) >= 3 and (stem in COMMON or stem + 'e' in COMMON):
            return lower
    limit = 1 if len(lower) <= 7 else 2
    best, best_distance, tie = lower, limit + 1, False
    for candidate in VOCABULARY:
        if candidate[0] != lower[0] and len(lower) <= 7:
            continue
        if lower.startswith(candidate):
            # A longer word that extends a vocabulary word ("delivery", "deliveries") is a word of its own.
            continue
        distance = _distance(lower, candidate, limit)
        if distance < best_distance:
            best, best_distance, tie = candidate, distance, False
        elif distance == best_distance and candidate != best:
            tie = True
    if best_distance <= limit and not tie:
        return best
    return lower


_PROTECTED = re.compile(r'''https?://\S+|[\w.+-]+@[\w-]+\.[\w.-]+|"[^"\n]*"|'[^'\n]{1,60}'|`[^`\n]*`|(?<![\w])/[\w{}./-]+''')


def normalize(text: str) -> tuple[str, list[dict]]:
    """Lowercase, unify punctuation and correct misspelled domain words.

    Returns the normalized text and the list of corrections. URLs, e-mail
    addresses, quoted values and paths are kept as written.
    """
    text = (text.replace('\u2019', "'").replace('\u2018', "'").replace('\u201c', '"').replace('\u201d', '"')
            .replace('\u2192', '->').replace('=>', '->').replace('\u2013', '-').replace('\u2014', ' - '))
    corrections = []
    pieces, last = [], 0
    for match in _PROTECTED.finditer(text):
        pieces.append((text[last:match.start()], True))
        pieces.append((match[0], False))
        last = match.end()
    pieces.append((text[last:], True))
    out = []
    for piece, editable in pieces:
        if not editable:
            out.append(piece.lower() if piece.startswith(('http', '/')) or '@' in piece else piece)
            continue

        def fix(match):
            token = match[0]
            if re.search(r'[a-z][A-Z]|\d|_', token):  # identifiers keep their spelling
                return token.lower()
            source = match.string
            before, after = source[max(0, match.start() - 1):match.start()], source[match.end():match.end() + 2]
            if before in ('.', '-') or re.match(r'[.-]\w', after):  # part of a dotted name: queue DELIVERY.OUT
                return token.lower()
            if token.isupper() and len(token) > 1:
                # Upper-case words are names and codes (DELIVERY, CANCELLED); only known misspellings change.
                fixed = TYPOS.get(token.lower(), token.lower())
                if fixed != token.lower():
                    corrections.append({'from': token, 'to': fixed})
                return fixed
            fixed = correct_word(token)
            if fixed != token.lower():
                corrections.append({'from': token, 'to': fixed})
            return fixed
        out.append(re.sub(r"[A-Za-z][A-Za-z0-9_]*", fix, piece))
    normalized = ''.join(out)
    normalized = re.sub(r'\belastic\s+search\b', 'elasticsearch', normalized)
    normalized = re.sub(r'[ \t]+', ' ', normalized)
    return normalized, corrections


# ---------------------------------------------------------------------------
# Segmentation

@dataclass
class Span:
    start: int
    end: int


def sentences(text: str) -> list[Span]:
    spans, start = [], 0
    boundary = re.compile(r'\n|;|[.!?](?=\s|$)|\s\((?=\d\)|[a-z]\))|(?<=\s)(?=\d\)\s)|(?:^|(?<=\s))(?:first|second|third|then|also)\s*[,:]\s')
    for match in boundary.finditer(text):
        if match.start() > start:
            spans.append(Span(start, match.start()))
        start = match.end() if match[0].strip() in ('\n', ';', '.', '!', '?', '') or match[0].isspace() else match.start()
        if match[0].strip(' (') and match[0].strip() not in ('.', '!', '?', ';'):
            start = match.start()
    if start < len(text):
        spans.append(Span(start, len(text)))
    return [span for span in spans if text[span.start:span.end].strip()]


def _sentence_of(spans, position):
    for span in spans:
        if span.start <= position < span.end:
            return span
    return Span(0, 0)


# ---------------------------------------------------------------------------
# Mentions and role cues

@dataclass
class Mention:
    system: str
    start: int
    end: int
    text: str
    weak: bool = False
    role: str | None = None
    reason: str = ''
    inbound: bool = False
    detail: dict = field(default_factory=dict)


def _alias_patterns():
    rows = []
    for key, row in SYSTEMS.items():
        for alias in row['aliases']:
            rows.append((re.compile(rf'(?<![\w/@.-]){alias}(?![\w@-])'), key, False))
        for alias in row['weak_aliases']:
            rows.append((re.compile(rf'(?<![\w/@.-]){alias}(?![\w@-])'), key, True))
    return rows


ALIAS_PATTERNS = _alias_patterns()


def find_mentions(text: str) -> list[Mention]:
    found = []
    for pattern, key, weak in ALIAS_PATTERNS:
        for match in pattern.finditer(text):
            found.append(Mention(key, match.start(), match.end(), match[0], weak))
    # Longest match wins on overlap; strong beats weak at equal length.
    found.sort(key=lambda m: (m.start, -(m.end - m.start), m.weak))
    chosen: list[Mention] = []
    for mention in found:
        if any(not (mention.end <= other.start or mention.start >= other.end) for other in chosen):
            continue
        chosen.append(mention)
    chosen.sort(key=lambda m: m.start)
    # Generic words that are not systems in context.
    result = []
    for mention in chosen:
        before, after = text[max(0, mention.start - 30):mention.start], text[mention.end:mention.end + 30]
        if mention.system == 'jdbc' and mention.weak and re.match(r'\s*(?:of contents|format)', after):
            continue
        if mention.system == 'http' and (re.search(r'\b(?:status|response)\s*$', before) or re.match(r'\s*[1-5]\d\d\b', after)):
            continue
        if mention.system == 'http' and after.startswith('://') and any(
                other.start < mention.start and mention.start - other.end < 50 and not other.weak and
                not re.search(r'\b(?:to|into|from|and|then)\b|[,;.]', text[other.end:mention.start]) for other in chosen):
            continue  # the URL belongs to the system named just before it
        if mention.system == 'http' and re.match(r'web\s*hooks?', mention.text) and any(
                not other.weak and other.end <= mention.start and re.fullmatch(
                    r'\s*(?:sends?|emits?|fires?|triggers?|posts?|calls?|pushes)\s+(?:an?\s+|the\s+|its\s+)?(?:[\w-]+\s+){0,2}',
                    text[other.end:mention.start]) for other in chosen):
            continue  # "ServiceNow sends an incident webhook" is ServiceNow's webhook
        if mention.system == 'email' and '@' not in mention.text and (
                re.match(r'\s*(?:address|field|column|->|=|:)', after) or
                re.search(r'\b(?:lower\s*-?case|upper\s*-?case|trim|map|mask|hash|format|default|validate|the\s+customer\'?s?|their|'
                          r'with\s+(?:the|an?)|missing\s+(?:an?|the))\s+(?:the\s+)?$', before) or
                re.search(r'\b(?:map|rename)\s+(?:the\s+)?[\w.@-]+\s+(?:to|as|into)\s+(?:the\s+)?$|->\s*$', before)):
            continue
        if mention.system == 'jdbc' and mention.weak and mention.text.startswith('table') and \
                re.search(r'\b(?:sap|rfc|bapi|idoc|s/4|ecc)\b', text[max(0, mention.start - 120):mention.end + 60]):
            continue
        if mention.system == 'sap' and mention.text.startswith('idoc') and re.search(r'\bsap\b', text[max(0, mention.start - 60):mention.end + 60]):
            mention.weak = True
        if mention.system == 'amqp' and mention.text == 'rabbit' and re.match(r'\s*(?:hole)', after):
            continue
        if mention.system == 'elasticsearch' and mention.text == 'elastic' and re.match(r'\s+(?:ip|beanstalk)', after):
            continue
        if mention.system == 'jdbc' and mention.text in ('table', 'tables') and re.search(r'\b(?:lookup|reference|mapping|routing)\s*$', before):
            continue
        result.append(mention)
    return result


CUE_PATTERNS = [
    # (type, regex). Types: SRC, DST, PAIR, CALL, ENR, ARR, PASSIVE, NEUTRAL, DECL_SRC, DECL_DST, PREP_*
    ('NEUTRAL', r'\b(?:connect(?:s|ed|ing)?\s+(?:to|with)|integrat\w*(?:\s+with)?|log\s+in\s+to|between)\b'),
    ('DECL_SRC', r'\b(?:source|from|origin|input|inbound)\s*(?:system|protocol|transport)?\s*(?::|=|\bis\b)'),
    ('DECL_DST', r'\b(?:target|destination|to|output|outbound|sink)\s*(?:system|protocol|transport)?\s*(?::|=|\bis\b)'),
    ('SRC', r'\b(?:consum\w*|subscrib\w*(?:\s+to)?|listen\w*(?:\s+(?:on|to|for|at))?|poll\w*|read(?:s|ing)?|receiv\w*|pull\w*|'
            r'fetch\w*|extract\w*|quer(?:y|ies|ied|ying)|gets?|grab\w*|takes?|taking|collect\w*|captur\w*|ingest\w*|pick(?:s|ed)?\s+up|'
            r'picked\s+up|watch\w*|monitor\w*|download\w*|scan\w*|retriev\w*|accept\w*|hosts?|expos\w*)\b'),
    ('SRC', r'\b(?:list(?:s|ed|ing)?|enumerat\w*)\b(?=\s+(?:(?:all|every|the|new|any|of)\s+)*(?:[\w-]+\s+)?'
            r'(?:objects?|files?|keys?|blobs?|contents?|entries|items?)\b)'),
    ('PAIR', r'\b(?:sync\w*|cop(?:y|ies|ied)|mov(?:e|es|ed|ing)|replicat\w*|migrat\w*|transfer\w*|stream\w*|mirror\w*|export\w*|'
             r'bring\w*|feed|ship(?:s|ped)?)\b'),
    ('ARR', r'\b(?:arriv\w*|land(?:s|ed|ing)?|appear\w*|emit\w*|hits?|(?:is|are|gets?|get|being)\s+(?:dropped|uploaded|placed|put|created|'
            r'added|received|generated|produced)|(?<=s\s)(?:dropped|uploaded|placed|deposited|received|created|added|generated))\b'),
    # A third party delivering into our system: "the partner uploads files to our FTP server".
    ('ARR', r'\b(?:uploads|drops|puts|places|sends|pushes|delivers|deposits|posts|writes)\b(?=[^,;.]*\b(?:to|into|on|in)\s+our\s+(?:[\w-]+\s+){0,2}(?:s?ftp|server|folder|directory|bucket|share|mailbox|inbox|'
            r'endpoint|api|webhook|as2|container)\b)'),
    ('PASSIVE', r'\b(?:is|are|gets?|get|being)\s+(?:published|posted|sent|pushed|written|delivered)\b'),
    ('ENR', r'\b(?:look(?:s|ed|ing)?\s+(?:\w+\s+){0,3}?up|lookups?|enrich(?!ed\b)\w*|enriched(?=\s+(?:with|by|using))|augment\w*|decorat\w*|add(?:s|ing)?\s+(?:the\s+)?[\w\' ]{0,30}?'
            r'(?:info|information|details|data|metadata)\s+from)\b'),
    ('CALL', r'\b(?:call(?:s|ed|ing)?|invok\w*|hit)\b'),
    ('DST', r'\b(?:push\w*|post(?:s|ed|ing)?|publish\w*|send\w*|sent|insert\w*|upsert\w*|writ\w*|wrote|load\w*|stor\w*|sav\w*|'
            r'drop\w*|dump\w*|deliver\w*|forward\w*|upload\w*|updat\w*|index\w*|creat\w*|put(?:s|ting)?|place[sd]?|persist\w*|'
            r'archiv\w*|land\s+(?:it|them)|shove\w*|emails?|e-mail|sftp\s+(?:it|them)|notify\w*|go(?:es|ing)?\s+to|route\w*|'
            r'needs?\s+(?:it|them))\b'),
    ('PREP_SRC', r'\b(?:from|out\s+of|off(?:\s+of)?)\b'),
    ('PREP_DST', r'(?:\b(?:to|into|onto|towards)\b|->)'),
    ('PREP_IN', r'\b(?:in|on|at|within|inside)\b'),
    ('PREP_VIA', r'\b(?:via|over|through|using|by|with)\b'),
]
CUE_REGEX = [(kind, re.compile(pattern)) for kind, pattern in CUE_PATTERNS]
VERB_KINDS = {'SRC', 'PAIR', 'ARR', 'PASSIVE', 'ENR', 'CALL', 'DST', 'NEUTRAL', 'DECL_SRC', 'DECL_DST'}
NEGATION = re.compile(r"\b(?:do\s+not|does\s+not|don'?t|dont|never|no\s+longer|instead\s+of|rather\s+than|not\s+(?:to|into|send|use|publish|"
                      r"push|write|load|anymore)|without\s+using|stop\s+(?:sending|using|publishing)|anymore|no\s+more)\b")
HEDGE = re.compile(r'\b(?:maybe|perhaps|possibly|not\s+sure|hmm+|either|might\s+be|or\s+maybe|tbd|to\s+be\s+decided)\b')


def _cues(text: str):
    cues = []
    for kind, regex in CUE_REGEX:
        for match in regex.finditer(text):
            cues.append((match.start(), match.end(), kind, match[0]))
    cues.sort(key=lambda c: (c[0], -(c[1] - c[0])))
    chosen = []
    for cue in cues:
        if chosen and cue[0] < chosen[-1][1]:
            continue
        chosen.append(cue)
    return chosen


FAILURE = re.compile(r"\b(?:fail\w*|errors?|breaks?|broken|invalid|dead[- ]?letter\w*|dlq|exceptions?|faults?|incase\s+of\s+failure|"
                     r"rejected\s+(?:messages?|records?|documents?|rows?|files?)\s+(?:go|are)|cannot\s+be\s+(?:delivered|processed))\b")


def error_spans(text: str, spans: list[Span]) -> list[Span]:
    result = []
    for sentence in spans:
        chunk = text[sentence.start:sentence.end]
        match = FAILURE.search(chunk)
        if not match:
            continue
        if re.search(r'\berror\s+handling\s*:?', chunk) and not re.search(r'\b(?:send|go|alert|email|log|park|page)\b', chunk):
            continue
        head = chunk[:match.start()]
        boundaries = [m.end() for m in re.finditer(r'[,:;]', head)]
        # "publish each record to X and move failures to Y": the main delivery clause is not failure handling.
        for joint in re.finditer(r'\s(?:and|then)\s', head):
            before = head[boundaries[-1] if boundaries and boundaries[-1] < joint.start() else 0:joint.start()]
            if re.search(r'\b(?:publish\w*|send\w*|writ\w*|load\w*|insert\w*|post\w*|push\w*|deliver\w*|upsert\w*|stor\w*|put)\b', before) \
                    and len(before.split()) >= 3:
                boundaries.append(joint.end())
        boundaries.sort()
        start = sentence.start + (boundaries[-1] if boundaries else 0)
        result.append(Span(start, sentence.end))
    return result


def _inside(spans, position):
    return any(span.start <= position < span.end for span in spans)


WHEN = re.compile(r'(?:^|[,(])\s*(?:and\s+)?(?:when(?:ever)?|once|as\s+soon\s+as|each\s+time|every\s+time|given|for\s+(?:each|every))\b')


def _clause_start(text, sentence, position):
    head = text[sentence.start:position]
    marks = [m.end() for m in re.finditer(r',', head)]
    return sentence.start + (marks[-1] if marks else 0)


ENRICH_PURPOSE = re.compile(r'\s*(?:[\w./:{}?=&%-]+\s+){0,4}?(?:in\s+order\s+)?to\s+(?:get|fetch|retrieve|look\s+up|lookup|enrich|add|obtain|'
                            r'resolve|attach|append|determine|calculate|compute)\b')


def _enrichment_call(text, verbs, verb, right, has_source):
    """True when a call is made to enrich the message rather than to start or deliver the flow."""
    if len(verbs) >= 2 and verbs[-2][2] == 'ENR' and re.fullmatch(
            r'\s*(?:(?:them|it|each\s+\w+|the\s+\w+|every\s+\w+)\s+)?(?:by|via|using|through|with|and|,)?\s*', text[verbs[-2][1]:verb[0]]):
        return True
    # "call the pricing API to get the price" enriches only once a source has been named.
    return has_source and bool(ENRICH_PURPOSE.match(right[:120]))


def assign_roles(text: str, mentions: list[Mention], spans: list[Span], errors: list[Span]) -> None:
    cues = _cues(text)
    for index, mention in enumerate(mentions):
        sentence = _sentence_of(spans, mention.start)
        previous_end = max([m.end for m in mentions[:index] if m.start >= sentence.start] or [sentence.start])
        window = [c for c in cues if previous_end <= c[0] and c[1] <= mention.start]
        left = text[previous_end:mention.start]
        sentence_left = text[sentence.start:mention.start]
        next_start = next((m.start for m in mentions[index + 1:] if m.start < sentence.end), sentence.end)
        right = text[mention.end:next_start]
        if _inside(errors, mention.start):
            mention.role, mention.reason = 'error', 'failure handling'
            continue
        if NEGATION.search(left) or re.search(r"\b(?:don'?t|do\s+not|never)\s+(?:use|send\s+(?:it|them)?\s*to|publish\s+to)\s+(?:the\s+)?$", sentence_left):
            mention.role, mention.reason = 'negated', 'negated'
            continue
        if HEDGE.search(left) or (index and mentions[index - 1].role == 'hedged' and re.fullmatch(r'\s*(?:or|and|/|,)\s*(?:the\s+)?', left)):
            mention.role, mention.reason = 'hedged', 'uncertain'
            continue
        if re.search(r'\b(?:return\w*|repl(?:y|ies|ied)|respond\w*|acknowledg\w*|ack)\b[^,;]*?\bto\s+(?:the\s+)?$', left):
            mention.role, mention.reason = 'reply', 'acknowledgement'
            continue
        # A subordinate "when/whenever ..." clause names where events originate.
        when_words = [m for m in re.finditer(r'\b(?:when(?:ever)?|as\s+soon\s+as|each\s+time|every\s+time|given)\b',
                                             text[sentence.start:mention.start])]
        when_at = sentence.start + when_words[-1].end() if when_words else -1
        verbs = [c for c in window if c[2] in VERB_KINDS]
        verb = verbs[-1] if verbs else None
        in_when = when_at >= 0 and (verb is None or verb[0] < when_at)
        if in_when:
            verb = None
        preps = [c for c in window if c[2].startswith('PREP') and (not verb or c[0] >= verb[1]) and (not in_when or c[0] >= when_at)]
        prep = preps[-1] if preps else None
        if prep and prep[2] == 'PREP_VIA':
            earlier = [c for c in preps[:-1] if c[2] != 'PREP_VIA']
            prep = earlier[-1] if earlier else None
            if prep is None and not verb:
                # "via X" inherits the role of the previous mention in the clause.
                prior = next((m for m in reversed(mentions[:index]) if m.start >= sentence.start and m.role in ('source', 'target')), None)
                if prior:
                    mention.role, mention.reason = prior.role, 'via'
                    continue
        direct = verb is not None and prep is None and not re.search(r'\b(?:and|then|but)\b', text[verb[1]:mention.start])
        role = None
        if verb and verb[2] == 'NEUTRAL' and not prep:
            role = None
        elif verb and verb[2] == 'DECL_SRC' and (not prep or prep[2] != 'PREP_DST'):
            role = 'source'
        elif verb and verb[2] == 'DECL_DST' and (not prep or prep[2] != 'PREP_SRC'):
            role = 'target'
        elif verb and verb[2] == 'CALL' and _enrichment_call(text, verbs, verb, right,
                                                             any(m.role == 'source' for m in mentions[:index])):
            # "enrich them by calling https://…", "call the pricing API to get the price": a lookup, not the source.
            role = 'enrichment'
        elif verb and verb[2] == 'ENR':
            # "enrich telemetry from Kinesis with ..." names the source; "enrich it with details from X" the lookup.
            between = text[verb[1]:mention.start]
            role = 'source' if prep and prep[2] == 'PREP_SRC' and not re.search(r'\bwith\b', between) and \
                not re.match(r'look', verb[3]) else 'enrichment'
        elif prep and prep[2] == 'PREP_SRC':
            role = 'source'
        elif prep and prep[2] == 'PREP_DST':
            role = 'target' if not (verb and verb[2] in ('ARR',)) else 'source'
            if verb and verb[2] == 'PASSIVE' and (re.search(r'\bour\s+(?:[\w/.-]+\s+){0,2}$', left) or re.search(r'\bby\s+(?!email|mail|sftp)', right[:60] + text[next_start:sentence.end])):
                role = 'source'
            if verb and verb[2] == 'SRC' and re.match(r'(?:subscrib|listen)', verb[3]):
                role = 'source'
        elif verb and verb[2] in ('SRC', 'ARR'):
            role = 'source'
        elif verb and verb[2] == 'PASSIVE':
            role = 'source' if re.search(r'\bby\b', right) else 'target'
        elif verb and verb[2] in ('DST', 'PAIR', 'CALL'):
            later_target = re.search(r'(?:\b(?:to|into|onto)\b|->)', right) and next_start < sentence.end
            if verb[2] == 'PAIR' and direct:
                role = 'source'
            elif verb[2] == 'CALL':
                downstream = any(c[2] in ('DST', 'PREP_DST') and c[0] >= mention.end for c in cues if c[1] <= sentence.end) and any(
                    m.start > mention.end and m.start < sentence.end for m in mentions)
                role = 'source' if downstream and not re.search(r'\bwith\s+(?:the\s+)?(?:token|each|it|them)\b', right) else 'target'
            elif direct and later_target and verb[2] == 'DST' and not re.match(r'(?:emails?|e-mail|sftp)', verb[3]):
                role = 'source'
            else:
                role = 'target'
        elif prep and prep[2] == 'PREP_IN':
            role = None
        # Phrase-level rules.
        if mention.system in ('jdbc', 'snowflake') and any(m.role == 'source' for m in mentions[:index]) and re.search(
                r'\b(?:delete|remove|purge)s?\s+(?!duplicat)[^,;]*\bfrom\s+(?:the\s+)?(?:\w+\s+)?$', left):
            role = 'target'
        if re.search(r'\bby\s+(?:the\s+|our\s+)?$', left) and re.search(r'\b\w+ed\b', left):
            role = 'source'  # passive agent: "pushed to us by Zendesk"
        if role is None and in_when:
            role = 'source'
        if role is None and re.match(r'\s*(?:[\w./-]+\s+){0,4}?(?:->|\bto\b|\binto\b|going\s+to|goes\s+to)', right) and next_start < sentence.end \
                and mentions[index + 1].system != mention.system:
            role = 'source'
        if role is None and not verb and re.search(r'\band\b|,', left):
            prior = next((m for m in reversed(mentions[:index]) if m.start >= sentence.start), None)
            if prior is not None and prior.role in ('source', 'target', 'enrichment') and not re.search(r'\bor\b', left):
                role = prior.role
        if role is None and re.match(r'\s*(?:system\s+|instance\s+|server\s+)?(?:emits?|sends?|produces?|publishes|generates?|pushes|calls?|'
                                     r'(?:[\w-]+\s+){0,2}(?:events?|webhooks?|notifications?)\b)', right):
            role = 'source'
        if mention.system == 'email' and re.match(r'\s+(?:it|them|this|the\s+[\w -]{1,30}?|a\s+[\w -]{1,30}?)\s+to\b', right):
            role = 'target'
        if mention.system == 'sftp' and re.match(r'\s+(?:it|them)\s+to\b', right):
            role = 'target'
        clause_start = _clause_start(text, sentence, mention.start)
        if role is None and WHEN.search(text[clause_start - 1 if clause_start else 0:mention.start] if clause_start else text[sentence.start:mention.start]):
            role = 'source'
        if role is None and re.match(r'\s*->', right):
            role = 'source'
        # Hosted endpoints receive data: "calls our SOAP service", "posted to our /admissions webhook".
        if mention.system in ('http', 'soap') and re.search(
                r'\b(?:calls?|call(?:ing|ed)|hits?|invokes?|(?:is|are)\s+(?:posted|sent|pushed|delivered))\b[^,;]*\bour\s+(?:[\w/.-]+\s+){0,2}$',
                sentence_left):
            role, mention.inbound = 'source', True
        if mention.system == 'http':
            # Hosting cues count only in this clause: "from our partner, ..., post to the ERP API" calls out.
            clause_left = text[max(previous_end, clause_start):mention.start]
            left = clause_left
            hosted = re.search(r'\b(?:expos\w*|hosts?|hosting|incoming|inbound|our|listen\w*|receiv\w*\s+(?:on|at)|accepts?)\b', clause_left) or \
                (re.match(r'web\s*hooks?', mention.text) and not (verb and verb[2] == 'DST' and not re.search(r'\b(?:is|are)\s+\w+\s*$', text[verb[0]-8:verb[0]]) and re.match(r'post|send|push', verb[3])))
            if hosted and role in (None, 'target', 'source'):
                if role != 'target' or re.search(r'\bour\b', left) or re.match(r'web\s*hooks?', mention.text):
                    role, mention.inbound = 'source', True
            if role == 'source' and re.search(r'\b(?:expos\w*|hosts?|receiv\w*|listen\w*|webhooks?|incoming|our|accept\w*)\b', sentence_left + mention.text):
                mention.inbound = True
        mention.role = role
        mention.reason = verb[3] if verb else (prep[3] if prep else '')
    # Coreference: "pull accounts from it" refers to the last named system.
    for match in re.finditer(r'\b(from|in|into|to|out\s+of)\s+(it|them|there|that\s+system)\b', text):
        prior = [m for m in mentions if m.end <= match.start() and m.role in (None,)]
        if prior and match.start() - prior[-1].end < 120:
            prior[-1].role = 'source' if match[1] in ('from', 'out of') else ('target' if match[1] in ('to', 'into') else None)
            prior[-1].reason = 'coreference'


# ---------------------------------------------------------------------------
# Conditions

QUOTED = r'''"([^"\n]*)"|'([^'\n]*)\''''
OPS = [
    (r'is\s+greater\s+than\s+or\s+equal\s+to|greater\s+than\s+or\s+equal\s+to|>=|is\s+at\s+least|at\s+least|is\s+no\s+less\s+than', '>='),
    (r'is\s+less\s+than\s+or\s+equal\s+to|less\s+than\s+or\s+equal\s+to|<=|is\s+at\s+most|at\s+most|is\s+no\s+more\s+than|no\s+more\s+than', '<='),
    (r'is\s+(?:missing|empty|null|blank|not\s+set|not\s+provided|absent)', 'not exists'),
    (r'is\s+(?:present|not\s+empty|not\s+null|set|provided|populated)|exists', 'exists'),
    (r'is\s+greater\s+than|greater\s+than|is\s+more\s+than|more\s+than|exceeds?|is\s+above|above|is\s+over|over|>', '>'),
    (r'is\s+less\s+than|less\s+than|is\s+below|below|is\s+under|under|<', '<'),
    (r'is\s+not\s+in|not\s+in|is\s+none\s+of', 'not in'),
    (r"is\s+not\s+equal\s+to|not\s+equal\s+to|does\s+not\s+equal|doesn'?t\s+equal|!=|<>|is\s+not|isn'?t|is\s+no\s+longer", '!='),
    (r'is\s+one\s+of|is\s+in|in', 'in'),
    (r"does\s+not\s+contain|doesn'?t\s+contain", 'not contains'),
    (r'contains|includes', 'contains'),
    (r'is\s+equal\s+to|equal\s+to|equals|==|=|is', '='),
]
OP_REGEX = '|'.join(f'(?:{pattern})' for pattern, _ in OPS)
NEGATE = {'=': '!=', '!=': '=', '>': '<=', '<': '>=', '>=': '<', '<=': '>', 'in': 'not in', 'not in': 'in',
          'exists': 'not exists', 'not exists': 'exists', 'contains': 'not contains', 'not contains': 'contains'}
BAD_FIELDS = {'it', 'this', 'that', 'there', 'which', 'what', 'who', 'data', 'message', 'everything', 'anything', 'all', 'each', 'one',
              'job', 'flow', 'process', 'connection', 'api', 'file', 'they', 'them', 'he', 'she', 'we', 'you', 'payload', 'request',
              'response', 'insert', 'call', 'delivery', 'record', 'records', 'order', 'orders', 'time', 'schedule', 'result'}
FIELD_STOP = {'the', 'a', 'an', 'its', 'their', 'his', 'her', 'each', 'every', 'any', 'whose', 'where', 'if', 'when', 'and', 'or',
              'only', 'with', 'which', 'that', 'than'}
VALUE_STOP = {'to', 'and', 'then', 'send', 'go', 'goes', 'the', 'a', 'an', 'it', 'them', 'otherwise', 'else', 'into', 'for', 'is', 'are',
              'be', 'must', 'should', 'will', 'from', 'of', 'on', 'in', 'at', 'by', 'with', 'route', 'forward', 'post', 'push'}
NUMBER_WORDS = {'zero': 0, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10,
                'eleven': 11, 'twelve': 12, 'fifteen': 15, 'twenty': 20, 'thirty': 30, 'forty': 40, 'fifty': 50, 'sixty': 60,
                'hundred': 100, 'once': 1, 'twice': 2, 'thrice': 3, 'a': 1, 'an': 1}


def camel(words: str) -> str:
    parts = [part for part in re.split(r'\s+', words.strip()) if part]
    if len(parts) == 1:
        return parts[0]
    return parts[0].lower() + ''.join(part[:1].upper() + part[1:] for part in parts[1:])


def _field_name(raw: str) -> str | None:
    words = [w for w in re.split(r'\s+', raw.strip(" ,'\"`")) if w]
    while words and words[0].lower() in FIELD_STOP:
        words.pop(0)
    while words and words[-1].lower() in {'claim', 'field', 'value', 'attribute', 'property', 'column', 'element', 'flag'}:
        if len(words) == 1:
            break
        words.pop()
    words = [re.sub(r"'s$", '', w) for w in words]
    if not words or len(words) > 3 or any(w.lower() in FIELD_STOP for w in words):
        return None
    name = camel(' '.join(words))
    if name.lower() in BAD_FIELDS or not re.fullmatch(r'[A-Za-z_@][\w.@-]*', name):
        return None
    return name


def parse_number(raw: str):
    text = raw.strip().lower().replace(',', '').lstrip('$€£').rstrip('.')
    multiplier = 1
    if text.endswith('k') and re.fullmatch(r'-?\d+(?:\.\d+)?k', text):
        text, multiplier = text[:-1], 1000
    if re.fullmatch(r'-?\d+', text):
        return int(text) * multiplier
    if re.fullmatch(r'-?\d+\.\d+', text):
        value = float(text) * multiplier
        return int(value) if value.is_integer() and multiplier > 1 else value
    if text in NUMBER_WORDS and text not in ('a', 'an', 'once', 'twice', 'thrice'):
        return NUMBER_WORDS[text]
    return None


_VALUE = rf'''(?:{QUOTED}|[$€£]?-?\d[\d,]*(?:\.\d+)?k?\b|[A-Za-z_][\w/-]*(?:\.[\w/-]+)*)'''


def _value(token: str, original: str):
    quoted = re.fullmatch(QUOTED, token)
    if quoted:
        return quoted[1] if quoted[1] is not None else quoted[2]
    number = parse_number(token)
    if number is not None and re.match(r'[$€£\d-]', token):
        return number
    if token.lower() in ('true', 'false'):
        return token.lower() == 'true'
    # Restore the original casing of a bare word (normalized text is lowercase).
    found = re.search(rf'(?<![\w]){re.escape(token)}(?![\w])', original, re.I)
    return found[0] if found else token


def _style(value):
    """Coarse token shape used to decide whether "A or B" continues a value list."""
    if isinstance(value, (int, float)):
        return 'number'
    text = str(value)
    if text.isupper():
        return 'upper'
    if text[:1].isupper():
        return 'title'
    return 'lower'


def _literal(token: str, original: str):
    """Return a value for an implicit comparison ("with status TEST") or None for ordinary words."""
    value = _value(token, original)
    if isinstance(value, (int, float)) or re.fullmatch(QUOTED, token):
        return value
    if isinstance(value, str) and len(value) > 1 and value.isupper() and value.lower() not in VALUE_STOP:
        return value
    return None


def parse_condition(text: str, original: str):
    """Parse "field op value [and field op value]" from the start of text."""
    results, rest = [], text
    for _ in range(4):
        match = re.match(rf'\s*(?P<field>[A-Za-z_@][\w.@\'-]*(?:\s+[A-Za-z_][\w\'-]*){{0,3}}?)\s+(?P<op>{OP_REGEX})(?=\s|$|[\'"\d$])\s*',
                         rest)
        if not match:
            # Implicit equality: "with status TEST", "for country 'US'", "plant 9999".
            implicit = re.match(rf'\s*(?P<field>[A-Za-z_][\w.-]*)\s+(?P<v>{_VALUE})(?=\s|$|[,.;)])', rest)
            literal = _literal(implicit['v'], original) if implicit else None
            name = _field_name(implicit['field']) if implicit else None
            if literal is None or not name:
                break
            results.append({'field': name, 'op': '=', 'value': literal})
            rest = rest[implicit.end():]
            joined = re.match(r'\s*(?:,\s*)?(?:and|&&)\s+(?:the\s+|its\s+|their\s+)?(?=[A-Za-z_])', rest)
            if not joined:
                break
            rest = rest[joined.end():]
            continue
        name = _field_name(match['field'])
        op = next(symbol for pattern, symbol in OPS if re.fullmatch(pattern, match['op']))
        remainder = rest[match.end():]
        if name is None:
            break
        if op in ('exists', 'not exists'):
            results.append({'field': name, 'op': op, 'value': None})
            rest = remainder
        else:
            values, cursor = [], remainder
            while True:
                item = re.match(rf'\s*\(?\s*(?P<v>{_VALUE})\)?', cursor)
                if not item or item['v'].lower() in VALUE_STOP:
                    break
                values.append(item['v'])
                cursor = cursor[item.end():]
                separator = re.match(r'\s*(?:,\s*(?:or\s+|and\s+)?|\s+or\s+|/\s*)(?=[\'"\w$])', cursor)
                if not separator or op not in ('=', 'in', '!=', 'not in'):
                    break
                peek = re.match(rf'\s*(?P<v>{_VALUE})', cursor[separator.end():])
                if not peek or peek['v'].lower() in VALUE_STOP or _style(_value(peek['v'], original)) != _style(_value(values[0], original)):
                    break
                cursor = cursor[separator.end():]
            if not values:
                break
            token_ok = all(re.match(r'[\'"$\d-]', v) or not v.islower() or op not in ('=',) or match['op'].strip() in ('=', '==', 'equals')
                           or len(v) <= 12 for v in values)
            if not token_ok:
                break
            parsed = [_value(v, original) for v in values]
            if len(parsed) > 1:
                op = {'=': 'in', '!=': 'not in'}.get(op, op)
            value = parsed if op in ('in', 'not in') else parsed[0]
            if op in ('in', 'not in') and not isinstance(value, list):
                value = [value]
            results.append({'field': name, 'op': op, 'value': value})
            rest = cursor
        joined = re.match(r'\s*(?:,\s*)?(?:and|&&)\s+(?:the\s+|its\s+|their\s+)?(?=[A-Za-z_])', rest)
        if not joined:
            break
        rest = rest[joined.end():]
    return results


_ITEM = r'(?:(?:all|any|the|those|these|each|every)\s+)?(?:[\w-]+\s+){0,2}?(?:orders?|records?|messages?|events?|rows?|requests?|items?|' \
        r'entries|documents?|files?|transactions?|invoices?|claims?|tickets?|payments?|ones?|those|deliveries|shipments?|trades?|leads?|' \
        r'anything|everything|something)'
SHORTHAND = {'cancelled': 'CANCELLED', 'canceled': 'CANCELLED', 'test': 'TEST', 'draft': 'DRAFT', 'void': 'VOID', 'inactive': 'INACTIVE',
             'deleted': 'DELETED', 'closed': 'CLOSED', 'rejected': 'REJECTED', 'expired': 'EXPIRED', 'archived': 'ARCHIVED'}
ROUTE_MARK = re.compile(r'\b(?:otherwise|else|everything\s+else|all\s+others?|all\s+other\s+\w+|the\s+rest(?!\s*(?:ful|api|apis|endpoint|service|call|interface|server|of\s+the\s+(?:fields|flow|data)))|anything\s+else|remaining\s+\w+)\b')


def _rule(kind, cond, negate=False):
    op = NEGATE.get(cond['op'], cond['op']) if negate else cond['op']
    return {'kind': kind, 'field': cond['field'], 'op': op, 'value': cond['value']}


def extract_rules(text, original, spans, errors, mentions):
    rules, routes = [], []
    for sentence in spans:
        chunk = text[sentence.start:sentence.end]
        if _inside(errors, sentence.start) and re.match(r'\s*(?:if|when|on)\b', chunk):
            continue
        if re.search(r'\bretr(?:y|ies)\b', chunk) and not re.search(r'\b(?:where|whose|only|unless|skip|reject)\b', chunk):
            continue
        # "Validate that orderId and amount are present", "check orderId is not empty".
        for match in re.finditer(r'\b(?:validat\w*|check\w*|ensure\w*|verif\w*|make\s+sure)\s+(?:that\s+)?(?:the\s+|both\s+)?((?:[A-Za-z_][\w.]*(?:\s*,\s*(?:and\s+)?|\s+and\s+)(?:the\s+)?)*'
                                 r'[A-Za-z_][\w.]*)\s+(?:is|are)\s+(?:all\s+|both\s+)?(?:present|provided|populated|supplied|filled(?:\s+in)?|non-?empty|not\s+(?:empty|blank|null|missing))\b', chunk):
            for part in re.split(r'\s*,\s*(?:and\s+)?|\s+and\s+', match[1]):
                name = _field_name(re.sub(r'^the\s+', '', part))
                if name:
                    rules.append({'kind': 'validate', 'field': name, 'op': 'exists', 'value': None})
        if ROUTE_MARK.search(chunk) and re.search(r'\b(?:if|when|where|whose|with)\b', chunk):
            segments = []
            cursor = 0
            for part in re.split(r'(?:,|;)\s*(?:and\s+)?|\s+and\s+(?=(?:everything|all\s+other|the\s+rest|anything))', chunk):
                segments.append((cursor, part))
                cursor += len(part)
            offset = 0
            for part in re.split(r'(,|;|\s+and\s+(?=(?:everything|all\s+other|the\s+rest|anything)))', chunk):
                start = sentence.start + offset
                offset += len(part)
                if ROUTE_MARK.search(part) or not part.strip(',; '):
                    continue
                found = re.search(r'\b(?:if|when|where|whose|with)\s+', part)
                if not found:
                    continue
                conditions = parse_condition(part[found.end():], original)
                if not conditions:
                    continue
                target = next((m for m in mentions if start + found.end() <= m.start < start + len(part)
                               and m.role in ('target', None, 'source')), None)
                if target is None:
                    continue
                for cond in conditions:
                    routes.append({'field': cond['field'], 'op': cond['op'], 'value': cond['value'], 'destination': target.system})
                target.role = 'target'
            continue
        # Validation sentences.
        rejecting = re.search(r'\b(?:reject\w*|invalid|must\s+(?:be|have|contain|carry)|required|mandatory|validat\w*)\b', chunk)
        for match in re.finditer(r'\b(?:without|missing|with\s+no|lacking|that\s+lacks?|no)\s+(?:an?\s+|the\s+|any\s+)?([A-Za-z_][\w.-]*(?:\s+[A-Za-z_][\w-]*)?)', chunk):
            if not re.search(r'\breject\w*\b', chunk):
                continue
            words = match[1].split()
            name = _field_name(words[0] if len(words) > 1 and words[1] in ('and', 'or', 'must', 'are', 'is', 'will', 'should') else match[1])
            if name and name.lower() not in ('retry', 'retries', 'delay', 'error', 'errors', 'changes'):
                rules.append({'kind': 'validate', 'field': name, 'op': 'exists', 'value': None})
        for match in re.finditer(r'\b(?:reject\w*|invalid\s+if)\s+(?:' + _ITEM + r'\s+)?(?:where|when|if|whose|with)\s+', chunk):
            for cond in parse_condition(chunk[match.end():], original):
                rules.append(_rule('validate', cond, negate=True))
        for match in re.finditer(r'\band\s+' + _ITEM + r'\s+(?:where|whose)\s+', chunk):
            if rejecting and re.search(r'\breject', chunk[:match.start()]):
                for cond in parse_condition(chunk[match.end():], original):
                    rules.append(_rule('validate', cond, negate=True))
        for match in re.finditer(r'(?:^|[:,]\s*|\b(?:validate\s+(?:that\s+)?(?:each\s+\w+\s*:?\s*)?))([A-Za-z_][\w.-]*(?:\s+[A-Za-z_][\w-]*){0,2}?)\s+(?:must|should)\s+(?:be\s+|have\s+)?(?P<rest>.+)$', chunk):
            name = _field_name(match[1])
            rest = match['rest']
            if not name:
                continue
            qualifier = re.match(r'(positive|non-?negative|negative|present|provided|populated|non-?empty|not\s+empty|set)\b', rest)
            if qualifier:
                word = qualifier[1].replace('-', '').replace(' ', '')
                rule = {'positive': ('>', 0), 'nonnegative': ('>=', 0), 'negative': ('<', 0)}.get(word)
                rules.append({'kind': 'validate', 'field': name, 'op': rule[0], 'value': rule[1]} if rule else
                             {'kind': 'validate', 'field': name, 'op': 'exists', 'value': None})
                continue
            if not re.match(rf'(?:{OP_REGEX})\s', rest):
                first = re.match(rf'(?:one\s+of\s+)?(?P<v>{_VALUE})', rest)
                # "must be converted to JSON" is an instruction, not a rule: require a literal value.
                if not first or _literal(first['v'], original) is None:
                    continue
                if rest.startswith('one of'):
                    rest = 'in ' + rest[len('one of'):]
            conds = parse_condition(f'{name} is {rest}' if not re.match(OP_REGEX, rest) else f'{name} {rest}', original)
            for cond in conds[:1]:
                rules.append(_rule('validate', cond))
        for match in re.finditer(r'\b([A-Za-z_][\w.-]*(?:\s+[A-Za-z_][\w-]*)?)\s+(?:is|are)\s+(?:required|mandatory)\b', chunk):
            name = _field_name(match[1])
            if name:
                rules.append({'kind': 'validate', 'field': name, 'op': 'exists', 'value': None})
        for match in re.finditer(r'\b(?:missing|without)\s+(?:an?\s+|the\s+)?([A-Za-z_][\w.-]*)\s+(?:must|should|will|are|is)\s+(?:be\s+)?reject', chunk):
            name = _field_name(match[1])
            if name and not any(r['field'] == name and r['op'] == 'exists' for r in rules):
                rules.append({'kind': 'validate', 'field': name, 'op': 'exists', 'value': None})
        if rejecting and re.search(r'\breject', chunk):
            # Keep the other clauses ("only process orders where amount > 1000 and reject ...") for filters.
            clauses = re.split(r'\s*[,;]\s*(?:and\s+|then\s+)?|\s+(?:and|then|but)\s+(?=(?:also\s+)?(?:reject|validate|send|publish|load|'
                               r'insert|write|post|push|store|deliver|route|forward|map|convert|transform|archive|move|email|'
                               r'alert|log|discard|ignore|skip|drop|enrich|upsert|put)\w*\b)', chunk)
            chunk = ' ; '.join(c for c in clauses if c and not re.search(r'\breject|\binvalid\b|\bmust\b|\brequired\b|\bmandatory\b|\bvalidat', c))
            if not chunk.strip():
                continue
        # Filters.
        for match in re.finditer(r'\b(?:skip|ignore|drop|discard|exclude|filter\s+out|remove)\s+(?:all\s+|any\s+|the\s+)?(' + '|'.join(SHORTHAND) +
                                 r')\s+\w+', chunk):
            rules.append({'kind': 'filter', 'field': 'status', 'op': '!=', 'value': SHORTHAND[match[1]]})
        for match in re.finditer(r'\b(?:skip|ignore|drop|discard|exclude|filter\s+out|remove)\s+' + _ITEM + r'\s+(?:where|when|if|whose|with|that\s+have)\s+', chunk):
            for cond in parse_condition(chunk[match.end():], original):
                rules.append(_rule('filter', cond, negate=True))
        if re.search(r'\b(?:must|should|will|shall|can|are\s+to|is\s+to|need\s+to|needs\s+to)\s+be\s+(?:ignored|dropped|skipped|discarded|filtered(?:\s+out)?|excluded)\b'
                     r'|\bare\s+test\s+data\b', chunk):
            for match in re.finditer(r'\b(?:with|where|whose|when)\s+', chunk):
                conds = parse_condition(chunk[match.end():], original)
                for cond in conds:
                    rules.append(_rule('filter', cond, negate=True))
                if conds:
                    break
        for match in re.finditer(r'\bunless\s+', chunk):
            for cond in parse_condition(chunk[match.end():], original):
                rules.append(_rule('filter', cond, negate=True))
        consumed = set()
        for match in re.finditer(r'\bonly\b[^.;\n]*?\b(?:if|when|where|whose|with|for)\s+', chunk):
            conds = parse_condition(chunk[match.end():], original)
            if conds:
                consumed.add(match.end())
            for cond in conds:
                rules.append(_rule('filter', cond))
        for match in re.finditer(r'\b(?:where|whose)\s+', chunk):
            if match.end() in consumed or re.search(r'\b(?:skip|ignore|drop|discard|exclude|filter\s+out|reject\w*)\b[^,;]*$', chunk[:match.start()]):
                continue
            for cond in parse_condition(chunk[match.end():], original):
                rules.append(_rule('filter', cond))
        for match in re.finditer(r'(?:^|[,(]\s*|\bthen\s+)\s*if\s+', chunk):
            conds = parse_condition(chunk[match.end():], original)
            if conds and re.search(r'\b(?:send|forward|publish|post|process|push|deliver|route|write|insert|load|then)\b', chunk[match.end():]):
                for cond in conds:
                    rules.append(_rule('filter', cond))
    unique, seen = [], set()
    for rule in rules + routes:
        # Restore the field's original spelling ("shipmentid" -> "shipmentId").
        found = re.search(rf'(?<![\w.]){re.escape(rule["field"])}(?![\w])', original, re.I)
        if found:
            rule['field'] = found[0]
    for rule in rules:
        key = (rule['kind'], rule['field'].lower(), rule['op'], repr(rule['value']).lower())
        if key not in seen:
            seen.add(key)
            unique.append(rule)
    return unique, routes


# ---------------------------------------------------------------------------
# Schedules

DAYS = {'sunday': 0, 'monday': 1, 'tuesday': 2, 'wednesday': 3, 'thursday': 4, 'friday': 5, 'saturday': 6,
        'sun': 0, 'mon': 1, 'tue': 2, 'tues': 2, 'wed': 3, 'thu': 4, 'thur': 4, 'thurs': 4, 'fri': 5, 'sat': 6}
ORDINAL = {'first': 1, '1st': 1, 'second': 2, '2nd': 2, 'third': 3, '3rd': 3, 'fourth': 4, '4th': 4}
DAY_WORD = r'(sun|mon|tue|tues|wed|thu|thur|thurs|fri|sat)(?:day|nesday|rsday|urday|sday)?s?'


def _time(text):
    """Return (hour, minute) for the first clock time in text, or None."""
    if re.search(r'\bmidnight\b', text):
        return 0, 0
    if re.search(r'\bnoon\b|\bmidday\b', text):
        return 12, 0
    match = re.search(r'\b(?:at|@|by|around)\s+(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?(?![\d:])'
                      r'(?:\s+(?:o\'?clock\s+)?(?:in\s+the\s+)?(morning|evening|afternoon|night))?', text)
    if not match:
        match = re.search(r'\b(\d{1,2}):(\d{2})\s*(am|pm)?\b|\b(\d{1,2})\s*(am|pm|a\.m\.|p\.m\.)', text)
        if not match:
            return None
        if match[4]:
            hour, minute, meridian, part = int(match[4]), 0, match[5], None
        else:
            hour, minute, meridian, part = int(match[1]), int(match[2]), match[3], None
    else:
        hour, minute, meridian, part = int(match[1]), int(match[2] or 0), match[3], match[4]
    meridian = (meridian or '').replace('.', '')
    if meridian == 'pm' and hour < 12 or part in ('evening', 'afternoon') and hour < 12 or part == 'night' and 6 <= hour < 12:
        hour += 12
    if meridian == 'am' and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return None
    return hour, minute


def parse_schedule(text: str):
    """Parse one schedule phrase into {'cron': ..., 'intervalSeconds': ..., 'phrase': ...} or None."""
    t = text
    dow = '*'
    hours_range = None
    if re.search(r'\bexcept\s+(?:on\s+)?weekends?\b|\bweek\s*days?\b|\bweekdays\b|\bon\s+a\s+weekday\b|\bbusiness\s+days?\b|'
                 r'\bmon(?:day)?\s*(?:-|to|through|thru)\s*fri(?:day)?\b|\bworking\s+days?\b', t):
        dow = '1-5'
    elif re.search(r'\bweekends?\b', t) and not re.search(r'\bexcept\b', t):
        dow = '0,6'
    days = [DAYS[m[1]] for m in re.finditer(r'\b(?:every|on|each)\s+' + DAY_WORD + r'\b', t)] or \
           [DAYS[m[1]] for m in re.finditer(r'\b' + DAY_WORD + r'\b', t) if re.search(r'\b(?:every|on|each|at)\b', t)]
    if days:
        # "every Monday and Thursday", "on Mon, Wed and Fri": the listed days join the first.
        days += [DAYS[m[1]] for m in re.finditer(r'(?:,|\band|\bor|&)\s*(?:on\s+)?' + DAY_WORD + r'\b', t)]
    if days and dow == '*':
        dow = ','.join(str(d) for d in sorted(set(days)))
    times = re.search(r'\b(twice|two\s+times|three\s+times|thrice|four\s+times)\s+(?:a|per|each|every)\s+day\b|\btwice\s+daily\b', t)
    if times:
        count = {'twice': 2, 'two times': 2, 'three times': 3, 'thrice': 3, 'four times': 4}.get(
            re.sub(r'\s+', ' ', times[1] or 'twice'), 2)
        clocks = []
        for clock in re.finditer(r'\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)', t):
            hour = int(clock[1]) % 12 + (12 if clock[3].startswith('p') else 0)
            clocks.append((hour, int(clock[2] or 0)))
        if len(clocks) >= 2 and len({minute for _, minute in clocks}) == 1:
            return {'cron': f'{clocks[0][1]} {",".join(str(h) for h in sorted({h for h, _ in clocks}))} * * {dow}'}
        return {'cron': f'0 {",".join(str(h) for h in range(0, 24, 24 // count))} * * {dow}'}
    if re.search(r'\bevery\s+other\s+day\b', t):
        clock = _time(t) or (0, 0)
        return {'cron': f'{clock[1]} {clock[0]} */2 * *'}
    if re.search(r'\bevery\s+other\s+hour\b', t):
        return {'cron': f'0 */2 * * {dow}'}
    business = re.search(r'\bbusiness\s+hours\b(?:\s*\(?\s*(\d{1,2})\s*(?:-|to)\s*(\d{1,2})\s*\)?)?', t)
    if business:
        hours_range = f'{int(business[1] or 9)}-{int(business[2] or 17)}'
        if dow == '*' and re.search(r'\bweekdays?\b', t):
            dow = '1-5'
    between = re.search(r'\bbetween\s+(\d{1,2})\s*(?:am)?\s*(?:and|-)\s*(\d{1,2})\s*(pm)?', t)
    if between and not hours_range:
        end = int(between[2]) + (12 if between[3] and int(between[2]) < 12 else 0)
        hours_range = f'{int(between[1])}-{end}'
    every = re.search(r'\bevery\s+(\d+|one|two|three|four|five|six|ten|fifteen|twenty|thirty)?\s*(seconds?|minutes?|hours?|days?)\b', t)
    if every:
        number = every[1]
        count = 1 if not number else (int(number) if number.isdigit() else NUMBER_WORDS[number])
        unit = every[2].rstrip('s')
        if unit == 'second':
            if count < 60:
                return {'intervalSeconds': count, 'cron': None}
            unit, count = 'minute', count // 60
        if unit == 'minute':
            cron = f'{"*" if count == 1 else "*/" + str(count)} {hours_range or "*"} * * {dow}'
            return {'cron': cron}
        if unit == 'hour':
            clock = _time(t)
            # Python 3.11 (used by the installer build) rejects backslashes inside f-string expressions.
            minute = clock[1] if clock and re.search(r'past|at\s+:', t) else 0
            step = '*' if count == 1 else f'*/{count}'
            cron = f'{minute} {step} * * {dow}'
            if hours_range and count == 1:
                cron = f'0 {hours_range} * * {dow}'
            return {'cron': cron}
        if unit == 'day' and count > 1:
            clock = _time(t) or (0, 0)
            return {'cron': f'{clock[1]} {clock[0]} */{count} * *'}
    if re.search(r'\bhourly\b|\bevery\s+hour\b|\bonce\s+an\s+hour\b|\beach\s+hour\b', t):
        return {'cron': f'0 {hours_range or "*"} * * {dow}'}
    nth = re.search(r'\b(first|second|third|fourth|1st|2nd|3rd|4th)\s+' + DAY_WORD + r'\s+of\s+(?:the|every|each)\s+month\b', t)
    clock = _time(t)
    if nth:
        week = ORDINAL[nth[1]]
        start = (week - 1) * 7 + 1
        hour, minute = clock or (0, 0)
        return {'cron': f'{minute} {hour} {start}-{start + 6} * {DAYS[nth[2]]}'}
    monthly = re.search(r'\bmonthly\b|\bevery\s+month\b|\beach\s+month\b|\b(first|1st)\s+day\s+of\s+(?:the|every|each)\s+month\b|'
                        r'\bon\s+the\s+(\d{1,2})(?:st|nd|rd|th)\s+of\s+(?:the|every|each)\s+month\b', t)
    if monthly:
        hour, minute = clock or (0, 0)
        day = monthly[2] or '1'
        return {'cron': f'{minute} {hour} {int(day)} * *'}
    if re.search(r'\bweekly\b|\bevery\s+week\b|\bonce\s+a\s+week\b', t) and dow == '*':
        hour, minute = clock or (0, 0)
        return {'cron': f'{minute} {hour} * * 1'}
    daily = re.search(r'\b(?:daily|nightly|every\s+(?:day|night|morning|evening|afternoon)|each\s+(?:day|night|morning|evening)|'
                      r'once\s+a\s+day|once\s+per\s+day|per\s+day|every\s+24\s+hours|at\s+midnight|end\s+of\s+(?:the\s+)?day|'
                      r'overnight|tonight|each\s+weekday|every\s+weekday|weekdays|week\s+days)\b', t)
    if daily or days or dow != '*' or (clock and re.search(r'\b(?:at|on)\b', t)):
        if not (daily or days or dow != '*' or re.search(r'\b(?:run|runs|job|schedule|scheduled|it\s+is)\b', t)):
            return None
        hour, minute = clock or ((7 if re.search(r'\bmorning\b', t) else 0), 0)
        if clock is None and re.search(r'\bevening\b', t):
            hour = 18
        result = {'cron': f'{minute} {hour} * * {dow}'}
        if clock is None and re.search(r'\b(?:night|nightly|overnight)\b', t):
            result['unspecifiedTime'] = True
        return result
    return None


SCHEDULE_CUE = re.compile(r'\b(?:every\s+(?:\d+\s+|one\s+|two\s+|three\s+|four\s+|five\s+|six\s+|ten\s+|fifteen\s+|twenty\s+|thirty\s+)?'
                          r'(?:seconds?|minutes?|hours?|days?|nights?|mornings?|evenings?|weeks?|months?|weekdays?|'
                          r'(?:sun|mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|satur)days?)|hourly|daily|nightly|weekly|monthly|'
                          r'once\s+(?:a|per)\s+(?:day|week|hour|month)|on\s+weekdays|weekdays\s+at|each\s+(?:week)?(?:day|night|morning)|'
                          r'(?:twice|two\s+times|three\s+times|thrice|four\s+times)\s+(?:a|per|each|every)\s+day|twice\s+daily|'
                          r'every\s+other\s+(?:day|hour)|'
                          r'(?:first|second|third|1st|2nd|3rd)\s+\w+day\s+of|at\s+midnight|on\s+(?:sun|mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|satur)days?|'
                          r'it\s+is\s+\d{1,2}:\d{2}|(?:at|on)\s+the\s+first\s+day|first\s+day\s+of)\b')


def extract_schedules(text, spans):
    found = []
    for sentence in spans:
        chunk = text[sentence.start:sentence.end]
        if re.search(r'\bretr(?:y|ies|ied)\b|\btry\s+again\b|\bwait\b', chunk) and not re.search(r'\b(?:hourly|daily|nightly|weekly|run|poll|sync|pull)\b', chunk):
            continue
        cues = [m for m in SCHEDULE_CUE.finditer(chunk)
                if not re.search(r'\bretr\w*\b[^,;]*$|\bcache\b[^,;]*$|\bfor\s*$|\bwithin\s*$|\blast\s*$', chunk[:m.start()])
                # "daily" inside a name or path (/exports/daily-orders.csv, topic daily.sales) is not a schedule.
                and not (chunk[m.start() - 1:m.start()] in ('/', '-', '.', '_') and m.start() > 0)
                and not re.match(r'[-_/]|\.\w', chunk[m.end():m.end() + 2])]
        merged = []
        for match in cues:
            # "every night at midnight" is one phrase; "every 15 minutes and also nightly" are two.
            if merged and not re.search(r',|\band\b|\bor\b|\bbut\b|\bthen\b|\balso\b', chunk[merged[-1].end():match.start()]):
                continue
            merged.append(match)
        cues = merged
        previous_end = 0
        for index, match in enumerate(cues):
            # Each schedule phrase reads its own clause: from the clause start up to the next schedule phrase.
            head = chunk[previous_end:match.start()]
            marks = [m.end() for m in re.finditer(r',|\band\s+(?:also\s+)?|\bthen\b', head)]
            start = previous_end + (marks[-1] if marks else 0)
            end = cues[index + 1].start() if index + 1 < len(cues) else len(chunk)
            previous_end = match.end()
            parsed = parse_schedule(chunk[start:end])
            if not parsed:
                continue
            parsed['phrase'] = match[0]
            # "the daily payments file", "copy daily sales" describe data, not when the flow runs.
            parsed['weak'] = bool(re.fullmatch(r'daily|nightly|weekly|monthly|hourly', match[0]) and re.match(
                r'\s+(?!at\b|on\b|by\b|basis\b|run\b|schedule\b|job\b|batch\b|sync\b|from\b|to\b|in\b|into\b|and\b|or\b|until\b|before\b|after\b)[a-z]',
                chunk[match.end():]))
            found.append(parsed)
    unique, seen = [], set()
    for item in found:
        key = (item.get('cron'), item.get('intervalSeconds'))
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


# ---------------------------------------------------------------------------
# Retries, errors, operations, formats, mappings, acknowledgement

def _count_word(word):
    word = word.lower()
    return int(word) if word.isdigit() else NUMBER_WORDS.get(word)


def _seconds(number, unit):
    value = _count_word(number) if not str(number).isdigit() else int(number)
    unit = unit.lower()
    return value * (60 if unit.startswith('min') else 3600 if unit.startswith('h') else 1)


CODE = r'\b(?:http\s+)?([45]\d\d|[45]xx)\b'


def extract_retry(text, spans):
    retry = None
    for sentence in spans:
        chunk = text[sentence.start:sentence.end]
        if not re.search(r'\bretr(?:y|ies|ied|ying)\b|\btry\s+again\b|\bre-?attempt\w*\b', chunk):
            continue
        if re.search(r"\b(?:do\s+not|don'?t|never|no)\s+retr(?:y|ies)\s+(?:anything|at\s+all|any)\b|\bno\s+retries\b|\bwithout\s+retr", chunk) \
                and not re.search(r'\bretry\s+\d|\bretry\s+(?:once|twice)', chunk):
            continue
        retry = retry or {'count': None, 'intervalSeconds': None, 'backoff': None, 'on': [], 'notOn': []}
        negative = []
        for match in re.finditer(r"\b(?:don'?t|do\s+not|never|no)\s+retr\w*\s+(?:on|for|if|when)?\s*(?:an?\s+|any\s+)?"
                                 r"((?:(?:http\s+)?(?:[45]\d\d|[45]xx)(?:\s+errors?)?(?:\s*(?:,|or|and)\s*)?)+)", chunk):
            negative.append((match.start(), match.end()))
            retry['notOn'] += [code for code in re.findall(r'[45]\d\d|[45]xx', match[1]) if code not in retry['notOn']]
        for match in re.finditer(r'\b(?:except|excluding|but\s+not)\s+(?:on\s+|for\s+)?((?:[45]\d\d|[45]xx)(?:\s*(?:,|or|and)\s*(?:[45]\d\d|[45]xx))*)', chunk):
            negative.append((match.start(), match.end()))
            retry['notOn'] += [code for code in re.findall(r'[45]\d\d|[45]xx', match[1]) if code not in retry['notOn']]
        count = re.search(r'\b(?:retr\w*|try\s+again|attempt\w*)\s+(?:it\s+|them\s+|the\s+\w+\s+)?(?:up\s+to\s+|at\s+most\s+|max(?:imum)?\s+)?'
                          r'(once|twice|thrice|\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b(?!\s*(?:seconds?|minutes?|hours?|s\b|ms\b))', chunk) or \
            re.search(r'\bup\s+to\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:times|attempts|retries)\b', chunk) or \
            re.search(r'\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:retries|retry\s+attempts|attempts)\b', chunk)
        if count and retry['count'] is None:
            retry['count'] = _count_word(count[1])
        interval = (re.search(r'\bevery\s+(\d+|one|two|five|ten|thirty|fifteen|twenty)\s*(seconds?|secs?|s|minutes?|mins?|hours?)\b', chunk) or
                    re.search(r'\b(?:after|wait(?:ing)?(?:\s+for)?|delay\s+of|starting\s+at|spaced|interval\s+of)\s+(\d+|one|two|five|ten|thirty|fifteen|twenty)\s*'
                              r'(seconds?|secs?|s|minutes?|mins?|hours?)\b', chunk) or
                    re.search(r'\b(\d+)[- ]?(second|sec|s|minute|min)\s+(?:delay|interval|wait|gap|pause)\b', chunk))
        if interval and retry['intervalSeconds'] is None:
            retry['intervalSeconds'] = _seconds(interval[1], interval[2])
        backoff = re.search(r'\b(exponential|fixed|linear|constant)\b', chunk)
        if backoff and retry['backoff'] is None:
            retry['backoff'] = {'linear': 'fixed', 'constant': 'fixed'}.get(backoff[1], backoff[1])

        def positive(position):
            return not any(start <= position < end for start, end in negative)
        for match in re.finditer(r'\btime(?:s|d)?[- ]?outs?\b|\btimes?\s+out\b|\btimed\s+out\b', chunk):
            if positive(match.start()) and 'timeout' not in retry['on']:
                retry['on'].append('timeout')
        for match in re.finditer(r'\bconnection\s+(?:errors?|failures?|fails?|issues?|problems?|refused|resets?|drops?|is\s+lost|lost)\b|'
                                 r'\bconnectivity\b|\bnetwork\s+(?:errors?|issues?|failures?)\b|\bconnection\s+(?:to\s+\w+\s+)?fails\b', chunk):
            if positive(match.start()) and 'connection' not in retry['on']:
                retry['on'].append('connection')
        for match in re.finditer(CODE, chunk):
            if positive(match.start()) and match[1] not in retry['on'] and match[1] not in retry['notOn']:
                retry['on'].append(match[1])
        for match in re.finditer(r'\b(?:rate[- ]limit(?:ed|ing)?|too\s+many\s+requests|throttled)\b', chunk):
            if positive(match.start()) and re.search(r'\bretr', chunk) and '429' not in retry['on'] and re.search(r'\bon\s+rate|\bif\s+(?:we\s+are\s+)?rate|throttled', chunk):
                retry['on'].append('429')
        for match in re.finditer(r'\bservice\s+unavailable\b', chunk):
            if positive(match.start()) and '503' not in retry['on']:
                retry['on'].append('503')
    return retry


ERROR_ACTIONS = [
    ('dead_letter', r'\bdead[- ]?letter\w*|\bdlq\b|\berror\s+(?:queue|topic)\b|\bpark\w*\b|\bpoison\b|\bquarantin\w*|\bretry\s+queue\b|\bparking\s+lot\b'),
    ('email', r'\be-?mails?\b|\bmail\b|@[\w-]+\.'),
    ('alert', r'\balert\w*\b|\bslack\b|\bteams\b|\bpager\s*duty\b|\bpage\s+(?:the|us|on-?call|someone)|\bopsgenie\b|\bnotify\b|\bwebhook\s+alert'),
    ('log', r'\blog(?:s|ged|ging)?\b'),
    ('file', r'\b(?:error|failed|failure|rejected|reject|bad|exception)s?\s+(?:folder|directory|dir|path|file)\b|\b(?:folder|directory)\b|(?<![\w])/[\w.-]+/[\w./-]*'),
]


def extract_on_error(text, errors):
    actions = []
    for span in errors:
        chunk = text[span.start:span.end]
        for action, pattern in ERROR_ACTIONS:
            for match in re.finditer(pattern, chunk):
                if re.search(r"\b(?:never|don'?t|do\s+not|no)\s+(?:\w+\s+){0,1}$", chunk[:match.start()]):
                    continue
                if action == 'alert' and match[0] == 'notify' and re.search(r'\be-?mail\b', chunk):
                    continue
                if action == 'log' and re.search(r'\b(?:audit|access|application)\s+$', chunk[:match.start()]):
                    continue
                if action == 'email' and re.search(r'\bnever\s+email\b', chunk):
                    continue
                if action not in actions:
                    actions.append(action)
                break
    if 'dead_letter' in actions and 'file' in actions:
        pass
    return actions


OPERATION_PATTERNS = [
    ('aggregate', r'\baggregat\w*|\bgroup\s+(?:every\s+)?\d+\s+\w+|\bbatch(?:es)?\s+of\s+\d+|\bcombine\s+\w+\s+into|\bin\s+batches\b|\bbatch\s+them\b'),
    ('split', r'\bsplit\w*\b|\bdebatch\w*|\binto\s+individual\b|\beach\s+(?:line|record|item)\s+(?:separately|individually)'),
    ('deduplicate', r'\bde-?dup\w*|\bduplicates?\b|\bremove\s+duplicates?\b|\bidempoten\w*'),
    ('validate_document', r'\bvalidat\w*\b[^.;]{0,50}\b(?:schema|xsd|wsdl|json\s+schema|against)\b|\bschema\s+validation\b'),
    ('jwt_sign', r'\bsign\w*\b[^.;]{0,30}\bjwt\b|\b(?:issue|create|generate|mint)\s+(?:a\s+)?jwt\b'),
    ('jwt_verify', r'\b(?:verify|validate|check)\w*\s+(?:the\s+)?(?:incoming\s+)?jwt\b|\bjwt\s+(?:validation|verification)\b'),
    ('verify_signature', r'\bverif\w*\s+(?:the\s+|its\s+|their\s+)?(?:digital\s+)?signatures?\b|\bsignature\s+(?:check|verification)\b'),
    ('encrypt', r'\bencrypt(?:s|ing)?\b(?!ed)|\bpgp[- ]encrypt\b'),
    ('decrypt', r'\bdecrypt\w*'),
    ('sign', r'\bsign(?:s|ing)?\s+(?:it|them|the\s+(?:file|payload|message|document)s?)\b(?![^.;]{0,20}\bjwt\b)|\bdigitally\s+sign\b'),
    ('mask', r'\bmask\w*|\bredact\w*|\bobfuscat\w*|\banonymi[sz]\w*|\bpseudonymi[sz]\w*'),
    ('compress', r'(?<![\w-])(?:compress(?:es|ing)?|gzip)\b(?!-)(?![^.;]{0,6}\bcompressed\b)'),
    ('decompress', r'\bdecompress\w*|\bgunzip\w*|\binflate\b|\buncompress\w*'),
    ('zip', r'(?<![\w-])zip(?:s|ped|ping)?\s+(?:the|it|them|all|up|each)\b|\bcreate\s+a\s+zip\b|\bpack\s+\w+\s+into\s+a\s+zip\b'),
    ('unzip', r'\bunzip\w*|\bunpack\w*|\bextract\s+the\s+zip\b'),
    ('cache', r'\bcach(?:e|ed|es|ing)\b'),
    ('rate_limit', r'\brate[- ]limit\w*|\bthrottl\w*|\b(?:requests|calls|messages)\s+per\s+(?:second|minute)\b|\bdon\'?t\s+exceed\s+\d+'),
    ('claim_check', r'\bclaim[- ]check\b'),
    ('resequence', r'\bre-?sequenc\w*|\bre-?order\s+(?:them|the\s+\w+)\s+by\b|\bin\s+sequence\s+order\b'),
    ('join', r'\bjoin\b(?!\s+(?:us|the\s+team|the\s+call))'),
    ('edi_parse', r'\bparse\s+(?:the\s+)?(?:x12\s+|edifact\s+)?edi\b|\bparse\s+(?:the\s+)?(?:x12|edifact)\b'),
    ('edi_render', r'\b(?:render|generate|create|build|produce)\w*\s+(?:them\s+|it\s+)?(?:as\s+)?(?:an?\s+)?(?:x12\s+|edifact\s+)?edi\b|\bas\s+edi\s+\d{3}\b'),
    ('edi_ack', r'\b997\b|\b999\b|\bfunctional\s+ack\w*|\bta1\b|\bedi\s+ack\w*'),
    ('cloudevent', r'\bcloud\s*events?\b'),
    ('watermark', r'\bsince\s+(?:the\s+)?(?:last|previous)\s+(?:run|sync|execution|extract|poll)\b|\bincremental\w*|\bdelta\b|'
                  r'\bonly\s+(?:the\s+)?new\s+(?:rows|records)\b|\bhigh[- ]water\s*mark\b|\bwatermark\w*|\bchanged\s+since\b'),
    # Integration toolkit (integration_toolkit.py, odata_connector.py).
    ('webhook_verify', r'\b(?:verify|validate|check)\w*\s+(?:the\s+|its\s+|their\s+)?(?:\w+\s+)?webhook\s+signatures?\b|'
                       r'\bwebhook\s+signature\s+(?:check|verification|validation)\b|\bx-hub-signature|\bstripe-signature\b|\bx-slack-signature\b'),
    ('webhook_sign', r'\bsign(?:s|ing)?\s+(?:the\s+|our\s+|each\s+)?(?:outgoing\s+|outbound\s+)?webhooks?\b'),
    ('hash', r'\b(?:sha-?256|sha-?512|md5|crc-?32)\s+(?:hash|digest|checksum)\b|\bidempotency\s+key\b|'
             r'\b(?:compute|calculate|generate|add)\s+(?:a\s+|the\s+)?(?:hash|checksum|digest)\b'),
    ('schedule_window', r'\b(?:during|within|inside|outside(?:\s+of)?)\s+(?:the\s+)?(?:business|office|working)\s+hours\b|'
                        r'\bmaintenance\s+windows?\b|\bonly\s+(?:on\s+)?(?:weekdays|business\s+days)\b'),
    ('template', r'\b(?:render|fill|merge)\w*\s+(?:in\s+)?(?:a\s+|the\s+|an?\s+\w+\s+)?templates?\b|\busing\s+a\s+template\b'),
    ('json_patch', r'\bjson\s*patch\b|\bmerge\s+patch\b|\brfc\s*6902\b|\brfc\s*7386\b'),
    ('odata', r'\bodata\b'),
]
FORMAT_PATTERNS = [
    ('json', r'\bjson\b'), ('xml', r'\bxml\b|\bxsd\b'), ('csv', r'\bcsv\b|\bcomma[- ]separated\b|\bdelimited\b|\.csv\b'),
    ('flat', r'\bfixed[- ]width\b|\bpositional\b|\bflat\s+file\b|\bfixed[- ]length\b'), ('avro', r'\bavro\b'),
    ('edi', r'\bedi\b|\bx12\b|\bedifact\b'), ('idoc', r'\bidocs?\b'), ('excel', r'\bexcel\b|\bxlsx\b|\bspreadsheets?\b|\bworkbooks?\b'),
]


def extract_operations(text):
    found = []
    for name, pattern in OPERATION_PATTERNS:
        if re.search(pattern, text):
            found.append(name)
    if 'jwt_sign' in found and 'sign' in found:
        found.remove('sign')
    # A webhook signature check is the specific form of a signature check.
    if 'webhook_verify' in found and 'verify_signature' in found:
        found.remove('verify_signature')
    if 'webhook_sign' in found and 'sign' in found:
        found.remove('sign')
    if 'decompress' in found and 'compress' in found and not re.search(r'(?<![\w-])compress(?:es|ing)?\s+(?:the|it|them)', text):
        found.remove('compress')
    if 'unzip' in found and 'zip' in found and not re.search(r'(?<![\w-])zip\s+(?:the|it|them|all)', text):
        found.remove('zip')
    if 'deduplicate' in found and re.search(r'\bduplicate\s+(?:delivery|check)', text) and not re.search(r'de-?dup', text):
        found.remove('deduplicate')
    return found


def extract_formats(text):
    return [name for name, pattern in FORMAT_PATTERNS if re.search(pattern, text)]


IDENT = r'[A-Za-z_@][\w.@\[\]-]*(?:\s+[A-Z][\w-]*)?'
TRANSFORM_WORDS = r'(?:upper\s*-?case|lower\s*-?case|trim|format\w*|default\w*|set|mask|map|rename|convert)'


def _ident(raw, original, near=None):
    raw = raw.strip(' `"\'.,;:')
    raw = re.sub(r'^(?:the|a|an|field|fields|column|attribute)\s+', '', raw, flags=re.I)
    raw = re.sub(r'\s+(?:field|fields|column|attribute|value)$', '', raw, flags=re.I)
    if not raw or raw.lower() in BAD_FIELDS or raw.lower() in ('both', 'all', 'them', 'it'):
        return None
    # Restore the written casing; with several spellings ("Amount to amount") take the nearest one.
    found = list(re.finditer(rf'(?<![\w.-]){re.escape(raw)}(?![\w-])', original, re.I))
    if found and near is not None:
        found.sort(key=lambda m: abs(m.start() - near))
    value = found[0][0] if found else raw
    words = value.split()
    if len(words) > 1 and not all(w[:1].isupper() for w in words):
        return None
    return value


def _singular(name):
    if re.fullmatch(r'[a-z]+s', name) and name not in ('status', 'address', 'class', 'series', 'access', 'news', 'process'):
        return name[:-1]
    return name


def extract_mappings(text, original):
    mappings = []

    def add(source, target, transform=None):
        if not source or not target:
            return
        for item in mappings:
            if item['source'].lower() == source.lower() and item['target'].lower() == target.lower():
                if transform and not item['transform']:
                    item['transform'] = transform
                return
        mappings.append({'source': source, 'target': target, 'transform': transform})

    cursor = 0
    scale = len(original) / max(1, len(text))
    for sentence in re.split(r'(?<=[.;!?])\s+|\n', text):
        offset = text.find(sentence, cursor)
        cursor = max(cursor, offset)
        lower = sentence

        def near(position):
            return int((offset + position) * scale)
        sentence_mappings = []
        mapping_line = re.search(r'\b(?:map|maps|mapped|mapping|rename|renamed)\b|->', lower)
        # map A to B[, C to D][ and E to F]
        for match in re.finditer(r'\b(?:map(?:s|ped|ping)?|rename[sd]?)\s+(?:the\s+)?(?:fields?\s*:?\s*)?(.+?)\s+(?:to|as|into|->)\s+([A-Za-z_@][\w.@-]*)', lower):
            source, target = _ident(match[1], original, near(match.start(1))), _ident(match[2], original, near(match.start(2)))
            if source and target and not re.search(TRANSFORM_WORDS, match[1]):
                add(source, target)
                sentence_mappings.append((source, target))
            tail_start = match.end()
            tail = lower[tail_start:]
            while True:
                more = re.match(r'\s*(?:,\s*(?:and\s+)?|\s+and\s+)(?!' + TRANSFORM_WORDS + r'\b)([A-Za-z_@][\w.@-]*(?:\s+[A-Za-z][\w-]*)?)\s+(?:to|->)\s+([A-Za-z_@][\w.@-]*)', tail)
                if not more:
                    break
                source = _ident(more[1], original, near(tail_start + more.start(1)))
                target = _ident(more[2], original, near(tail_start + more.start(2)))
                if source and target:
                    add(source, target)
                    sentence_mappings.append((source, target))
                tail_start += more.end()
                tail = tail[more.end():]
        if mapping_line or re.match(r'\s*[-*]\s', original[:0] + sentence):
            for match in re.finditer(r'(?:^|[,:;\s])([A-Za-z_@][\w.@-]*)\s*->\s*([A-Za-z_@][\w.@-]*)', lower):
                left, right = match[1], match[2]
                if any(re.fullmatch(p.pattern, left) or re.fullmatch(p.pattern, right) for p, _, _ in ALIAS_PATTERNS):
                    continue
                source, target = _ident(left, original), _ident(right, original)
                if source and target:
                    add(source, target)
                    sentence_mappings.append((source, target))
        for kind, pattern in (('uppercase', r'upper\s*-?case'), ('lowercase', r'lower\s*-?case'), ('trim', r'trim(?:med|s)?')):
            # "uppercase the customer name": the text is lower-cased, so a second word is any word
            # that is not a joining word; "customer name" becomes the field customerName.
            for match in re.finditer(rf'\b{pattern}\s+(?!(?:and|or|then|before|after|when|if)\b)(?:the\s+|their\s+|its\s+)?([A-Za-z_@][\w.@-]*(?:\s+(?!(?:and|or|then|to|in|on|of|for|with|before|after|when|if|field|fields|value|values|before|so)\b)[a-z][\w-]*)?)', lower):
                name = match[1].rstrip('.')
                if ' ' in name and _ident(name, original) is None:
                    name = _field_name(name) or name.split()[0]
                if name in ('both', 'all', 'them', 'it', 'each', 'every'):
                    for source, target in sentence_mappings:
                        for item in mappings:
                            if item['source'] == source and item['target'] == target:
                                item['transform'] = kind
                    continue
                field_name = _ident(name, original)
                if field_name and field_name.lower() not in ('and', 'the', 'fields', 'values', 'names', 'text'):
                    existing = next((m for m in mappings if m['source'].lower() == field_name.lower() or m['target'].lower() == field_name.lower()), None)
                    if existing:
                        existing['transform'] = kind
                    else:
                        add(field_name, field_name, kind)
            for match in re.finditer(rf'\b([A-Za-z_@][\w.@-]*)\s+{pattern}\b', lower):
                if match[1] in ('and', 'the', 'to', 'then', 'both', 'all', 'it', 'them', 'in', 'as', 'with', 'map', 'mapp'):
                    continue
                field_name = _ident(match[1], original)
                if field_name:
                    existing = next((m for m in mappings if m['target'].lower() == field_name.lower()), None)
                    if existing:
                        existing['transform'] = kind
                    else:
                        add(field_name, field_name, kind)
        for match in re.finditer(r'\b(?:format(?:ting|s|ted)?\s+(?:the\s+)?([A-Za-z_@][\w.@-]*(?:\s+[A-Z][\w-]*)?)\s+as|'
                                 r'([A-Za-z_@][\w.@-]*)\s+formatted\s+as)\s+([^\s,;]+(?:\s+HH:mm(?::ss)?)?)', lower):
            name = match[1] or match[2]
            pattern = re.search(re.escape(match[3]), original, re.I)
            pattern = (pattern[0] if pattern else match[3]).rstrip('.')
            if not re.search(r'[yYdM]', pattern):
                continue
            field_name = _ident(name, original)
            if field_name:
                field_name = _singular(field_name)
                existing = next((m for m in mappings if m['target'].lower() == field_name.lower()), None)
                if existing:
                    existing['transform'] = 'date:' + pattern
                else:
                    add(field_name, field_name, 'date:' + pattern)
        for match in re.finditer(r'\bdefault(?:ing|s)?\s+(?:the\s+)?([A-Za-z_@][\w.@-]*)\s+to\s+(?:the\s+value\s+)?([^\s,;]+)', lower):
            field_name, value = _ident(match[1], original), _ident(match[2], original) or match[2]
            if field_name:
                add(field_name, field_name, 'default:' + value.rstrip('.'))
        for match in re.finditer(r'\bset\s+(?:the\s+)?([A-Za-z_@][\w.@-]*)\s+to\s+(?:the\s+)?(?:constant\s+|fixed\s+value\s+|literal\s+)([^\s,;]+)', lower):
            field_name, value = _ident(match[1], original), _ident(match[2], original) or match[2]
            if field_name:
                add(field_name, field_name, 'constant:' + value.rstrip('.'))
    return mappings


ACK = re.compile(r"\b(?:acknowledg\w*|ack)\b(?!\s*(?:id|mode)\b)|\bcommit\s+(?:the\s+)?(?:kafka\s+)?offsets?\b|\bconfirm\s+(?:the\s+)?"
                 r"(?:message|receipt|delivery)\b|\b(?:respond|responds|reply|replies|return|returns|send\s+back)\b[^.;\n]{0,40}?"
                 r"(?:\b[1-5]\d\d\b|\baccepted\b|\bcreated\b|\bok\b|\bresponse\b|\bcaller\b|\bstatus\s+code\b|\bsender\b|\bdevice\b)")


def extract_ack(text):
    for match in ACK.finditer(text):
        before = text[max(0, match.start() - 40):match.start()]
        if re.search(r'\bfunctional\s*$|\b(?:997|999|edi|mdn)\s+$', before) or re.match(r'ack\w*\s+(?:997|999)', match[0]):
            continue
        if re.search(r'\b(?:if|when|unless)\s+(?:the\s+)?[\w-]+(?:\s+api)?\s*$', before):
            continue
        if re.match(r'(?:return|returns)\b', match[0]) and re.search(r'\b(?:fetch|get|query)\b', before):
            continue
        return True
    return False


# ---------------------------------------------------------------------------
# Details: names of topics, queues, tables, paths and URLs near each mention

def _details(original_lower, mention):
    window = original_lower[mention.start:mention.end + 80]
    # Details belong to the clause that names the system: stop at the next clause boundary.
    boundary = re.search(r'[;,]\s|\.(?:\s|$)|\s(?:and|then|but)\s+(?:also\s+)?(?:move|send|publish|write|copy|archive|email|'
                         r'alert|log|notify|route|forward|post|push|put|drop|load|insert|store|reply|respond|return)\w*\b',
                         window[mention.end - mention.start:])
    if boundary:
        window = window[:mention.end - mention.start + boundary.start()]
    detail = {}
    for key, pattern in (('topic', r'\btopic\s+(?:named\s+|called\s+)?["\'`]?([\w.$/-]+)'),
                         ('queue', r'\bqueue\s+(?:named\s+|called\s+)?["\'`]?([\w.$/-]+)'),
                         ('subscription', r'\bsubscription\s+["\'`]?([\w.$/-]+)'),
                         ('table', r'\btable\s+["\'`]?([\w.$]+)'),
                         ('bucket', r'\b(?:bucket|container)\s+["\'`]?([\w.$/-]+)'),
                         ('index', r'\bindex\s+["\'`]?([\w.$-]+)'),
                         ('collection', r'\bcollection\s+["\'`]?([\w.$-]+)')):
        match = re.search(pattern, window)
        if match and match[1].lower() not in ('and', 'to', 'in', 'on', 'the', 'with', 'from', 'into', 'every', 'for', 'which'):
            detail[key] = match[1].rstrip('.,')
    before = original_lower[max(0, mention.start - 40):mention.start]
    for key, pattern in (('topic', r'\btopic\s+["\'`]?([\w.$/-]+)\s*(?:on|in)?\s*(?:the\s+)?$'),):
        match = re.search(pattern, before)
        if match and key not in detail:
            detail[key] = match[1].rstrip('.,')
    path = re.search(r'(?<![\w:/])(/[\w{}.$-]+(?:/[\w{}.$-]+)*)|(?<![\w])([a-z]:\\(?:[\w.$-]+\\)*[\w.$-]+)', window)
    if path:
        detail['path'] = (path[1] or path[2]).rstrip('.')
    # A URL near a broker or database names another endpoint (an enrichment call, the delivery API), not this one.
    # Search to the end of the text so a URL that starts inside the window is never cut short.
    offset = mention.start if original_lower.startswith(('http://', 'https://'), mention.start) else max(0, mention.start - 80)
    url = re.search(r'https?://[^\s,;"\']+', original_lower[offset:])
    if url and url.start() + offset <= mention.end + 80 and mention.system in URL_SYSTEMS:
        detail['url'] = url[0].rstrip('.')
    elif url and mention.system in VENDOR_SYSTEMS and url.start() + offset >= mention.end and not re.search(
            r'\b(?:to|into|onto|and|then|call\w*|via|using|from)\b|[,;]', original_lower[mention.end:url.start() + offset]) \
            and url.start() + offset - mention.end <= 40:
        detail['url'] = url[0].rstrip('.')  # "the Salesforce API at https://…" names the vendor endpoint
    method = re.search(r'\b(get|post|put|patch|delete)\s+(/[\w{}./-]+)', original_lower[max(0, mention.start - 60):mention.end + 60])
    if method:
        detail.update(method=method[1].upper(), path=method[2].rstrip('.'))
    if mention.system in LISTABLE and re.search(
            r'\b(?:list(?:s|ed|ing)?|enumerat\w*)\s+(?:(?:all|every|the|new|any|of)\s+)*(?:[\w-]+\s+)?(?:objects?|files?|keys?|blobs?|contents?|entries|items?)'
            r'\b(?:\s+[\w./-]+){0,4}?\s*$', original_lower[max(0, mention.start - 80):mention.start]):
        detail['action'] = 'list'  # "list the objects in the S3 bucket …": enumerate, do not read one object
    return detail


LISTABLE = {'s3', 'sftp', 'ftp', 'file'}
URL_SYSTEMS = {'http', 'soap', 'graphql', 'websocket', 'sse', 'as2', 'email'}


UNKNOWN_SYSTEM = re.compile(r'\b(?:the\s+)?([A-Z][A-Za-z0-9]+)\s+(?:system|server|platform|application|app|tool|portal)\b')
UNKNOWN_STOP = {'The', 'Our', 'This', 'That', 'Each', 'Every', 'Legacy', 'Source', 'Target', 'Order', 'Billing', 'CRM', 'ERP', 'HR',
                'SFTP', 'FTP', 'File', 'Mail', 'Email', 'Web', 'Mainframe', 'Partner', 'Payment', 'Payroll', 'Warehouse', 'Inventory',
                'Finance', 'Customer', 'Ticketing', 'Dispatch', 'Booking', 'Reservation', 'Accounting', 'Shipping', 'Logistics', 'POS',
                'WMS', 'TMS', 'MES', 'PLM', 'EHR', 'EMR', 'LIMS', 'IoT', 'API', 'REST', 'SOAP', 'Core', 'Banking', 'Main', 'New', 'Old',
                'Upstream', 'Downstream', 'Internal', 'External', 'Central', 'Reporting', 'Analytics', 'Ledger', 'GL', 'Pricing', 'Claims',
                'Fleet', 'Metering', 'Trading', 'Settlement', 'Ops', 'Operations', 'Monitoring', 'Build', 'Ingestion', 'Notification'}


def unknown_systems(original):
    found = []
    for match in UNKNOWN_SYSTEM.finditer(original):
        word = match[1]
        lowered = word.lower()
        if word in UNKNOWN_STOP or lowered in COMMON:
            continue
        if any(pattern.fullmatch(lowered) for pattern, _, _ in ALIAS_PATTERNS):
            continue
        if correct_word(lowered) in VOCABULARY or any(pattern.search(lowered) for pattern, _, _ in ALIAS_PATTERNS):
            continue
        if word not in found:
            found.append(word)
    return found


# ---------------------------------------------------------------------------
# Flows

def count_flows(text, mentions):
    segments = re.split(r'\n\s*(?:\d+[.)]|[-*])\s+|\(\d\)|\b(?:first|second|third)\s*[,:;]|;|\.\s+(?:also|then|and)\b|,\s*and\s+(?=(?:\(\d\)|[\w/]+\s+for\b|sync|consume|'
                        r'read|pull|send|push|\w+\s+\w+\s+to\b))|,\s*(?=[a-z]+\s+[a-z]+\s+to\s+[a-z]+\b)', text)
    count, cursor = 0, 0
    for segment in segments:
        start = text.find(segment, cursor)
        if start < 0:
            continue
        end = start + len(segment)
        cursor = end
        inside = [m for m in mentions if start <= m.start < end]
        if any(m.role == 'source' for m in inside) and any(m.role == 'target' for m in inside):
            count += 1
    return max(1, count)


# ---------------------------------------------------------------------------
# Main entry point

REALTIME = re.compile(r'\b(?:real[- ]?time|immediately|instantly|as\s+soon\s+as\s+possible|streaming\s+in\s+real)\b')
FILE_ARRIVAL = re.compile(r'\b(?:when(?:ever)?|once|as\s+soon\s+as|each\s+time|every\s+time|given|for\s+every\s+new)\b(?:[^.;\n]|\.(?=\S)){0,90}?\b'
                          r'(?:arriv\w*|lands?|landed|appear\w*|(?:is|are|gets?|get)\s+(?:dropped|uploaded|placed|put|created|added|written)|dropped|uploaded)\b')
FILE_WORD = re.compile(r'\b(?:files?|archives?|archve|workbooks?|spreadsheets?|documents?|csv|zip|they|it|reports?|exports?|extracts?|'
                       r'pdfs?|images?|objects?)\b|\.(?:csv|xml|json|txt|xlsx|zip|dat|edi|pdf|gz)\b')
LISTENER_SYSTEMS = {'http', 'soap', 'as2'}
FILE_SYSTEMS = {'sftp', 'ftp', 'file', 's3', 'gcs', 'azure_blob', 'excel'}


def understand(text: str) -> dict:
    """Return the structured interpretation of a plain-English requirement."""
    from .ai_redaction import redact
    from .ai_transformation import blank, detect as detect_transformation, without_document_clause
    from .ai_plain_english import clarify
    original = text or ''
    prose = clarify(re.sub(r'```.*?(?:```|\Z)', ' ', original, flags=re.S))
    norm, corrections = normalize(prose)
    original_lower = norm
    spans = sentences(norm)
    errors = error_spans(norm, spans)
    # An Excel sheet or schema that defines the target structure is a mapping document, not a system.
    transformation, document_spans = detect_transformation(norm)
    mentions = [m for m in find_mentions(norm) if not any(start < m.end and m.start < end for start, end in document_spans)]
    # A weak generic noun yields to a specific system in the same phrase.
    strong = [m for m in mentions if not m.weak]
    kept = []
    for mention in mentions:
        if mention.weak:
            near = [s for s in strong if abs(s.start - mention.start) < 45 and _sentence_of(spans, s.start) is _sentence_of(spans, mention.start)]
            blocked = False
            for other in near:
                between = norm[min(other.end, mention.end):max(other.start, mention.start)]
                # Same noun phrase ("the Salesforce REST API", "Oracle HR database") when only modifiers separate them.
                # "the folder on the SFTP server" / "the table in Snowflake" also locate the weak noun inside the system.
                stops = r'to|into|from|onto|and|or|then|via|before|after|with|by' + ('' if mention.start < other.start else '|in|on|of|at')
                if len(between) < 28 and not re.search(rf'[,;.()]|->|\b(?:{stops})\b', between) \
                        and not any(cue[2] in VERB_KINDS for cue in _cues(between)):
                    blocked = True
                    break
            if blocked:
                continue
        kept.append(mention)
    # Merge adjacent repeats of the same system ("Excel workbook", "SAP S/4").
    merged = []
    for mention in kept:
        if merged and merged[-1].system == mention.system and len(norm[merged[-1].end:mention.start].split()) <= 3 \
                and not re.search(r'\b(?:to|into|from|and|then)\b|->|[,;.]', norm[merged[-1].end:mention.start]):
            merged[-1].end = mention.end
            continue
        merged.append(mention)
    mentions = merged
    # RFC/BAPI calls in SAP are one system.
    for mention in mentions:
        if mention.system == 'sap' and any(m.system == 'sap_rfc' and _sentence_of(spans, m.start) is _sentence_of(spans, mention.start) for m in mentions):
            mention.system = 'sap_rfc'
    assign_roles(norm, mentions, spans, errors)
    for mention in mentions:
        mention.detail = {key: _restore_case(value, prose) for key, value in _details(original_lower, mention).items()}
    rules, routes = extract_rules(norm, prose, spans, errors, mentions)
    # Globally negated systems are not used ("actually don't use Kafka").
    negated = {m.system for m in mentions if m.role == 'negated'}
    for mention in mentions:
        if mention.system in negated and mention.role in ('target', 'source'):
            later_negation = any(n.system == mention.system and n.role == 'negated' and n.start > mention.start for n in mentions)
            if later_negation:
                mention.role = 'negated'
    hedged = [m for m in mentions if m.role == 'hedged']
    # Fill a missing role from an unassigned mention, in reading order.
    unassigned = [m for m in mentions if m.role is None]
    roles = {m.role for m in mentions}
    if unassigned and len([m for m in mentions if m.role in ('source', 'target', 'enrichment')]) >= 1:
        # "Integrate Workday with AD: new hires from Workday ..." - the other named system fills the missing side.
        for mention in unassigned:
            source_systems = {m.system for m in mentions if m.role == 'source'}
            target_systems = {m.system for m in mentions if m.role == 'target'}
            if 'source' not in roles and mention.system not in target_systems and (
                    any(m.role == 'target' and m.start > mention.start for m in mentions) or not mention.weak):
                mention.role = 'source'
                roles.add('source')
            elif 'target' not in roles and mention.system not in source_systems and (
                    any(m.role == 'source' and m.start < mention.start for m in mentions) or not mention.weak):
                mention.role = 'target'
                roles.add('target')
    sources = [m for m in mentions if m.role == 'source']
    targets = [m for m in mentions if m.role == 'target']
    # Change data capture of a database is the source, not the database.
    if any(m.system == 'cdc' for m in sources):
        sources = [m for m in sources if m.system != 'jdbc']
    # A workbook dropped in a folder is read by the Excel activity; the folder is only its location.
    if any(m.system == 'excel' for m in sources):
        sources = [m for m in sources if not (m.system == 'file' and any(
            x.system == 'excel' and _sentence_of(spans, x.start) is _sentence_of(spans, m.start) for x in sources))]
    # A named vendor sending webhooks replaces the generic HTTP source.
    if any(m.system != 'http' for m in sources) and any(m.system == 'http' and m.inbound for m in sources):
        vendor_listener = [m for m in sources if m.system in VENDOR_SYSTEMS]
        if vendor_listener:
            sources = [m for m in sources if m.system != 'http']
            for m in vendor_listener:
                m.inbound = True
    for m in sources:
        if m.system in VENDOR_SYSTEMS and re.search(r'\bweb\s*hooks?\b|\bcalls?\s+our\b|\bsends?\s+(?:an?\s+)?[\w ]{0,20}webhook|pushed\s+to\s+us', norm[m.start:m.end + 60] + norm[max(0, m.start - 30):m.start]):
            m.inbound = True
    enrichment = [m for m in mentions if m.role == 'enrichment']
    error_mentions = [m for m in mentions if m.role == 'error']

    def systems(items):
        ordered = []
        for m in items:
            if m.system not in ordered:
                ordered.append(m.system)
        return ordered
    source_ids, target_ids = systems(sources), systems(targets)
    for route in routes:
        if route['destination'] not in target_ids:
            target_ids.append(route['destination'])
    if routes:
        for m in mentions:
            if m.role in (None, 'source') and m.system not in source_ids[:1] and ROUTE_MARK.search(norm[max(0, m.start - 60):m.start]) and m.system not in target_ids:
                target_ids.append(m.system)
    schedules = extract_schedules(norm, spans)
    arrival = None
    arrivals = list(FILE_ARRIVAL.finditer(norm)) + list(re.finditer(
        r'\b(?:files?|documents?|workbooks?|spreadsheets?|reports?|exports?|objects?|csvs?)\s+(?:\w+\s+)?(?:dropped|uploaded|placed|deposited|'
        r'arriving|landing|that\s+(?:arrive|land|appear)|(?:to|into|on|in)\s+our)\b|\b(?:uploads|drops|puts|places|deposits)\s+(?:the\s+|their\s+|its\s+)?'
        r'(?:[\w-]+\s+){0,3}?(?:files?|documents?|workbooks?|reports?|csvs?)\b', norm))
    for match in arrivals:
        if FILE_WORD.search(match[0]) and (any(m.system in FILE_SYSTEMS for m in sources) or not sources):
            arrival = match
            break
    strong_schedules = [item for item in schedules if not item.get('weak')]
    schedules = strong_schedules or ([] if arrival else schedules)
    open_questions, assumptions, missing = [], [], []
    trigger: dict = {'type': 'manual'}
    if schedules:
        first = schedules[0]
        trigger = {'type': 'schedule', 'cron': first.get('cron'), 'intervalSeconds': first.get('intervalSeconds')}
        if len(schedules) > 1:
            trigger['cron'] = trigger['intervalSeconds'] = None
            open_questions.append(_question('schedule', 'The requirement gives more than one schedule. Which one should the flow use?',
                                            [_describe_schedule(item) for item in schedules]))
        elif REALTIME.search(norm):
            trigger['cron'] = trigger['intervalSeconds'] = None
            open_questions.append(_question('schedule', 'The requirement asks for real-time delivery and a schedule. Which should the flow use?',
                                            ['Real time (event-driven)', _describe_schedule(first)]))
        elif first.get('unspecifiedTime'):
            missing.append('The run time of the nightly schedule is not stated. Midnight is assumed.')
    elif arrival:
        trigger = {'type': 'file'}
    elif any((m.system in LISTENER_SYSTEMS or m.system in VENDOR_SYSTEMS) and (m.inbound or m.system in ('soap', 'as2') and
             re.search(r'\b(?:receiv\w*|expos\w*|calls?\s+our|host\w*|listen\w*|incoming|inbound)\b', norm)) for m in sources):
        trigger = {'type': 'listener'}
    elif any(m.system in EVENT_SYSTEMS for m in sources):
        trigger = {'type': 'event'}
    if re.search(r'\bon[- ]demand\b|\bmanually\b|\bad[- ]hoc\b', norm) and trigger['type'] not in ('listener',):
        trigger = {'type': 'manual'}
    unknown = unknown_systems(prose)
    for name in unknown:
        open_questions.append(_question('system', f'“{name}” is not a known system. Which transport or API does it use?',
                                        ['REST API', 'Kafka topic', 'SFTP server', 'Database (JDBC)']))
    if hedged:
        open_questions.append(_question('target', 'The requirement is unsure about ' + ' or '.join(NAMES[m.system] for m in hedged) +
                                        '. Which one should receive the data?', [NAMES[m.system] for m in hedged]))
    single = [m for m in mentions if m.role is None and not m.weak]
    if not source_ids and not target_ids and single:
        name = NAMES[single[0].system]
        open_questions.append(_question('direction', f'Is {name} the source or the destination, and what is on the other side?',
                                        [f'{name} is the source', f'{name} is the destination']))
    if not source_ids and not any(q['id'] == 'direction' for q in open_questions):
        open_questions.append(_question('source', 'Where does the data come from?',
                                        ['Kafka topic', 'REST API (HTTP listener)', 'SFTP folder', 'Database query', 'Timer schedule']))
    if not target_ids and not any(q['id'] in ('direction', 'target') for q in open_questions):
        open_questions.append(_question('target', 'Where should the data be delivered?',
                                        ['Kafka topic', 'REST API', 'Database table', 'SFTP folder', 'S3 bucket']))
    for system in dict.fromkeys(source_ids + target_ids + [m.system for m in enrichment]):
        if system in VENDOR_SYSTEMS:
            assumptions.append(f'{NAMES[system]} has no native MINA connector. AI Build uses its REST API through '
                               f'{"an HTTP listener" if system in source_ids and trigger["type"] == "listener" else "REST API Invoke"}; '
                               'supply the base URL and authentication as environment properties.')
    for correction in corrections:
        assumptions.append(f'Read “{correction["from"]}” as “{correction["to"]}”.')
    retry = extract_retry(norm, spans)
    if retry and retry.get('notOn') and not retry.get('on'):
        assumptions.append('Retries are limited to transient faults (timeouts, connection errors, 429 and 5xx) because the requirement '
                           'excludes ' + ', '.join(retry['notOn']) + '.')
    on_error = extract_on_error(norm, errors)
    error_details = {}
    for span in errors:
        chunk = norm[span.start:span.end]
        if 'deadLetter' not in error_details and (name := re.search(r'\b(?:topic|queue|dlq|subject)\s+["\'`]?([\w.$-]*[\w$])', chunk)):
            if name[1] not in ('and', 'to', 'the', 'with', 'for', 'after', 'afterwards', 'then'):
                error_details['deadLetter'] = name[1]
        if 'email' not in error_details and (address := re.search(r'[\w.+-]+@[\w-]+\.[\w.-]+\w', chunk)):
            error_details['email'] = address[0]
        if 'path' not in error_details and (path := re.search(r'(?<![\w:/])(/[\w.{}$-]+(?:/[\w.{}$-]+)*)', chunk)):
            error_details['path'] = path[1]
    error_details = {key: _restore_case(value, prose) for key, value in error_details.items()}
    operations = extract_operations(norm)
    formats = extract_formats(blank(norm, document_spans))
    if 'edi' in formats and not {'edi_parse', 'edi_render'} & set(operations) and re.search(
            r'\b(?:x12|edifact|edi)\b[^.;]*(?:\bto\s+(?:json|xml)\b|\bconvert)', norm):
        operations.insert(0, 'edi_parse')  # an EDI document that becomes JSON has to be read as EDI first
    mappings = extract_mappings(without_document_clause(norm, document_spans), prose)
    ack = extract_ack(norm)
    flows = count_flows(norm, mentions)
    for m in sources + targets:
        if m.system in ('kafka',) and m.role == 'source' and 'topic' not in m.detail:
            missing.append('Kafka source topic')
        if m.system in ('kafka', 'pubsub') and m.role == 'target' and 'topic' not in m.detail:
            missing.append(f'{NAMES[m.system]} target topic')
        if m.system in ('jms', 'ems', 'amqp', 'sqs') and 'queue' not in m.detail:
            missing.append(f'{NAMES[m.system]} {m.role} queue name')
    if not formats and (source_ids or target_ids):
        assumptions.append('The payload format is not stated. JSON is assumed.')
    if not open_questions and not any(rule for rule in rules) and not mappings:
        pass
    confidence = 1.0
    confidence -= 0.35 * bool(open_questions)
    confidence -= 0.05 * min(4, len(corrections))
    confidence -= 0.1 * bool(missing)
    result = {
        'version': 1,
        'requirement': redact(original),
        'normalizedText': redact(norm),
        'corrections': corrections,
        'sources': [_endpoint(m, 'source') for m in _first_by_system(sources)],
        'destinations': [_endpoint(m, 'target') for m in _first_by_system(targets)],
        'trigger': {key: value for key, value in trigger.items() if value is not None},
        'rules': rules, 'routes': routes, 'retry': retry, 'onError': on_error, 'errorDetails': error_details,
        'enrichment': [_endpoint(m, 'enrichment') for m in _first_by_system(enrichment)],
        'errorChannels': systems(error_mentions),
        'operations': operations, 'mappings': mappings, 'formats': formats, 'ack': ack, 'flows': flows,
        'transformation': transformation,
        'assumptions': list(dict.fromkeys(assumptions)), 'openQuestions': open_questions,
        'missingDetails': list(dict.fromkeys(missing)), 'confidence': round(max(0.05, confidence), 2),
    }
    for route in routes:
        if route['destination'] not in [d['system'] for d in result['destinations']]:
            result['destinations'].append({'system': route['destination'], 'label': NAMES[route['destination']], 'role': 'target',
                                           'kind': SYSTEMS[route['destination']]['kind'], 'details': {}})
    result['trigger'].setdefault('type', 'manual')
    result['trigger']['description'] = describe_trigger(result['trigger'], result['sources'])
    return result


def _restore_case(value, original):
    """Names are read from lowercased text; return them as the user wrote them."""
    if not isinstance(value, str) or not value:
        return value
    found = re.search(rf'(?<![\w.$/-]){re.escape(value)}(?![\w$-])', original, re.I)
    return found[0] if found else value


def _first_by_system(items):
    seen, result = {}, []
    for m in items:
        if m.system in seen:
            for key, value in m.detail.items():
                seen[m.system].detail.setdefault(key, value)
            seen[m.system].inbound |= m.inbound
            continue
        seen[m.system] = m
        result.append(m)
    return result


def _endpoint(m: Mention, role):
    row = SYSTEMS[m.system]
    return {'system': m.system, 'label': row['label'], 'role': role, 'kind': row['kind'],
            **({'inbound': True} if m.inbound else {}), 'details': dict(m.detail), 'evidence': m.text}


def _question(identifier, text, suggestions):
    return {'id': identifier, 'question': text, 'suggestions': suggestions}


def _describe_schedule(item):
    if item.get('intervalSeconds'):
        return f'Every {item["intervalSeconds"]} seconds'
    return describe_cron(item.get('cron') or '')


def describe_cron(cron: str) -> str:
    parts = cron.split()
    if len(parts) != 5:
        return cron or 'Unspecified schedule'
    minute, hour, dom, month, dow = parts
    days = {'*': 'every day', '1-5': 'on weekdays', '0,6': 'on weekends'}.get(
        dow, 'on ' + ', '.join(['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'][int(d)]
                               for d in dow.split(',') if d.isdigit()) if re.fullmatch(r'[\d,]+', dow) else f'day-of-week {dow}')
    suffix = '' if dow == '*' else ' ' + days
    if minute.startswith('*/') and hour == '*':
        return f'Every {minute[2:]} minutes{suffix}'
    if minute == '*' and hour == '*':
        return 'Every minute' + suffix
    if minute.startswith('*/') or minute == '*':
        step = minute[2:] if minute.startswith('*/') else '1'
        return f'Every {step} minute{"s" if step != "1" else ""} during hours {hour}{suffix}'
    if hour == '*' and minute.isdigit():
        return f'Every hour at :{int(minute):02d}{suffix}'
    if hour.startswith('*/'):
        return f'Every {hour[2:]} hours{suffix}'
    if re.fullmatch(r'\d+-\d+', hour) and minute.isdigit():
        return f'Every hour from {hour.replace("-", " to ")} h{suffix}'
    if hour.isdigit() and minute.isdigit():
        when = f'{int(hour):02d}:{int(minute):02d}'
        week = {1: 'first', 8: 'second', 15: 'third', 22: 'fourth'}
        if re.fullmatch(r'\d+-\d+', dom) and dow.isdigit() and int(dom.split('-')[0]) in week:
            name = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'][int(dow)]
            return f'At {when} on the {week[int(dom.split("-")[0])]} {name} of the month'
        if dom.isdigit():
            return f'At {when} on day {dom} of every month'
        return f'At {when} {days}'
    return cron


def describe_trigger(trigger, sources):
    kind = trigger.get('type')
    if kind == 'schedule':
        if trigger.get('intervalSeconds'):
            return f'Runs every {trigger["intervalSeconds"]} seconds'
        return ('Runs on a schedule: ' + describe_cron(trigger['cron']) + f' (cron {trigger["cron"]})') if trigger.get('cron') else 'Runs on a schedule (time to confirm)'
    if kind == 'listener':
        return 'Starts when a request arrives at the hosted endpoint'
    if kind == 'event':
        return 'Starts when ' + (sources[0]['label'] if sources else 'the source') + ' delivers a message or event'
    if kind == 'file':
        return 'Starts when a file arrives'
    return 'Starts manually or when called'
