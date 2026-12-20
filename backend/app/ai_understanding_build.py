"""Turn AI Build's structured understanding into a buildable MINA requirement.

The local builder reads a precise requirement dialect: palette activity labels,
``Source:``/``Target:`` declarations, ``Name: value`` settings, ``Filter when:``
and ``Reject when:`` rules, ``Map field A to B using ...`` lines, publication
retry sentences and broker routes. ``render`` writes that dialect from an
understanding (possibly edited by the user), and ``apply_understanding`` adds
what the dialect cannot express (error notifications, vendor endpoints, the
interpretation itself) to the generated proposal.
"""
from __future__ import annotations

import base64
import json
import re
from typing import Any

from .ai_language import NAMES, OPERATION_ACTIVITIES, SYSTEMS, VENDOR_SYSTEMS, describe_cron

# Source activity used when the system starts the flow (event/listener), and
# the activity that fetches from it when a timer or manual start drives the flow.
STARTERS = {
    'kafka': 'Kafka Receive Message', 'pubsub': 'Pub/Sub Subscriber', 'ems': 'EMS Queue Receiver', 'jms': 'JMS Receive Message',
    'amqp': 'AMQP Receive Message', 'sqs': 'SQS Receive Message', 'cdc': 'PostgreSQL Change Receiver', 'sap': 'IDoc Listener',
    'sap_rfc': 'RFC BAPI Listener', 'soap': 'SOAP Service', 'http': 'HTTP Listener', 's3': 'S3 Event Receiver',
    'file': 'File Poller',
}
FETCHERS = {
    'jdbc': 'JDBC Query', 'snowflake': 'Snowflake Query', 'sftp': 'SFTP Get', 'ftp': 'FTP Get', 'file': 'Read File',
    's3': 'S3 Read Object', 'http': 'REST API Invoke', 'graphql': 'GraphQL Invoke', 'ldap': 'LDAP Search',
    'excel': 'Read Excel Workbook', 'email': 'Receive Email', 'sap_rfc': 'Invoke RFC BAPI in SAP', 'sap': 'IDoc Reader',
    'kafka': 'Kafka Get Messages', 'amqp': 'AMQP Get Message', 'jms': 'Get JMS Queue Message', 'sse': 'Read Server-Sent Events',
    'websocket': 'WebSocket Exchange', 'as2': 'AS2 Receive',
}
# "List the objects in the S3 bucket …": enumerate the location instead of reading one item.
LISTERS = {'s3': 'S3 List Objects', 'sftp': 'SFTP Directory', 'ftp': 'FTP Directory', 'file': 'List Files'}
PUBLISHERS = {
    'kafka': 'Kafka', 'pubsub': 'Pub/Sub', 'ems': 'EMS Queue Sender', 'jms': 'JMS Send Message', 'amqp': 'AMQP Send Message',
    'sqs': 'SQS Send Message', 's3': 'S3 Write Object', 'sftp': 'SFTP Put', 'ftp': 'FTP Put', 'file': 'Write File',
    'http': 'REST API Invoke', 'soap': 'SOAP Request Reply', 'graphql': 'GraphQL Invoke', 'email': 'Send Email',
    'ldap': 'LDAP Modify', 'jdbc': 'JDBC Create', 'snowflake': 'Snowflake Insert', 'sap': 'Post IDoc to SAP',
    'sap_rfc': 'Invoke RFC BAPI in SAP', 'as2': 'AS2 Send', 'excel': 'Write Excel Workbook', 'websocket': 'WebSocket Exchange',
}
OPERATION_LABELS = {
    'aggregate': 'Aggregate Messages', 'split': 'Split Records', 'deduplicate': 'Deduplicate Message',
    'validate_document': 'Validate Document', 'encrypt': 'Encrypt Payload', 'decrypt': 'Decrypt Payload', 'sign': 'Sign Payload',
    'verify_signature': 'Verify Payload Signature', 'jwt_sign': 'Sign JWT', 'jwt_verify': 'Verify JWT', 'mask': 'Mask Sensitive Data',
    'compress': 'Compress Payload', 'decompress': 'Decompress Payload', 'zip': 'Pack ZIP Archive', 'unzip': 'Unpack ZIP Archive',
    'cache': 'Cache Put', 'rate_limit': 'Rate Limit', 'claim_check': 'Claim Check Store', 'resequence': 'Resequence Messages',
    'join': 'Join Records', 'edi_parse': 'Parse and Validate EDI', 'edi_render': 'Render EDI', 'edi_ack': 'Create EDI Acknowledgement',
    'cloudevent': 'Create CloudEvent', 'watermark': 'Read Watermark',
    'webhook_verify': 'Verify Webhook Signature', 'webhook_sign': 'Sign Webhook', 'hash': 'Hash Payload',
    'schedule_window': 'Check Schedule Window', 'template': 'Render Template', 'json_patch': 'JSON Patch',
    'odata': 'OData Query',
}
# Operations that act on the received document come before business rules;
# the rest run after the rules, before publication.
EARLY_OPERATIONS = ('webhook_verify', 'schedule_window', 'decompress', 'unzip', 'decrypt', 'verify_signature', 'jwt_verify',
                    'edi_parse', 'validate_document', 'deduplicate', 'resequence', 'split', 'claim_check', 'watermark')
