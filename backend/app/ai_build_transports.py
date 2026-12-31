"""Resolve plain-English transport roles against executable Studio activities."""
from __future__ import annotations

import re

from .ai_activity_catalog import HTTP_ENTRIES, PALETTE, publication_operation
from .models import CONTINUOUS_EVENT_OPERATIONS


def starter_operation(pair):
    kind, operation = pair
    return pair in HTTP_ENTRIES or operation in CONTINUOUS_EVENT_OPERATIONS.get(kind, ())


ADDITIONAL_PUBLICATION_REQUESTS = {('http', 'websocket_exchange'), ('soap', 'request_reply'), ('sap', 'invoke_rfc_bapi')}
OUTBOUND_REQUESTS = {('http', 'request'), ('rest', 'invoke')} | ADDITIONAL_PUBLICATION_REQUESTS
SOURCE_PLACEHOLDER = ('start', 'start', 'Configure Source Transport')
TARGET_PLACEHOLDER = ('basic', 'empty', 'Configure Target Transport')

# Defaults resolve a protocol name alone. Specific palette labels and receiver
# variants take precedence. There is no default for a role the runtime lacks.
PROTOCOLS = (
    (r'(?:apache\s+)?kafka', ('kafka', 'receive'), ('kafka', 'publish')),
    (r'(?:(?:gcp|google(?:\s+cloud)?|cloud)\s+)?pub\s*[/ -]?\s*sub', ('pubsub', 'subscribe'), ('pubsub', 'publish')),
    (r'ems\s+topic', ('ems', 'topic_subscriber'), ('ems', 'publish')),
    (r'ems(?:\s+queue)?', ('ems', 'queue_receiver'), ('ems', 'queue_sender')),
    (r'jms(?:\s+queue|\s+topic)?', ('jms', 'receive_message'), ('jms', 'send_message')),
    (r'(?:rabbit\s*mq|amqp)', ('amqp', 'receive'), ('amqp', 'send')),
    (r'(?:sap\s+)?rfc(?:\s*[/ -]\s*|\s+)bapi', ('sap', 'rfc_bapi_listener'), ('sap', 'invoke_rfc_bapi')),
    (r'(?:sap\s+)?idoc|sap', ('sap', 'idoc_listener'), ('sap', 'post_idoc')),
    (r'(?:(?:amazon|aws)\s+)?sqs', ('basic', 'sqs_receive'), ('basic', 'sqs_send')),
    (r'(?:(?:amazon|aws)\s+)?s3', ('basic', 's3_event'), ('basic', 's3_put')),
    (r'(?:hl7(?:\s+v?2)?(?:\s*(?:over|/|via)?\s*mllp)?|mllp)', ('basic', 'mllp_receive'), ('basic', 'mllp_send')),
    (r'(?:postgres(?:ql)?\s+(?:cdc|change(?:s|\s+data\s+capture))|change\s+data\s+capture|cdc)', ('basic', 'cdc_receive'), None),
    (r'(?:timer|scheduler|schedule|cron)', ('timer', 'schedule'), None),
    (r'(?:file\s+system|filesystem|(?:incoming\s+|new\s+)?files?|(?:local\s+)?(?:folder|directory))', ('file', 'poll'), ('file', 'write')),
    (r'sftp', None, ('sftp', 'put')),
    (r'ftp', None, ('ftp', 'put')),
    (r'as2', None, ('basic', 'as2_send')),
    (r'(?:jdbc|postgres(?:ql)?|oracle|sql\s+server|database)', None, ('jdbc', 'insert')),
    (r'snowflake', None, ('snowflake', 'insert')),
    (r'websocket', None, ('http', 'websocket_exchange')),
    (r'soap(?:\s+(?:service|api))?', ('soap', 'service'), ('soap', 'request_reply')),
    (r'rest(?:\s+api)?', ('rest', 'receiver'), ('rest', 'invoke')),
    (r'https?(?:\s+listener)?', ('http_listener', 'listen'), ('http', 'request')),
)
LABELS = {(row['type'], row['operation']): row['label'] for row in PALETTE}
# Keep the generated operations accepted by existing projects and connectors.
LABELS.update({('kafka', 'publish'): 'Kafka Publish Message', ('ems', 'queue_sender'): 'EMS Queue Sender',
               ('kafka', 'receive'): 'Kafka Receive Message', ('jms', 'receive_message'): 'JMS Queue Receiver'})
NEGATED = re.compile(r"\b(?:do not|don't|never|without)\s+(?:(?:use|add|run)\s+)?(?:an?\s+)?$", re.I)
ARTICLE = r'(?:(?:an?|the)\s+)?'
PAYLOAD_NOUN = r'(?:json|xml|data|messages?|events?|records?|requests?|notifications?|payloads?|documents?|results?|outputs?|rows?|orders?|invoices?|transactions?|it|them)'
SOURCE_VERB = (rf'(?:consum(?:e|ed|ing)|receiv(?:e|ed|ing)|read(?:ing)?|subscrib(?:e|ed|ing)|ingest|pull|pick up|fetch)'
               rf'(?:\s+(?:[\w-]+\s+){{0,2}}{PAYLOAD_NOUN})?'
               r'\s+(?:from|to|via)|listen\s+for\s+(?:messages?|events?|requests?)\s+(?:from|on|via)'
               r'|(?:listen|watch|poll)\s+(?:on|for|in)|watch|poll|host|expose|trigger(?:ed)?\s+(?:from|on|by)')