UNDECLARED_TARGETS = {'GraphQL Invoke', 'Write Excel Workbook'}
BROKER_TARGETS = {'kafka': 'Kafka topic', 'pubsub': 'Pub/Sub topic', 'ems': 'EMS queue', 'jms': 'JMS queue', 'amqp': 'AMQP queue'}
FIRST_RUN = '2026-01-01T00:00:00Z'
TRANSIENT_FAULTS = ['timeouts', 'connection errors', '429', '500', '502', '503', '504']


def _quote(value: Any) -> str:
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(str(value))


def _reference(field: str) -> str:
    path = re.sub(r'[^\w.@-]', '', str(field))
    return '${request.' + path + '}'


def _comparison(field: str, op: str, value: Any) -> str:
    """Return a MINA condition that is true when ``field op value`` holds."""
    ref = _reference(field)
    if op in ('exists', 'not exists'):
        empty = f'({ref} = null or {ref} = "")'
        return f'not {empty}' if op == 'exists' else empty
    if op in ('in', 'not in'):
        values = value if isinstance(value, list) else [value]
        joined = ' or '.join(f'{ref} = {_quote(item)}' for item in values)
        joined = f'({joined})' if len(values) > 1 else joined
        return f'not {joined}' if op == 'not in' else joined
    if op in ('contains', 'not contains'):
        raise ValueError('contains')
    return f'{ref} {op} {_quote(value)}'


def _natural(field: str, op: str, value: Any) -> str:
    """A route condition in the rule-inference grammar ("priority = \"HIGH\""), or '' if it has no such form."""
    name = re.sub(r'[^\w.@-]', '', str(field))
    if not name:
        return ''
    if op in ('=', '!=', '>', '>=', '<', '<='):
        return f'{name} {op} {_quote(value)}'
    if op == 'in':
        values = value if isinstance(value, list) else [value]
        return ' or '.join(f'{name} = {_quote(item)}' for item in values)
    if op == 'not in':
        values = value if isinstance(value, list) else [value]
        return ' and '.join(f'{name} != {_quote(item)}' for item in values)
    return ''


def _describe_rule(rule: dict) -> str:
    verb = 'keep records where' if rule.get('kind', 'filter') == 'filter' else 'reject records unless'
    value = rule.get('value')
    shown = '' if rule['op'] in ('exists', 'not exists') else ' ' + (', '.join(map(str, value)) if isinstance(value, list) else str(value))
    return f'{verb} {rule["field"]} {rule["op"]}{shown}'


def rule_lines(rules: list[dict]) -> tuple[list[str], list[str]]:
    """Render filters (keep conditions) and validations (pass conditions) as drop/reject rules."""
    lines, skipped = [], []
    for rule in rules or []:
        try:
            keep = _comparison(rule['field'], rule['op'], rule.get('value'))
        except ValueError:
            skipped.append(f'{rule["field"]} {rule["op"]} {rule.get("value")}')
            continue
        verb = 'Filter when' if rule.get('kind', 'filter') == 'filter' else 'Reject when'
        lines.append(f'{verb}: not ({keep})')
    return lines, skipped


def retry_sentence(retry: dict | None) -> str:
    if not retry or not retry.get('count'):
        return ''
    count = int(retry['count'])
    seconds = int(retry.get('intervalSeconds') or 5)
    faults = []
    for item in retry.get('on') or []:
        item = str(item).lower()
        if item in ('timeout', 'timeouts'):
            faults.append('timeouts')
        elif item.startswith('connection'):
            faults.append('connection errors')
        elif item == '5xx':
            faults.extend(['500', '502', '503', '504'])
        elif item == '4xx':
            faults.extend(['408', '429'])
        elif re.fullmatch(r'[45]\d\d', item):
            faults.append(item)
    excluded = {str(item).lower() for item in retry.get('notOn') or []}
    if not faults and excluded:
        faults = [fault for fault in TRANSIENT_FAULTS if fault not in excluded and not (
            '5xx' in excluded and fault.startswith('5')) and not ('4xx' in excluded and fault.startswith('4'))]
    faults = [fault for fault in dict.fromkeys(faults) if fault not in excluded][:10]
    sentence = f'Retry publication {count} times every {seconds} seconds'
    if faults:
        sentence += ' only on ' + (', '.join(faults[:-1]) + ' and ' + faults[-1] if len(faults) > 1 else faults[0])
    if retry.get('backoff') in ('exponential', 'fixed'):
        sentence += f' with {retry["backoff"]} backoff'
    return sentence + '.'


def _property_base(system: str) -> str:
    """Property prefix for a system's URL: its name's first word, unless that is only the vendor ("Apache Cassandra")."""
    first = re.sub(r'[^A-Za-z0-9]', '', NAMES.get(system, system).split()[0]).lower()
    if first in ('apache', 'azure', 'amazon', 'aws', 'google', 'microsoft', 'ms', 'sap'):
        return re.sub(r'[^A-Za-z0-9]', '', system).lower()
    return first


def _detail(endpoint: dict, *keys) -> str:
    details = endpoint.get('details') or {}
    return next((str(details[key]) for key in keys if details.get(key)), '')


def _route_destination(endpoint: dict) -> str:
    kind = BROKER_TARGETS.get(endpoint['system'])
    name = _detail(endpoint, 'topic', 'queue')
    return f'{kind} {name}' if kind and name else ''


def _sample_value(name: str, transform: str | None):
    lower = name.lower()
    if transform and transform.startswith('date:') or re.search(r'date|time|_dt$|dt$', lower):
        return '2026-03-14T09:30:00Z'
    if re.search(r'amount|total|price|qty|quantity|count|number$|_no$|no$', lower) and not re.search(r'name|id$', lower):
        return 42
    if lower.endswith('email') or lower == 'email':
        return 'Ada.Lovelace@Example.com'
    return ' sample ' + name.split('.')[-1] + ' '


def _nest(paths: dict[str, Any]) -> dict:
    root: dict = {}
    for path, value in paths.items():
        node = root
        parts = [part for part in path.split('.') if part]
        for part in parts[:-1]:
            node = node.setdefault(part, {})
            if not isinstance(node, dict):
                break
        else:
            node[parts[-1]] = value
    return root


MAPPABLE_FETCHES = {'SFTP Get', 'FTP Get', 'Read File', 'S3 Read Object', 'JDBC Query', 'REST API Invoke'}