TARGET_VERB = (r'(?:publish(?:ed|ing)?|sen(?:d(?:ing)?|t)|post|forward|deliver|write|upload|insert|push|route|relay|emit)'
               rf'(?:\s+(?:the\s+)?(?:(?:mapped|transformed|validated|processed|enriched|resulting|json|xml)\s+){{0,2}}{PAYLOAD_NOUN})?'
               r'\s+(?:to|into|via|onto)|invoke|call')


_BROKER_NAME = (r'\s*(?:(?:name|id)\b\s*)?(?:(?:which|that)\s+)?'
                r'(?:(?:is|named|called)\b\s*)?[:=]?\s*'
                r'(?:"([^"\r\n]+)"|[\x27\x60]([^\x27\x60\r\n]+)[\x27\x60]|([\w][\w./-]*))')


def broker_name(text, prefix):
    for match in re.finditer(r'\b(?:' + prefix + r')\b' + _BROKER_NAME, text, re.I):
        if NEGATED.search(text[max(0, match.start()-40):match.start()]):
            continue
        quoted, other, bare = match.groups()[-3:]
        if quoted or other:
            return quoted or other
        value = bare.rstrip('.')
        if value.lower() not in {'and','then','for','with','using','to','from','as','on','in','named','called',
                                 'name','which','that','is','the','a','or','of','id','subscription','topic','connected','should','must','will','for'}:
            return value
    return ''


def broker_instructions(text):
    # Infer a broker only from an explicit protocol segment of a qualified topic.
    def qualify(match):
        name = broker_name(match[0], r'topic')
        protocol = re.search(r'(?:^|[._-])(pubsub|kafka)(?:[._-]|$)', name, re.I)
        if not protocol:
            return match[0]
        return match['cue'] + protocol[1] + ' ' + match['topic']
    text = re.sub(r'(?P<cue>\b(?:from|source)\s+(?:the\s+)?)(?P<topic>topic\b' + _BROKER_NAME + ')',
                  qualify, text, flags=re.I)
    return re.sub(r'\buse\s+(?:the\s+)?(?=(?:kafka|(?:gcp\s+)?pub\s*[/ -]?\s*sub)\s+topic\b'
                  r'(?![^,;\n]*\b(?:to receive|to read|as source|as the source|to consume)\b)\s+(?:name\b|which\s+is\b|called\b|named\b))', 'publish to ', text, flags=re.I)


def subscriber_topic(text):
    return broker_name(text, r'(?:from|on|source|subscribe to)\s+(?:the\s+)?(?:(?:gcp|google(?: cloud)?)\s+)?pub\s*[/ -]?\s*sub\s+topic')


def named_destination(text, kind, direction):
    """Read broker-qualified names without confusing input and output on the same broker."""
    protocol = {
        'kafka': r'(?:apache\s+)?kafka\s+topic',
        'pubsub': r'(?:(?:gcp|google(?:\s+cloud)?)\s+)?pub\s*[/ -]?\s*sub\s+' + ('subscription' if direction == 'source' else 'topic'),
        'ems': r'ems\s+(?:queue|topic)', 'jms': r'jms\s+(?:queue|topic)',
        'amqp': r'(?:rabbit\s*mq|amqp)\s+queue',
    }.get(kind)
    if not protocol:
        return ''
    cue = r'from|on|consume|receive|listen to|source' if direction == 'source' else r'to|into|onto|target'
    return broker_name(text, rf'(?:{cue})\s+(?:an?\s+|the\s+)?{protocol}')


def _choices(direction):
    is_source = direction == 'source'
    pairs = [pair for pair in LABELS if (starter_operation(pair) if is_source else
             publication_operation(pair) or pair in OUTBOUND_REQUESTS)]
    phrases = [(re.escape(LABELS[pair]).replace(r'\ ', r'[ -]+'), pair) for pair in
               sorted(pairs, key=lambda pair: len(LABELS[pair]), reverse=True)]
    # Include the exact Studio labels even when the generated label differs.
    phrases = [(re.escape(row['label']).replace(r'\ ', r'[ -]+'), (row['type'], row['operation']))
               for row in sorted(PALETTE, key=lambda row: len(row['label']), reverse=True)
               if (row['type'], row['operation']) in pairs] + phrases
    if is_source:
        phrases.insert(0, (r'(?:sap\s+)?rfc\s*[/ -]\s*bapi\s+(?:listener|receiver)', ('sap', 'rfc_bapi_listener')))
    phrases.extend((name, source if is_source else target) for name, source, target in PROTOCOLS)
    return [(re.compile(rf'(?:{phrase})(?![\w/-])', re.I), pair) for phrase, pair in phrases]


CHOICES = {direction: _choices(direction) for direction in ('source', 'target')}