def mapping_contracts(mappings: list[dict]) -> tuple[list[dict], dict, list[str]]:
    """Synthesize source and target example documents for the stated field mappings."""
    source, target, lines = {}, {}, []
    for item in mappings or []:
        src, dst, transform = item.get('source'), item.get('target'), item.get('transform') or ''
        if not src or not dst or not re.fullmatch(r'[\w@][\w.@-]*', src) or not re.fullmatch(r'[\w@][\w.@-]*', dst):
            continue
        source[src] = _sample_value(src, transform)
        target[dst] = 'TEXT' if not isinstance(source[src], int) or transform else source[src]
        if transform.startswith('date:'):
            target[dst] = '20260314'
        using = {'uppercase': 'uppercase', 'lowercase': 'lowercase', 'trim': 'trim'}.get(transform, '')
        if transform.startswith('date:'):
            using = 'format date as ' + transform[5:]
        elif transform.startswith('default:'):
            using = 'default to ' + transform[8:]
        elif transform.startswith('constant:'):
            using = 'constant ' + transform[9:]
        lines.append(f'Map field {src} to {dst}' + (f' using {using}' if using else '') + '.')
    if not lines:
        return [], {}, []

    def encoded(name, document):
        return {'name': name, 'content': base64.b64encode(json.dumps(_nest(document), indent=2).encode()).decode()}
    assets = [encoded('ai-source-example.json', source), encoded('ai-target-example.json', target)]
    roles = {'source_schema': 'ai-source-example.json', 'target_schema': 'ai-target-example.json'}
    return assets, roles, lines


def render(understanding: dict) -> dict:
    """Return the buildable requirement, design files and notes for an understanding."""
    u = understanding
    sources, targets = list(u.get('sources') or []), list(u.get('destinations') or [])
    trigger = u.get('trigger') or {'type': 'manual'}
    lines, notes = [], []
    primary = sources[0] if sources else None
    starter_label, fetch = None, None
    lookup = None  # one REST/HTTP lookup: a scheduled fetch or an enrichment call
    if primary:
        system = primary['system']
        vendor = system in VENDOR_SYSTEMS
        inbound = primary.get('inbound') or trigger.get('type') == 'listener'
        if trigger.get('type') == 'listener' and (vendor or system in ('http', 'as2', 'websocket')):
            starter_label = 'HTTP Listener'
            if system == 'as2':
                fetch = 'AS2 Receive'
        elif trigger.get('type') in ('event', 'listener') and system in STARTERS and not vendor:
            starter_label = STARTERS[system]
        elif trigger.get('type') == 'file' and system == 'file':
            starter_label = 'File Poller'
        elif trigger.get('type') == 'file' and system == 's3':
            starter_label = 'S3 Event Receiver'
        else:
            fetch = 'REST API Invoke' if vendor or system in ('gcs', 'azure_blob', 'sns', 'eventhubs', 'kinesis') else FETCHERS.get(system)
            if str((primary.get('details') or {}).get('action') or '').lower() == 'list':
                fetch = LISTERS.get(system, fetch)
            if trigger.get('type') in ('schedule', 'file'):
                starter_label = 'Scheduler'
            elif fetch and trigger.get('type') == 'event' and not (system in STARTERS and not inbound):
                # A stream MINA cannot subscribe to natively is polled.
                starter_label = 'Scheduler'
                trigger = {**trigger, 'type': 'schedule', 'cron': '* * * * *'}
                notes.append(f'{NAMES[system]} has no native subscriber in MINA; the Scheduler polls it every minute.')
            elif system in STARTERS and not inbound and trigger.get('type') == 'event':
                starter_label, fetch = STARTERS[system], None
        if vendor and fetch == 'REST API Invoke':
            notes.append(f'{NAMES[system]} is read through REST API Invoke; set its base URL and credentials as properties.')
        if inbound and vendor:
            notes.append(f'{NAMES[system]} calls the HTTP Listener (webhook); register the listener URL in {NAMES[system]}.')
    if len(sources) > 1 and (u.get('flows') or 1) > 1:
        notes.append(f'The request describes {u["flows"]} flows; this draft builds the first one ({sources[0]["label"]}). '
                     'Build the others from their own requirement.')
        targets = targets[:1]
    if starter_label:
        lines.append(f'Source: {starter_label}.')
    elif fetch is None and not primary:
        notes.append('No source was identified; the flow starts manually.')
    if primary:
        details = primary.get('details') or {}
        system = primary['system']
        if starter_label in ('Kafka Receive Message',) and details.get('topic'):
            lines.append(f'Source topic: "{details["topic"]}".')
        if starter_label == 'Pub/Sub Subscriber':
            if details.get('subscription') or details.get('topic'):
                lines.append(f'Source subscription: "{details.get("subscription") or details.get("topic")}".')
        if starter_label in ('EMS Queue Receiver', 'JMS Receive Message', 'AMQP Receive Message') and details.get('queue'):
            lines.append(f'Source queue: "{details["queue"]}".')
        if starter_label == 'HTTP Listener' and (details.get('path') or details.get('method')):
            lines.append(f'Host {details.get("method", "POST")} {details.get("path", "/api/resource")} with an HTTP Listener.')
        if starter_label == 'Scheduler':
            if trigger.get('cron'):
                lines.append(f'Cron: "{trigger["cron"]}".')
            elif trigger.get('intervalSeconds'):
                seconds = int(trigger['intervalSeconds'])
                # A repeating Scheduler needs a first run; one in the past fires when the deployment starts.
                lines.append(f'First run: "{FIRST_RUN}".')
                lines.append(f'Run every {seconds} seconds.')
                notes.append(f'The Scheduler fires when the deployment starts and then every {seconds} seconds.')
            elif trigger.get('type') == 'file':
                lines.append('Cron: "* * * * *".')
                notes.append(f'{NAMES[system]} has no arrival listener in MINA; the Scheduler polls it every minute.')
        if fetch == 'REST API Invoke':
            lookup = (system, details)
        elif fetch:
            lines.append(f'Then use {fetch}.')
            if details.get('path') and fetch in ('Read File', 'SFTP Get', 'FTP Get', 'List Files'):
                lines.append(f'Source path: "{details["path"]}".')
            if details.get('bucket') and fetch in ('S3 Read Object', 'S3 List Objects'):
                lines.append(f'Source bucket: "{details["bucket"]}".')
    formats = u.get('formats') or []
    parsed = False
    if primary and starter_label and starter_label not in ('Scheduler',) and not fetch:
        if 'xml' in formats or primary['system'] in ('soap',):
            lines.append('Parse XML.')
            parsed = True
        elif 'json' in formats or primary['system'] in ('kafka', 'pubsub', 'http', 'sqs', 'amqp', 'jms', 'ems', 'sap') or (
                primary['system'] in VENDOR_SYSTEMS and not formats):
            lines.append('Parse JSON.')
            parsed = True
    elif fetch in ('SFTP Get', 'FTP Get', 'Read File', 'S3 Read Object') and ('json' in formats or 'xml' in formats):
        lines.append('Parse XML.' if 'xml' in formats and 'json' not in formats else 'Parse JSON.')
        parsed = True
    operations = list(u.get('operations') or [])
    if 'join' in operations:
        # A join needs two record sets wired by hand; the draft keeps the first source only.
        operations.remove('join')
        others = ', '.join(s['label'] for s in sources[1:]) or 'the reference data'
        notes.append(f'Add Join Records in Studio and bind its reference rows to {others}.')
    for item in u.get('enrichment') or []:
        system = item['system']
        if system == 'jdbc' and not any(line.startswith('Then use JDBC Query') for line in lines):
            enrich_lines = ['Then use JDBC Query.']  # a JDBC query is the Enrichment lookup
        elif system == 'jdbc' or system in ('ldap', 'cache'):
            notes.append(f'Add the {NAMES.get(system, system)} lookup in the Enrichment stage in Studio.')
            continue
        elif lookup is None:
            lookup = (system, item.get('details') or {})
            continue
        else:
            notes.append(f'Add the {NAMES.get(system, system)} lookup in the Enrichment stage in Studio.')
            continue
        early_ops = [op for op in operations if op in EARLY_OPERATIONS]
        lines.extend(f'Use {OPERATION_LABELS[op]}.' for op in early_ops)
        operations = [op for op in operations if op not in early_ops]
        lines.extend(enrich_lines)
    if lookup:
        # The lookup URL is an environment property: AI Build never invents endpoints.
        system, details = lookup
        prop = _property_base(system) + 'Url'
        url = details.get('url') or '${properties.' + prop + '}'
        if operations and fetch == 'REST API Invoke':
            notes.append('Add ' + ', '.join(OPERATION_LABELS[op] for op in operations if op in OPERATION_LABELS) +
                         ' after the REST fetch in Studio.')
            operations = []
        lines.extend(f'Use {OPERATION_LABELS[op]}.' for op in operations if op in EARLY_OPERATIONS)
        operations = [op for op in operations if op not in EARLY_OPERATIONS]
        lines.append(f'Enrichment URL: "{url}".')
        lines.append('Enrichment method: GET.')
        if not details.get('url'):
            notes.append(f'Set the {prop} property to the {NAMES.get(system, system)} endpoint '
                         f'{"that returns the records" if fetch else "used for the lookup"}.')
    early = [op for op in operations if op in EARLY_OPERATIONS]
    late = [op for op in operations if op not in EARLY_OPERATIONS and op != 'edi_ack']
    for op in early:
        lines.append(f'Use {OPERATION_LABELS[op]}.')
    rules, skipped = rule_lines(u.get('rules') or [])
    if parsed:
        lines.extend(rules)
    elif rules:
        # Router rules read the received request. A timer start has no request
        # document, so per-record rules belong to the fetched data.
        notes.append('The flow fetches its records on a schedule, so these rules apply to the fetched records and are not '
                     'compiled as Router rules: ' + '; '.join(_describe_rule(rule) for rule in u.get('rules') or []) + '.')
    for rule in skipped:
        notes.append(f'The rule "{rule}" needs a Script or DataCompose condition; add it in Studio.')
    for op in late:
        lines.append(f'Use {OPERATION_LABELS[op]}.')
    if 'edi_ack' in operations:
        lines.append(f'Use {OPERATION_LABELS["edi_ack"]}.')
    routes = u.get('routes') or []
    routed = False
    if routes and len(routes) == 1:
        route = routes[0]
        destination = next((t for t in targets if t['system'] == route['destination']), None)
        others = [t for t in targets if t is not destination]
        first = _route_destination(destination) if destination else ''
        second = _route_destination(others[0]) if others else ''
        condition = _natural(route['field'], route['op'], route.get('value'))
        if first and second and condition:
            lines.append(f'If {condition}, send to {first}, otherwise send to {second}.')
            routed = True
        else:
            notes.append('The routing rule needs a named topic or queue for each branch; the branch is configured in Publication.')
    if not routed:
        for target in targets:
            system = target['system']
            label = 'REST API Invoke' if system in VENDOR_SYSTEMS or system in ('gcs', 'azure_blob', 'sns') else PUBLISHERS.get(system)
            if not label:
                notes.append(f'{NAMES.get(system, system)} has no publication activity; it is left for configuration.')
                continue
            if label in UNDECLARED_TARGETS:
                # Not a publication transport in the staged builder: it runs as the last processing step.
                lines.append(f'Then use {label}.')
            else:
                lines.append(f'Target: {label}.')
            details = target.get('details') or {}
            if system in ('kafka', 'pubsub') and details.get('topic'):
                lines.append(f'Target topic: "{details["topic"]}".')
            if system in ('ems', 'jms') and details.get('queue'):
                lines.append(f'Target queue: "{details["queue"]}".')
            if system == 'amqp' and details.get('queue'):
                lines.append(f'Target queue: "{details["queue"]}".')
            if system == 's3' and details.get('bucket'):
                lines.append(f'Target bucket: "{details["bucket"]}".')
            if system in ('file', 'sftp', 'ftp') and details.get('path'):
                lines.append(f'Target path: "{details["path"]}".')
            if label == 'REST API Invoke' and (details.get('url') or lookup):
                # With a lookup in the flow the delivery call needs its own URL so it stays in Publication.
                prop = _property_base(system) + 'TargetUrl'
                lines.append(f'Target URL: "{details.get("url") or "${properties." + prop + "}"}".')
                if not details.get('url'):
                    notes.append(f'Set the {prop} property to the {NAMES.get(system, system)} endpoint that receives the data.')
            if system in VENDOR_SYSTEMS or system in ('gcs', 'azure_blob', 'sns'):
                notes.append(f'{NAMES[system]} is written through REST API Invoke; set its URL and credentials as properties.')
    sentence = retry_sentence(u.get('retry'))
    if sentence:
        lines.append(sentence)
    if u.get('ack') and starter_label in ('HTTP Listener', 'SOAP Service'):
        status = re.search(r'\b([1-5]\d\d)\b', u.get('requirement') or '')
        lines.append(f'Respond with HTTP {status[1] if status else 200}.')
    assets, roles, mapping_lines = mapping_contracts(u.get('mappings') or [])
    unmapped = [f'{m.get("source")} → {m.get("target")}' for m in u.get('mappings') or []
                if not all(re.fullmatch(r'[\w@][\w.@-]*', str(m.get(k) or '')) for k in ('source', 'target'))]
    if mapping_lines and fetch and fetch not in MAPPABLE_FETCHES:
        # The fetched document has no declared contract; DataCompose maps it after the first run.
        unmapped = [f'{m.get("source")} → {m.get("target")}' for m in u.get('mappings') or []]
        assets, roles, mapping_lines = [], {}, []
    if unmapped:
        notes.append('Map these fields in DataCompose once the source structure is known: ' + ', '.join(unmapped) + '.')
    lines.extend(mapping_lines)
    if not lines:
        lines.append('Transform the source document into the target document.')
    if trigger.get('type') == 'schedule' and trigger.get('cron'):
        notes.append('Schedule: ' + describe_cron(trigger['cron']) + f' (cron {trigger["cron"]}).')
    return {'requirement': '\n'.join(lines), 'designAssets': assets, 'designFileRoles': roles or None, 'notes': notes}