def _resolve(direction, value, *, explicit, cue):
    value = value.strip().strip('"`“”')
    value = re.sub(r'^(?:an?|the)\s+', '', value, flags=re.I)
    if direction == 'source' and re.match(r'(?:host|expose|listen)\b', cue, re.I):
        qualified = re.search(r'\s+(?:using|over|via)\s+' + ARTICLE + r'(?P<protocol>.+)', value, re.I)
        if qualified and (re.match(r'(?:api|endpoint|service|listener|(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+/)\b', value, re.I)
                          or value.split()[0].upper() in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS')):
            value = qualified['protocol']
    for pattern, pair in CHOICES[direction]:
        match = pattern.match(value)
        if not match:
            continue
        if direction == 'source' and not explicit:
            if pair in HTTP_ENTRIES and re.match(r'(?:read|receiv|consum)', cue, re.I):
                return None, ''
            if pair == ('file', 'poll') and re.match(r'read', cue, re.I):
                return None, ''
            if pair is None and re.match(r'read', cue, re.I):
                return None, ''
        return (*pair, LABELS[pair]) if pair else None, match[0]
    name = re.split(r'\s+(?:and|then|using|with|for|from|on|at|to|as)\b|[;,\r\n]', value, maxsplit=1, flags=re.I)[0]
    name = name.strip(' "`“”.')
    if not re.fullmatch(r'[\w][\w ./+-]{0,79}', name) or re.match(
            r'(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+/|https?://|(?:\d+\s+)?(?:seconds?|minutes?|hours?)\b', name, re.I):
        return None, ''
    has_protocol_name = re.search(r'[A-Z]|\b(?:protocol|bus|broker|service)\b', name)
    if explicit or re.match(r'(?:host|expose|listen|trigger|subscrib|publish|deliver|consum|receiv|sen)', cue, re.I) or has_protocol_name:
        if name.casefold() not in {'api', 'endpoint', 'a file', 'file', 'input', 'output', 'response', 'sender', 'main',
                                   'subtask', 'messages', 'events', 'validation', 'enrichment', 'transformation',
                                   'caller', 'client', 'upstream', 'downstream', 'source', 'target'}:
            return None, name
    return None, ''


def transport_intent(text):
    """Return source and publication operations, plus unresolved role names."""
    resolved, unresolved = {}, {}
    for direction, roles, verbs in (
        ('source', r'source|starter|trigger|inbound', SOURCE_VERB),
        ('target', r'target|destination|publication|outbound', TARGET_VERB),
    ):
        declaration = rf'(?:{roles})(?:\s+(?:protocol|transport|activity|type))?\s*(?:[:=]|\bis\b)'
        purpose = r'receive|consume|subscribe|listen|trigger|host' if direction == 'source' else r'publish|send|deliver|write|upload'
        patterns = (
            (True, rf'\b(?P<cue>{declaration})[ \t]*(?P<value>[^\r\n;,]+)'),
            (True, rf'(?<![\w/])(?P<value>[\w][\w /+-]{{0,79}}?)\s+as\s+{ARTICLE}(?P<cue>{roles})\b'),
            (False, rf'\buse\s+(?P<value>[^.;,\r\n]{{1,80}}?)\s+to\s+(?P<cue>{purpose})\b'),
            (False, rf'\b(?P<cue>{verbs})[ \t]+(?P<value>[^\r\n;,]+)'),
        )
        explicit, inferred, missing = {}, {}, {}
        for declared, pattern in patterns:
            for match in re.finditer(pattern, text, re.I):
                offset = match.start()
                if NEGATED.search(text[max(0, offset - 40):offset]):
                    continue
                value = re.split(r'\.\s+|\s+and\s+(?=(?:use\s+)?[\w /+-]+\s+as\b)', match['value'], maxsplit=1, flags=re.I)[0]
                if declared and re.fullmatch(roles, match['cue'], re.I):
                    value = re.split(r'\s+(?:and|then)\s+', value, flags=re.I)[-1]
                    value = re.sub(r'^(?:use|configure|set)\s+', '', value, flags=re.I)
                pair, name = _resolve(direction, value, explicit=declared, cue=match['cue'])
                if pair:
                    (explicit if declared else inferred).setdefault(pair, offset)
                elif name:
                    missing.setdefault(declared, name)
        resolved[direction] = explicit or ({} if True in missing else inferred)
        if not resolved[direction] and missing:
            unresolved[direction] = missing.get(True, missing.get(False))
    if not resolved['source'] and 'source' not in unresolved:
        for pattern, pair in (
            (r'\b(?:run|start|trigger)\s+(?:the\s+\w+\s+)?(?:every|on\s+a\s+schedule)\b', ('timer', 'schedule')),
            (r'\b(?:when|whenever)\s+(?:a\s+|new\s+)?files?\s+(?:arrive|appear|is\s+(?:created|added))\b', ('file', 'poll')),
        ):
            match = re.search(pattern, text, re.I)
            if match:
                resolved['source'][(*pair, LABELS[pair])] = match.start()
                break
    return resolved['source'], resolved['target'], unresolved