# ---------------------------------------------------------------------------
# After generation

def _activities(project):
    return [activity for task in project.get('tasks', []) for activity in task.get('activities', [])]


def apply_understanding(proposal: dict, understanding: dict, rendered: dict) -> dict:
    """Record the interpretation in the proposal and configure what the dialect cannot express."""
    project = proposal.get('project') or {}
    activities = _activities(project)
    trigger = understanding.get('trigger') or {}
    for activity in activities:
        config = activity.setdefault('config', {})
        if activity.get('type') == 'timer' and trigger.get('cron') and not config.get('cronExpression'):
            config.update(scheduleMode='cron', cronExpression=trigger['cron'])
        if activity.get('type') == 'timer' and trigger.get('intervalSeconds') and not config.get('interval'):
            config.update(repeatEnabled=True, interval=int(trigger['intervalSeconds']), unit='seconds')
    handled = _error_handling(project, understanding)
    proposal['understanding'] = {key: understanding.get(key) for key in (
        'sources', 'destinations', 'trigger', 'rules', 'routes', 'retry', 'onError', 'enrichment', 'operations', 'mappings',
        'formats', 'ack', 'assumptions', 'openQuestions', 'missingDetails', 'confidence')}
    proposal['understanding']['compiledRequirement'] = rendered['requirement']
    decisions = proposal.setdefault('planningDecisions', [])
    for note in rendered.get('notes') or []:
        if note not in decisions:
            decisions.append(note)
    decisions.extend(handled)
    for assumption in understanding.get('assumptions') or []:
        if assumption not in decisions:
            decisions.append(assumption)
    return proposal


def _mock_failure_steps(project, router, added):
    """Generated MYPYUnit cases run every connector behind a mock: mock the new failure steps too."""
    if not added:
        return
    for suite in (project.get('test_suites') or {}).values():
        for case in suite.get('cases') or [] if isinstance(suite, dict) else []:
            mocks = case.get('mocks')
            if not isinstance(mocks, list) or case.get('task') != router.get('id'):
                continue
            present = {(m.get('task'), m.get('activity')) for m in mocks}
            for activity in added:
                if (router['id'], activity['id']) not in present:
                    mocks.append({'task': router['id'], 'activity': activity['id'], 'output': {'accepted': True}})


def _error_handling(project, understanding) -> list[str]:
    """Add the requested failure notifications to the Router's error path."""
    actions = list(understanding.get('onError') or [])
    if not actions:
        return []
    tasks = project.get('tasks', [])
    router = next((task for task in tasks if any(a.get('type') == 'catch' for a in task.get('activities', []))), None)
    if router is None:
        return ['Error handling (' + ', '.join(actions) + ') needs a Catch path; add it in Studio.']
    catch = next(a for a in router['activities'] if a.get('type') == 'catch')
    edges = [edge for edge in router.get('transitions', []) if edge.get('source') == catch['id']]
    if len(edges) != 1:
        return []
    after = edges[0]['target']
    steps = []
    x, y = catch.get('position', {}).get('x', 80), catch.get('position', {}).get('y', 260) + 140
    error_channels = [d for d in understanding.get('errorChannels') or []]
    details = understanding.get('errorDetails') or {}
    fault = '${activities.' + catch['id'] + '.output.message}'
    message = f'concat("Integration failed: ", string({fault}))'
    if 'log' in actions or not any(a in actions for a in ('email', 'alert', 'dead_letter', 'file')):
        steps.append(('Log-Failure', 'log', {'operation': 'write', 'level': 'ERROR', 'includePayload': False,
                                              'inputMappings': {'message': message}}))
    if 'email' in actions:
        steps.append(('Email-Failure', 'basic', {'operation': 'email_send', 'subject': 'MINA integration failure',
                                                  **({'to': details['email']} if details.get('email') else {}),
                                                  'inputMappings': {'body': message}}))
    if 'alert' in actions:
        steps.append(('Alert-Failure', 'rest', {'operation': 'invoke', 'method': 'POST', 'url': '${properties.alertWebhookUrl}',
                                                 'inputMappings': {'body': message}}))
    if 'dead_letter' in actions:
        endpoints = [*(understanding.get('destinations') or []), *(understanding.get('sources') or [])]
        broker = next((s for s in error_channels if s in BROKER_TARGETS), None) or next(
            (e['system'] for e in endpoints if e['system'] in BROKER_TARGETS), None)
        kind = {'kafka': ('kafka', 'publish', 'topic'), 'pubsub': ('pubsub', 'publish', 'topic'), 'ems': ('ems', 'send', 'queue'),
                'jms': ('jms', 'send_message', 'destination'), 'amqp': ('amqp', 'send', 'queueName')}.get(broker or '')
        name = details.get('deadLetter') or ''
        if kind:
            config = {'operation': kind[1], 'inputMappings': {'message': '${last}'}}
            if name:
                config[kind[2]] = name
            steps.append(('Dead-Letter', kind[0], config))
        else:
            steps.append(('Dead-Letter', 'file', {'operation': 'write', 'path': details.get('path') or 'dead-letter/failed-message.json',
                                                   'inputMappings': {'content': f'string({fault})'}}))
    if 'file' in actions:
        steps.append(('Write-Failure', 'file', {'operation': 'write', 'path': details.get('path') or 'failed/failed-message.json',
                                                 'inputMappings': {'content': f'string({fault})'}}))
    existing = {a['id'] for a in router['activities']}
    added = []
    previous = catch['id']
    edges[0]['target'] = None
    first_edge = edges[0]
    for index, (identifier, kind, config) in enumerate(steps):
        while identifier in existing:
            identifier += '-1'
        existing.add(identifier)
        added.append(identifier)
        router['activities'].append({'id': identifier, 'name': identifier, 'type': kind, 'config': config,
                                     'position': {'x': x + index * 190, 'y': y}})
        if first_edge['target'] is None:
            first_edge['target'] = identifier
        else:
            router['transitions'].append({'id': f'ai-error-{identifier}', 'source': previous, 'target': identifier,
                                          'type': 'success', 'label': 'success', 'condition': ''})
        previous = identifier
    router['transitions'].append({'id': f'ai-error-{previous}-done', 'source': previous, 'target': after,
                                  'type': 'success', 'label': 'success', 'condition': ''})
    _mock_failure_steps(project, router, [a for a in router['activities'] if a['id'] in added and a['type'] != 'log'])
    return ['On failure the Router runs ' + ', '.join(step[0].replace('-', ' ') for step in steps) +
            ' before rethrowing the fault. Configure the email, alert and dead-letter connections before deployment.']
