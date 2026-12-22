"""Autonomy features for the AI developer (``ai_developer.py``).

* Assumption ledger: when the requirement leaves a setting open, choose a safe,
  documented default (a value stated elsewhere in the requirement, a derived
  value, or an environment property placeholder), record it with a confidence
  and continue. Overrides supplied by the user replace the default on the next
  run. Nothing here invents credentials or endpoints: unknown endpoints become
  ``${properties.…}`` references with empty values.
* Build recovery: equivalent ways to ask AI Build for a design when the first
  attempt is rejected.
* Repair pattern library: an explanation for every repair the loop applies.
* Production hardening: retries with backoff for transient faults, correlation
  logging, and per-environment connection properties with password properties
  for secrets. Every step can be switched off and each change is reported.
* Edge-case contract tests: synthetic inputs (empty, nulls, long text, Unicode,
  decimals) derived from the generated accepted case, kept as a MYPYUnit suite.
* Quality scorecard and the "ready to deploy" gate.
* Delivery package: mpackage, Python engine export, runbook, test report.

Must stay valid on Python 3.11 (the installer's interpreter).
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from copy import deepcopy

from .ai_activity_catalog import CONNECTION_GAP, REPLY_GAP, TRANSPORT_GAP, setup_gaps
from .retry_policy import outbound_activity

HIGH, MEDIUM, LOW = 'high', 'medium', 'low'
HARDENING_STEPS = {
    'retries': 'Retry transient faults with exponential backoff on outbound activities',
    'correlationLogging': 'Log each transaction id and every fault reaching a Catch',
    'connectionProperties': 'Connection settings as per-environment properties; secrets as password properties',
}
EDGE_SUITE = 'AI Edge cases'
MAX_OVERRIDE = 2000


def _camel(*parts: str) -> str:
    words = [w for part in parts for w in re.split(r'[^A-Za-z0-9]+', str(part)) if w]
    if not words:
        return 'aiSetting'
    text = words[0].lower() + ''.join(w[:1].upper() + w[1:] for w in words[1:])
    return ('p' + text if text[0].isdigit() else text)[:80]


# ---------------------------------------------------------------------------
# Assumption ledger


class Ledger:
    """Every decision the developer made on the user's behalf."""

    def __init__(self, overrides: dict | None = None):
        self.entries: list[dict] = []
        self.overrides = {str(k)[:200]: str(v).strip()[:MAX_OVERRIDE] for k, v in (overrides or {}).items()
                          if isinstance(v, (str, int, float)) and str(v).strip()}
        self.used_overrides: set[str] = set()

    def override(self, ident: str) -> str | None:
        value = self.overrides.get(ident)
        if value is not None:
            self.used_overrides.add(ident)
        return value

    def record(self, ident, topic, statement, *, value=None, confidence=MEDIUM, source='default',
               task=None, activity=None, field=None, overridable=True, impact=''):
        entry = {'id': ident, 'topic': topic, 'statement': statement, 'value': value, 'confidence': confidence,
                 'source': source, 'task': task, 'activity': activity, 'field': field,
                 'overridable': overridable, 'impact': impact}
        if ident in self.overrides:
            entry.update(confidence=HIGH, source='override', value=self.overrides[ident])
            self.used_overrides.add(ident)
        self.entries = [e for e in self.entries if e['id'] != ident] + [entry]
        return entry

    def public(self):
        order = {LOW: 0, MEDIUM: 1, HIGH: 2}
        return sorted(self.entries, key=lambda e: (order.get(e['confidence'], 3), e['topic'], e['id']))

    def open(self):
        return [e for e in self.entries if e['confidence'] == LOW and e['source'] != 'override']

    def summary(self):
        counts = {HIGH: 0, MEDIUM: 0, LOW: 0}
        for entry in self.entries:
            counts[entry['confidence']] = counts.get(entry['confidence'], 0) + 1
        return {'total': len(self.entries), **counts, 'open': len(self.open()),
                'overridden': sum(e['source'] == 'override' for e in self.entries),
                'unusedOverrides': sorted(set(self.overrides) - self.used_overrides)}


def plan_assumptions(ledger: Ledger, assumptions: list, requirement: str = '') -> None:
    """Record the plan's stated assumptions in the ledger with a confidence."""
    replies = bool(re.search(r'\b(?:send (?:a |the )?response|respond|reply|return (?:it|the|a))\b', requirement, re.I))
    for text in assumptions:
        if not isinstance(text, str):
            continue
        lowered = text.lower()
        if 'payload format' in lowered:
            ident, topic, confidence = 'plan:format', 'Payload format', MEDIUM
        elif 'retry policy' in lowered:
            ident, topic, confidence = 'plan:retry', 'Retry policy', HIGH
        elif 'credentials' in lowered or 'connection settings' in lowered:
            ident, topic, confidence = 'plan:credentials', 'Credentials', HIGH
        elif 'no event source' in lowered:
            ident, topic, confidence = 'plan:source', 'Source', MEDIUM
        elif 'no destination' in lowered:
            # A request/reply flow answers its caller; only a one-way flow without a target is a real gap.
            ident, topic, confidence = 'plan:target', 'Destination', MEDIUM if replies else LOW
        elif 'no native mina connector' in lowered or 'rest api' in lowered:
            ident, topic, confidence = 'plan:' + _camel(text[:40]), 'Connector', MEDIUM
        else:
            ident, topic, confidence = 'plan:' + _camel(text[:40]), 'Plan', MEDIUM
        ledger.record(ident, topic, text, confidence=confidence, source='plan', overridable=False)


# ---------------------------------------------------------------------------
# Structural defaults for vague requirements

_ENDPOINT_WORDS = r'(?:the |our |a |an |their )?([A-Za-z][\w-]*(?: [A-Za-z][\w-]*){0,3})'
_STOP = re.compile(r'\b(whenever|when|every|each|daily|nightly|hourly|weekly|on|at|if|and|so|but|with|for)\b.*$', re.I)
_ENTITY = re.compile(r'\b(?:sync|send|move|copy|push|transfer|keep|forward|deliver|load|export|import|publish|pull|get)\s+'
                     r'(?:all |the |our |any |new |every )*([a-z][\w-]*(?: [a-z][\w-]*)?)', re.I)
STRUCTURE_QUESTIONS = ('source', 'target')


def _phrase(match):
    text = _STOP.sub('', match.strip(' .,;')).strip()
    text = re.sub(r'^(?:the|our|a|an|their)\s+', '', text, flags=re.I)
    return text[:60]


def endpoint_phrases(requirement: str) -> dict:
    """Name the unknown source and destination the requirement mentions, if any."""
    text = ' ' + re.sub(r'\s+', ' ', requirement) + ' '
    found = {}
    between = re.search(r'\bbetween ' + _ENDPOINT_WORDS + r' and ' + _ENDPOINT_WORDS + r'(?=[ .,;])', text, re.I)
    if between:
        found['source'], found['target'] = _phrase(between[1]), _phrase(between[2])
    source = re.search(r'\bfrom ' + _ENDPOINT_WORDS + r'(?=[ .,;])', text, re.I)
    if source and 'source' not in found:
        found['source'] = _phrase(source[1])
    target = re.search(r'\b(?:over )?(?:to|into|onto) ' + _ENDPOINT_WORDS + r'(?=[ .,;])', text, re.I)
    if target and 'target' not in found:
        found['target'] = _phrase(target[1])
    entity = _ENTITY.search(text)
    if entity:
        noun = re.sub(r'\b(?:over|to|from|into|between|in|the)\b.*$', '', entity[1], flags=re.I).strip()
        if noun and noun.lower() not in ('it', 'them', 'data', 'everything', 'stuff'):
            found['entity'] = noun[:40]
        elif noun:
            found['entity'] = 'records'
    return {k: v for k, v in found.items() if v}


def structural_defaults(requirement: str, understood: dict, ledger: Ledger) -> dict | None:
    """Fill a missing source or destination with a safe, documented default.

    Returns an understanding to build from, or None when the requirement names
    nothing at all (the question then stays blocking). Defaults never contact a
    system: an unknown destination is a REST call whose URL is an empty
    environment property, and an unknown source is an HTTP Listener that the
    other system calls, or a scheduled REST fetch from a property URL.
    """
    open_ids = {q.get('id') for q in understood.get('openQuestions') or []}
    if not open_ids or not open_ids <= set(STRUCTURE_QUESTIONS):
        return None
    phrases = endpoint_phrases(requirement)
    vague = re.compile(r'^(?:somewhere|anywhere|elsewhere|there|it|them|wherever|some place|someplace)\b', re.I)
    for role in STRUCTURE_QUESTIONS:
        if phrases.get(role) and vague.match(phrases[role]):
            phrases.pop(role)
    # A destination must at least be named: delivering to an unnamed place is a real ambiguity.
    if 'target' in open_ids and not phrases.get('target'):
        return None
    if not (phrases.get('source') or phrases.get('target')):
        return None
    entity = phrases.get('entity') or 'records'
    slug = re.sub(r'[^a-z0-9]+', '-', entity.lower()).strip('-') or 'records'
    trigger = dict(understood.get('trigger') or {'type': 'manual'})
    result = deepcopy(understood)
    if 'source' in open_ids:
        named = phrases.get('source')
        named_text = ('“' + named + '”') if named else ''
        if trigger.get('type') == 'schedule':
            prop = _camel(named or entity, 'source', 'url')
            result['sources'] = [{'system': 'http', 'details': {'url': '${properties.' + prop + '}', 'method': 'GET'}}]
            statement = (f'The source {named_text} is read on the schedule with REST API Invoke (GET) from the URL in '
                         f'property {prop}.').replace('  ', ' ')
            value = 'REST API GET ${properties.' + prop + '} on the schedule'
        else:
            result['sources'] = [{'system': 'http', 'inbound': True, 'details': {'path': '/' + slug, 'method': 'POST'}}]
            trigger = {'type': 'listener'}
            sender = (named_text + ' sends') if named else 'Callers send'
            statement = f'{sender} the {entity} to an HTTP Listener at POST /{slug}; the flow runs when a request arrives.'
            value = 'HTTP Listener POST /' + slug
        ledger.record('structure:source', 'Source', statement, value=value, confidence=LOW, source='default',
                      impact='Changes the starter activity and its connection.')
    if 'target' in open_ids:
        named = phrases.get('target')
        prop = _camel(named or entity, 'target', 'url')
        result['destinations'] = [{'system': 'http', 'details': {'url': '${properties.' + prop + '}', 'method': 'POST'}}]
        who = ('“' + named + '”') if named else 'The destination'
        ledger.record('structure:target', 'Destination',
                      f'{who} is called with REST API Invoke (POST) at the URL in property {prop}. Set it per environment.',
                      value='REST API POST ${properties.' + prop + '}', confidence=LOW, source='default',
                      impact='Changes the publication activity and its connection.')
    result['trigger'] = trigger
    result['openQuestions'] = []
    result['assumptions'] = list(result.get('assumptions') or [])
    return result


def structure_override_text(overrides: dict) -> str:
    """Overrides for the source/destination become requirement sentences for a replay."""
    lines = []
    source, target = overrides.get('structure:source'), overrides.get('structure:target')
    if isinstance(source, str) and source.strip():
        lines.append(f'Receive the data from {source.strip().rstrip(".")}.')
    if isinstance(target, str) and target.strip():
        lines.append(f'Send it to {target.strip().rstrip(".")}.')
    return ' '.join(lines)


# ---------------------------------------------------------------------------
# Field defaults


def _properties_root(project: dict) -> dict:
    properties = project.get('properties')
    if not isinstance(properties, dict) or not properties:
        from .models import default_environment_properties
        properties = {name: [row.model_dump() for row in default_environment_properties()]
                      for name in ('local', 'dev', 'qa', 'pre', 'production')}
        project['properties'] = properties
    return properties


def ensure_property(project: dict, key: str, *, data_type='string', value='') -> str:
    """Add an environment property to every environment (value empty unless stated). Return its reference."""
    for rows in _properties_root(project).values():
        if not isinstance(rows, list):
            continue
        existing = [r for r in rows if isinstance(r, dict) and r.get('key') == key]
        if not existing:
            rows.append({'key': key, 'value': value, 'data_type': data_type})
        elif data_type == 'password':
            # A secret is always a password property, even when the open project had the key as plain text.
            for row in existing:
                row['data_type'] = 'password'
    return '${properties.' + key + '}'


def property_rows(project: dict, keys) -> list[dict]:
    rows = {}
    for env, values in (project.get('properties') or {}).items():
        for row in values or []:
            if isinstance(row, dict) and row.get('key') in keys:
                rows.setdefault(row['key'], {'key': row['key'], 'dataType': row.get('data_type', 'string'),
                                             'environments': []})['environments'].append(env)
    return sorted(rows.values(), key=lambda r: r['key'])


_TABLE = re.compile(r'\btable\s+([A-Za-z_][\w$]*(?:\.[A-Za-z_][\w$]*){0,2})', re.I)
_PATH = re.compile(r'(?<![\w:/])(/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.{}-]+)*/?)')
_EMAIL = re.compile(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b')


def _tables(text):
    return [m[1].rstrip('.') for m in _TABLE.finditer(text)]


def _paths(text):
    # Ignore URL paths and HTTP Listener paths ("POST /orders").
    clean = re.sub(r'https?://\S+', ' ', text)
    clean = re.sub(r'\b(?:GET|POST|PUT|PATCH|DELETE)\s+/\S+', ' ', clean)
    return [p.rstrip('.') for p in _PATH.findall(clean) if len(p.rstrip('.')) > 1]


def _role_value(values, text, role):
    """Pick the value nearest a 'from' (source) or 'to/into' (target) cue."""
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    for value in values:
        before = text[:text.find(value)].lower()[-60:]
        cue_to = max(before.rfind(' to '), before.rfind(' into '), before.rfind(' in the '))
        cue_from = max(before.rfind(' from '), before.rfind(' read '), before.rfind(' poll '))
        if role == 'target' and cue_to > cue_from:
            return value
        if role == 'source' and cue_from > cue_to:
            return value
    return values[-1] if role == 'target' else values[0]


def _format(text):
    for name in ('csv', 'xml', 'json'):
        if re.search(r'\b' + name + r'\b', text, re.I):
            return name
    return 'json'


READ_OPERATIONS = ('query', 'get', 'read', 'receive', 's3_get', 'sqs_receive', 's3_event', 'list', 'subscribe')


def default_for_field(requirement: str, project: dict, task: dict, activity: dict, field: str) -> dict | None:
    """A safe value for an unset required field: {'value', 'confidence', 'source', 'statement'} or None."""
    cfg = activity.get('config') or {}
    kind, operation = activity['type'], cfg.get('operation', '')
    text = re.sub(r'\s+', ' ', requirement)
    role = 'source' if operation in READ_OPERATIONS else 'target'
    label = f'{task["name"]} / {activity["id"]}'
    if kind == 'jdbc' and field == 'sql':
        table = _role_value(_tables(text), text, role)
        if operation == 'query' and table:
            incremental = re.search(r'\b(?:new|changed|updated|since the last run|delta)\b', text, re.I)
            note = (' The requirement asks for new or changed rows only: add a WHERE clause on a change column and a '
                    'watermark before go-live.' if incremental else ' Narrow the column list if the table is wide.')
            return {'value': f'SELECT * FROM {table}', 'confidence': LOW if incremental else MEDIUM, 'source': 'derived',
                    'statement': f'{label} reads every row and column of {table} named in the requirement.' + note}
        prop = _camel(table or task['name'], operation or 'jdbc', 'sql')
        shape = (f'INSERT INTO {table} (<columns>) VALUES (:<field>, …)' if table and operation in ('insert', 'create')
                 else f'the {operation or "database"} statement')
        return {'value': ensure_property(project, prop), 'confidence': LOW, 'source': 'property',
                'statement': f'{label} takes its SQL from property {prop}: column names are not stated. '
                             f'Expected shape: {shape}.'}
    if kind in ('sftp', 'ftp') and field == 'remotePath':
        path = _role_value(_paths(text), text, role)
        if path:
            if role == 'target' and not re.search(r'\.[A-Za-z0-9]{2,4}$', path):
                ext = _format(text)
                value = path.rstrip('/') + '/${input.transactionId}.' + ext
                statement = (f'{label} writes one {ext.upper()} file per transaction into {path}, named in the '
                             'requirement (file name = transaction id).')
            else:
                value = path
                statement = f'{label} uses the path {path} named in the requirement.'
            return {'value': value, 'confidence': MEDIUM, 'source': 'requirement', 'statement': statement}
        prop = _camel(kind, role, 'path')
        return {'value': ensure_property(project, prop), 'confidence': LOW, 'source': 'property',
                'statement': f'{label} takes its remote path from property {prop}: no folder is stated.'}
    if field == 'path' and kind == 'file':
        path = _role_value(_paths(text), text, role)
        if path:
            return {'value': path, 'confidence': MEDIUM, 'source': 'requirement',
                    'statement': f'{label} uses the path {path} named in the requirement.'}
    if field in ('namespace', 'watermarkNamespace'):
        value = re.sub(r'[^a-z0-9]+', '-', str(project.get('name') or 'mina').lower()).strip('-')[:60] or 'mina'
        return {'value': value, 'confidence': HIGH, 'source': 'derived',
                'statement': f'{label} keeps its state under namespace “{value}”, the project name.'}
    if field == 'to' and kind == 'basic':
        emails = _EMAIL.findall(text)
        if emails:
            return {'value': emails[0], 'confidence': HIGH, 'source': 'requirement',
                    'statement': f'{label} sends to {emails[0]}, named in the requirement.'}
    if field in ('message', 'data', 'body', 'payload', 'records', 'content') and 'value' in (
            (task.get('input_schema') or {}).get('properties') or {}):
        return {'value': '${input.value}', 'confidence': MEDIUM, 'source': 'derived',
                'statement': f'{label} sends the transformed document (input.value).'}
    # Endpoint-like settings belong to the environment: an empty property, never an invented value.
    hint = ''
    if field == 'queueUrl':
        queue = re.search(r'\b(?:sqs|queue)\s+(?:queue\s+)?([A-Za-z][A-Za-z0-9_.-]*)', text, re.I)
        hint = queue[1] if queue and queue[1].lower() not in ('queue', 'url') else ''
    if field in ('url', 'queueUrl', 'topic', 'subscription', 'channel', 'baseDn', 'bucket', 'objectKey',
                 'functionName', 'filePath', 'to', 'dn', 'cacheKey', 'variable'):
        prop = _camel(hint or activity['id'], field)
        confidence = MEDIUM if field in ('queueUrl', 'channel', 'baseDn') else LOW
        return {'value': ensure_property(project, prop), 'confidence': confidence, 'source': 'property',
                'statement': f'{label} reads {field} from property {prop}. Set it per environment.'}
    return None


def assume_field(state, task, item, key, requirement, ledger: Ledger, requirement_setting) -> str | None:
    ident = f'field:{task["name"]}/{item["id"]}/{key}'
    where = f'{task["name"]} / {item["id"]}'
    override = ledger.override(ident)
    if override is not None:
        item['config'][key] = override
        ledger.record(ident, 'Setting', f'{where} {key} was supplied by you.', value=override, task=task['name'],
                      activity=item['id'], field=key)
        return f'Set {where} {key} to your answer “{override[:80]}”.'
    stated = requirement_setting(requirement, item, key)
    if stated:
        item['config'][key] = stated
        ledger.record(ident, 'Setting', f'{where} {key} is stated in the requirement.', value=stated, confidence=HIGH,
                      source='requirement', task=task['name'], activity=item['id'], field=key)
        return f'Set {where} {key} to “{stated}” as stated in the requirement.'
    choice = default_for_field(requirement, state.project, task, item, key)
    if not choice:
        return None
    item['config'][key] = choice['value']
    ledger.record(ident, 'Setting', choice['statement'], value=choice['value'], confidence=choice['confidence'],
                  source=choice['source'], task=task['name'], activity=item['id'], field=key)
    return f'Assumed {where} {key} = “{str(choice["value"])[:80]}” ({choice["confidence"]} confidence).'


def fill_setup_gaps(state, requirement: str, ledger: Ledger, requirement_setting) -> list[dict]:
    """Fill required settings the requirement leaves open, before verification. Returns repairs."""
    data = state.project
    resources = {r['id']: r.get('config', {}) for r in data.get('resources', [])}
    changes = []
    for task in data['tasks']:
        if task['id'] not in state.owned_tasks or task.get('library_origin'):
            continue
        for item in task['activities']:
            if not isinstance(item.get('config'), dict):
                continue
            for key, _label in setup_gaps(task, item, resources):
                if key in (CONNECTION_GAP, TRANSPORT_GAP, REPLY_GAP) or '.' in key:
                    continue
                change = assume_field(state, task, item, key, requirement, ledger, requirement_setting)
                if change:
                    changes.append({'failure': f'missing-field:{task["id"]}:{item["id"]}:{key}',
                                    'strategy': 'assume-default', 'change': change})
    return explain(changes)


# ---------------------------------------------------------------------------
# Build recovery


def recovery_requirements(requirement: str) -> list[tuple[str, str, str]]:
    """Equivalent phrasings of a requirement the literal builder can accept: (label, text, why)."""
    out = []
    for line in re.split(r'(?<=[.;])\s+|\n', requirement.strip()):
        line = line.strip().rstrip(';').strip()
        if not line:
            continue
        # One conditional delivery per line: "…; if a send to X, if b send to Y, otherwise …".
        parts = re.split(r',?\s+(?=(?:if|otherwise|else)\b)', line, flags=re.I)
        out.extend(part.strip(' ,') for part in parts if part.strip(' ,'))
    normalized = '\n'.join(p if p.endswith('.') else p + '.' for p in out)
    if normalized.replace('\n', ' ') != requirement.strip():
        return [('one-clause-per-line', normalized,
                 'AI Build rejected a combined sentence; each clause and conditional branch was put on its own line.')]
    return []


# ---------------------------------------------------------------------------
# Repair pattern library

PATTERNS = {
    'requirement-setting': ('Missing required setting', 'The value is stated in the requirement, so it is copied into the activity.'),
    'assume-default': ('Unstated setting', 'The requirement leaves the value open. A safe default (a derived value or an '
                       'empty environment property) is recorded in the assumption ledger and can be overridden.'),
    'bind-document': ('Unbound mapper source', 'A mapper with no source maps nothing. Its input contract is the arriving document.'),
    'rename-payload': ('Message content in the wrong field', 'The content was mapped, but to a field this broker does not send.'),
    'replace-value': ('Wrong name', 'The value names something that does not exist; the closest existing name is used.'),
    'replace-fault': ('Retry on a fault the runtime never raises', 'A retry filter that matches no runtime fault never '
                      'retries. It is aligned with the fault name the connector actually raises.'),
    'rename-reference': ('Broken mapping reference', 'The ${…} path names an unknown activity or field; it is corrected '
                         'to the closest existing one.'),
    'bind-input': ('Missing sub task input', 'The called task requires an input the caller did not bind.'),
    'add-connection': ('Missing connection', 'The activity needs a shared connection; one is added with settings '
                       'supplied per environment.'),
    'add-error-handler': ('Unhandled starter fault', 'Without a Catch, a fault loses the message. Catch → Rethrow lets '
                          'the source redeliver.'),
    'clear-secret': ('Literal credential', 'Credentials never belong in a design; the value is removed for a password property.'),
    'strip-userinfo': ('Credential in a URL', 'User information is removed from the URL.'),
    'clear-resource-secrets': ('Literal credential in a connection', 'Credentials are removed for password properties.'),
    'model': ('Model repair', 'The model proposed a repair for failures no deterministic pattern resolved.'),
    'rebuild': ('Rejected design request', 'AI Build rejected the request; an equivalent request was built instead.'),
    'rollback': ('Regression guard', 'The repair made a previously passing test fail, so it was undone.'),
}


def explain(repairs: list[dict]) -> list[dict]:
    for repair in repairs:
        title, why = PATTERNS.get(repair.get('strategy'), ('Repair', ''))
        repair.setdefault('pattern', title)
        repair.setdefault('why', why)
    return repairs


def passing_cases(tests) -> set:
    return {(r['suite'], r['case'], r['mode']) for r in (tests or {}).get('results', []) if r['passed']}


# ---------------------------------------------------------------------------
# Production hardening

CONNECTION_SETTINGS = {
    'kafka': [('bootstrapServers', 'string')],
    'jdbc': [('host', 'string'), ('port', 'string'), ('database', 'string'), ('username', 'string'), ('password', 'password')],
    'sftp': [('host', 'string'), ('port', 'string'), ('username', 'string'), ('password', 'password')],
    'ftp': [('host', 'string'), ('port', 'string'), ('username', 'string'), ('password', 'password')],
    'amqp': [('hostPort', 'string'), ('username', 'string'), ('password', 'password')],
    'jms': [('serverUrl', 'string'), ('connectionFactoryClass', 'string'), ('username', 'string'), ('password', 'password')],
    'ems': [('serverUrl', 'string'), ('connectionFactoryClass', 'string'), ('username', 'string'), ('password', 'password')],
    'pubsub': [('credentialsFile', 'string')],
    'smtp': [('host', 'string'), ('port', 'string'), ('username', 'string'), ('password', 'password'), ('fromAddress', 'string')],
    'snowflake': [('account', 'string'), ('username', 'string'), ('password', 'password')],
    'ldap': [('url', 'string'), ('bindDn', 'string'), ('bindPassword', 'password')],
}
JDBC_DRIVERS = (('postgres', 'postgresql'), ('mysql', 'mysql'), ('mariadb', 'mariadb'), ('sql server', 'sqlserver'),
                ('mssql', 'sqlserver'), ('oracle', 'oracle'), ('db2', 'db2'), ('sqlite', 'sqlite'))
NO_RETRY = {'dead_letter', 'idoc_acknowledgment', 'idoc_confirmation', 'reply_rfc_bapi', 'reply', 'reply_message',
            'as2_mdn_deliver', 'sqs_ack', 'cdc_ack', 'get', 'get_queue_message'}
HTTP_TRANSIENT = '408,429,502,503,504,HTTP_CONNECTIVITY'
HTTP_TRANSIENT_READ = '408,429,502,503,504,HTTP_TIMEOUT,HTTP_CONNECTIVITY'
OTHER_TRANSIENT = 'ConnectionError,TimeoutError'
OTHER_TRANSIENT_WRITE = 'ConnectionError'


def hardening_options(requested: dict | None) -> dict:
    options = {key: True for key in HARDENING_STEPS}
    for key, value in (requested or {}).items():
        if key in options and isinstance(value, bool):
            options[key] = value
    return options


def requested_retry(requirement):
    """A generic 'retry N times [every S seconds] [on …]' phrase (the staged builder only reads 'Retry publication …')."""
    match = re.search(r'(?<!do not )(?<!never )\bretry\b(?: (?:the |each |every )?[\w/ -]{0,30}?)? (?:up to )?'
                      r'(once|twice|\d{1,3} times?)\b', requirement, re.I)
    if not match:
        return None
    count = int({'once': '1', 'twice': '2'}.get(match[1].lower(), match[1].split()[0]))
    sentence = re.split(r'(?<=[.!;])\s', requirement[match.start():], maxsplit=1)[0]
    seconds = re.search(r'\b(?:every|after|starting at|from) (\d{1,5}) seconds?', sentence, re.I)
    context = requirement[max(0, match.start() - 160):match.start()] + ' ' + sentence
    faults = []
    if re.search(r'\btimeouts?\b', context, re.I):
        faults.append('timeout')
    if re.search(r'\bconnection (?:errors?|loss|failures?)\b', context, re.I):
        faults.append('connection')
    faults += re.findall(r'\b([45]\d\d)\b', context)
    backoff = 'exponential' if re.search(r'exponential', sentence, re.I) else 'fixed'
    return {'count': min(count, 100), 'seconds': int(seconds[1]) if seconds else None,
            'faults': list(dict.fromkeys(faults)), 'backoff': backoff}


def _fault_names(http, requested):
    names = []
    for fault in requested:
        if fault == 'timeout':
            names.append('HTTP_TIMEOUT' if http else 'TimeoutError')
        elif fault == 'connection':
            names.append('HTTP_CONNECTIVITY' if http else 'ConnectionError')
        elif http:
            names.append(fault)
    return ','.join(dict.fromkeys(names))


def _retry_expectations(suites: list[dict], task_id: str, activity_id: str, settings: dict) -> int:
    """Generated fault tests for an activity that now retries: the fault is attempted 1 + retryCount times.

    Only cases whose mock always raises a fault the retry filter matches change; their delays are simulated.
    """
    names = {n.strip() for n in str(settings.get('retryFaultTypes') or '').split(',') if n.strip()}
    changed = 0
    for suite in suites:
        for case in suite.get('cases') or []:
            if not isinstance(case, dict):
                continue
            mock = next((m for m in case.get('mocks') or [] if isinstance(m, dict)
                         and (m.get('task'), m.get('activity')) == (task_id, activity_id)), None)
            fault = mock.get('fault') if isinstance(mock, dict) else None
            if not isinstance(fault, dict):
                continue
            raised = {str(fault.get('type', 'UserDefinedException')), str(fault.get('code', ''))}
            if names and not names & raised:
                continue
            case['simulateRetryDelays'] = True
            for row in case.get('verify') or []:
                if isinstance(row, dict) and (row.get('task'), row.get('activity')) == (task_id, activity_id) \
                        and row.get('times') == 1:
                    row['times'] = 1 + int(settings['retryCount'])
            changed += 1
    return changed


def _retry_steps(owned, requirement, ledger, applied, suites):
    requested = requested_retry(requirement)
    for task in owned:
        for item in task['activities']:
            cfg = item.get('config')
            if not isinstance(cfg, dict):
                continue
            kind, operation = item['type'], cfg.get('operation', '')
            if not outbound_activity(kind, operation) or operation in NO_RETRY or cfg.get('aiTransportPlaceholder'):
                continue
            advanced = cfg.setdefault('advanced', {})
            if not isinstance(advanced, dict) or 'retryEnabled' in advanced:
                continue
            reads = operation in ('query', 's3_get', 's3_list', 'read_table') or str(cfg.get('method', 'POST')).upper() == 'GET'
            http = kind in ('http', 'rest', 'soap')
            default = (HTTP_TRANSIENT_READ if reads else HTTP_TRANSIENT) if http else (OTHER_TRANSIENT if reads else OTHER_TRANSIENT_WRITE)
            if requested:
                faults = _fault_names(http, requested['faults']) or default
                settings = {'retryEnabled': True, 'retryCount': requested['count'],
                            'retryIntervalSeconds': requested['seconds'] or 2, 'retryBackoff': requested['backoff'],
                            'retryFaultTypes': faults}
                source, confidence = 'requirement', HIGH
                statement = (f'{task["name"]} / {item["id"]} retries {requested["count"]} times '
                             f'({requested["backoff"]} backoff) on {faults}, as the requirement asks.')
            else:
                faults = default
                settings = {'retryEnabled': True, 'retryCount': 3, 'retryIntervalSeconds': 2, 'retryBackoff': 'exponential',
                            'retryMaxIntervalSeconds': 30, 'retryMaxElapsedSeconds': 120, 'retryJitter': True,
                            'retryRespectRetryAfter': True, 'retryFaultTypes': faults}
                source, confidence = 'default', MEDIUM
                statement = (f'{task["name"]} / {item["id"]} retries 3 times with exponential backoff from 2 s (at most '
                             f'120 s in total) on transient faults {faults}.'
                             + ('' if reads else ' Writes do not retry on timeouts, which could deliver twice.'))
            advanced.update(settings)
            updated = _retry_expectations(suites, task['id'], item['id'], settings)
            if updated:
                statement += f' {updated} generated fault tests now expect the retries (simulated delays).'
            ledger.record(f'hardening:retry/{task["name"]}/{item["id"]}', 'Retry', statement, value=faults,
                          confidence=confidence, source=source, task=task['name'], activity=item['id'],
                          field='advanced.retryFaultTypes', overridable=False)
            applied.append({'step': 'retries', 'task': task['name'], 'activity': item['id'], 'detail': statement})


def _logging_steps(owned, applied):
    for task in owned:
        ids = {a['id'] for a in task['activities']}
        transitions = task.setdefault('transitions', [])
        if task['name'] == 'Main' and 'Main-Start' in ids and 'Log-Transaction' not in ids:
            edge = next((e for e in transitions if e.get('source') == 'Main-Start'), None)
            if edge is not None:
                start = next(a for a in task['activities'] if a['id'] == 'Main-Start')
                position = start.get('position') or {}
                task['activities'].append({'id': 'Log-Transaction', 'name': 'Log-Transaction', 'type': 'log',
                                           'position': {'x': position.get('x', 80), 'y': position.get('y', 100) + 110},
                                           'config': {'operation': 'write', 'level': 'INFO',
                                                      'message': 'Processing transaction ${input.transactionId}',
                                                      'inputMappings': {'payload': '${input.transactionId}'}}})
                transitions.append({'id': 'ai-log-transaction', 'source': 'Log-Transaction', 'target': edge['target'],
                                    'type': edge.get('type') or 'success', 'label': edge.get('label') or 'success',
                                    'condition': ''})
                edge['target'] = 'Log-Transaction'
                applied.append({'step': 'correlationLogging', 'task': task['name'], 'activity': 'Log-Transaction',
                                'detail': 'Main logs the transaction id (never the payload) before the stages run.'})
        catch = next((a for a in task['activities'] if a['type'] == 'catch' and (a.get('config') or {}).get('catchAll')), None)
        if catch and 'Log-Fault' not in ids:
            edge = next((e for e in transitions if e.get('source') == catch['id']), None)
            target = next((a for a in task['activities'] if edge and a['id'] == edge.get('target')), None)
            if not edge or not target or target['type'] != 'rethrow':
                continue
            position = catch.get('position') or {}
            task['activities'].append({'id': 'Log-Fault', 'name': 'Log-Fault', 'type': 'log',
                                       'position': {'x': position.get('x', 80) + 95, 'y': position.get('y', 400) + 90},
                                       'config': {'operation': 'write', 'level': 'ERROR',
                                                  'message': f'{task["name"]} fault; it is rethrown so the source redelivers'}})
            transitions.append({'id': 'ai-log-fault', 'source': 'Log-Fault', 'target': edge['target'],
                                'type': 'success', 'label': 'success', 'condition': ''})
            edge['target'] = 'Log-Fault'
            applied.append({'step': 'correlationLogging', 'task': task['name'], 'activity': 'Log-Fault',
                            'detail': f'{task["name"]} logs every caught fault at ERROR before rethrowing it.'})


def jboss_provider(lowered: str) -> str | None:
    """The JBoss provider preset a requirement names (JBoss, WildFly, EAP, HornetQ), else None."""
    if not re.search(r'\b(jboss|wildfly|hornetq)\b', lowered):
        return None
    if re.search(r'\b(hornetq|eap ?6)\b', lowered):
        return 'JBoss EAP 6 (HornetQ)'
    if re.search(r'\b(jboss ?mq|jboss (?:as )?[45])\b', lowered) and not re.search(r'\b(wildfly|eap ?[78])\b', lowered):
        return 'JBoss AS 4/5 (JBoss MQ)'
    return 'JBoss EAP 7/8 or WildFly (ActiveMQ Artemis)'


def _connection_steps(state, requirement, ledger, applied):
    data = state.project
    lowered = requirement.lower()
    for resource in data.get('resources', []):
        if resource['id'] not in state.owned_resources or resource.get('library_origin'):
            continue
        fields = CONNECTION_SETTINGS.get(resource['type'])
        config = resource.setdefault('config', {})
        if not fields or any(k not in ('connectorMode', 'operation') and v not in ('', None) for k, v in config.items()):
            continue
        base = re.sub(r'^ai-|-connection$', '', resource['id'])
        added = []
        if resource['type'] == 'jdbc':
            driver = next((d for word, d in JDBC_DRIVERS if word in lowered), None)
            if driver:
                config['driver'] = driver
        if resource['type'] == 'amqp' and 'service bus' in lowered:
            config['brokerType'] = 'AzureSB-1-0'
            fields = [('connectionString', 'password')]
        if resource['type'] == 'jms' and (provider := jboss_provider(lowered)):
            # JBoss MQ connects through the JBoss naming service; the rest comes from the provider preset.
            config.update(provider=provider, connectionFactoryType='JNDI')
            fields = [('jndiProviderUrl', 'string'), ('username', 'string'), ('password', 'password')]
            for task in data.get('tasks', []):
                for activity in task.get('activities', []):
                    if activity.get('type') == 'jms' and (activity.get('config') or {}).get('resourceId') == resource['id']:
                        activity['config']['variant'] = 'jboss'
        for key, data_type in fields:
            prop = _camel(base, key)
            config[key] = ensure_property(data, prop, data_type=data_type)
            added.append(prop)
        statement = (f'Connection {resource["id"]} reads {", ".join(added)} from environment properties in every '
                     'environment. Secrets are password properties without a value; supply them per environment.')
        ledger.record(f'hardening:connection/{resource["id"]}', 'Connection', statement, value=', '.join(added),
                      confidence=HIGH, source='default', overridable=False)
        applied.append({'step': 'connectionProperties', 'task': None, 'activity': resource['id'], 'detail': statement,
                        'properties': added})


def harden(state, requirement: str, options: dict, ledger: Ledger) -> list[dict]:
    """Apply production defaults to the tasks and connections the run owns. Returns the applied steps."""
    owned = [t for t in state.project['tasks'] if t['id'] in state.owned_tasks and not t.get('library_origin')]
    applied: list[dict] = []
    if options.get('retries'):
        suites = [suite for name, suite in (state.project.get('test_suites') or {}).items()
                  if name in state.owned_suites and isinstance(suite, dict)]
        _retry_steps(owned, requirement, ledger, applied, suites)
    if options.get('correlationLogging'):
        _logging_steps(owned, applied)
    if options.get('connectionProperties'):
        _connection_steps(state, requirement, ledger, applied)
    keep_webhook_raw_body(owned, applied)
    return applied


def keep_webhook_raw_body(tasks: list[dict], applied: list[dict] | None = None) -> None:
    """A webhook signature covers the exact request bytes, so a task that verifies one
    behind an HTTP Listener needs the listener's Keep raw request text option."""
    for task in tasks:
        activities = task.get('activities') or []
        if not any(a.get('type') == 'basic' and (a.get('config') or {}).get('operation') == 'webhook_verify'
                   for a in activities):
            continue
        for activity in activities:
            config = activity.get('config')
            if activity.get('type') == 'http_listener' and isinstance(config, dict) and not config.get('keepRawBody'):
                config['keepRawBody'] = True
                if applied is not None:
                    applied.append({'step': 'webhook-raw-body', 'task': task.get('name') or task.get('id'),
                                    'activity': activity.get('name') or activity.get('id'),
                                    'detail': 'Kept the raw request text so the webhook signature can be verified.'})


# ---------------------------------------------------------------------------
# Edge-case contract tests

LONG_TEXT = 'L' * 1000
UNICODE_TEXT = 'Zoë Ñandú — 東京 🚚'


def _replace(value, old, new):
    if value == old:
        return deepcopy(new)
    if isinstance(value, dict):
        return {k: _replace(v, old, new) for k, v in value.items()}
    if isinstance(value, list):
        return [_replace(v, old, new) for v in value]
    return value


def edge_variants(record: dict) -> list[tuple[str, dict, str | None]]:
    strings = [k for k, v in record.items() if isinstance(v, str)]
    numbers = [k for k, v in record.items() if isinstance(v, (int, float)) and not isinstance(v, bool)]
    out = []
    if strings:
        out.append(('Unicode text is preserved', {**record, **{k: UNICODE_TEXT for k in strings}}, strings[0]))
        out.append(('1000-character text', {**record, **{k: LONG_TEXT for k in strings}}, strings[0]))
        out.append(('Empty strings', {**record, **{k: '' for k in strings}}, strings[0]))
    if numbers:
        out.append(('Decimal amounts keep their digits', {**record, **{k: 1234567.89 for k in numbers}}, numbers[0]))
        out.append(('Zero and negative numbers', {**record, **{k: (0 if i % 2 else -1) for i, k in enumerate(numbers)}}, None))
    out.append(('Null values', {k: None for k in record}, None))
    return out


async def edge_case_suite(project_model, data: dict, owned_tasks: set, environment: str, properties: dict):
    """Derive edge cases from each owned task's accepted case and keep those that hold as a contract.

    A kept case completes in Run mode; where the varied value is observable at the publisher input
    it must arrive unchanged. Returns (suite or None, findings): a finding is an edge input that
    makes a flow fault although the accepted case completes.
    """
    from .mypyunit import check_case, run_case, validate_suite
    cases, findings = [], []
    for name, suite in (data.get('test_suites') or {}).items():
        if name == EDGE_SUITE or not isinstance(suite, dict):
            continue
        for base in suite.get('cases') or []:
            if (not isinstance(base, dict) or base.get('task') not in owned_tasks
                    or base.get('expectedStatus', 'completed') != 'completed'
                    or not isinstance(base.get('input'), dict) or not base['input']
                    or 'accepted' not in str(base.get('name', '')).lower()):
                continue
            verify = [row for row in base.get('verify') or [] if isinstance(row, dict) and row.get('times') == 1]
            if not verify or len(cases) >= 60:
                continue
            publisher = verify[-1]
            for label, record, field in edge_variants(base['input']):
                case = _replace({k: v for k, v in base.items() if k not in ('name', 'expected', 'assertions')},
                                base['input'], record)
                case['name'] = (str(base['name']).split('·')[0].strip() + ' · ' + label)[:120]
                attempts = [case]
                if field is not None:
                    strict = deepcopy(case)
                    strict['assertions'] = [{'on': 'input', 'task': publisher['task'], 'activity': publisher['activity'],
                                             'path': '/' + field, 'equals': record[field]}]
                    attempts.insert(0, strict)
                for attempt in attempts:
                    try:
                        prepared = validate_suite(project_model, {'cases': [attempt]})[0]
                        observation = await run_case(project_model, prepared, environment, properties, 'Run', 5)
                    except (ValueError, TypeError, KeyError, RuntimeError, TimeoutError):
                        continue
                    checked = check_case(prepared, observation)
                    if checked['passed']:
                        cases.append(attempt)
                        break
                    if attempt is case and observation['status'] != 'completed':
                        fault = next((s for s in observation.get('trace') or [] if s['outcome'] == 'fault'), None)
                        findings.append({'case': case['name'], 'task': base['task'],
                                         'detail': (f'Faulted at {fault["task"]}/{fault["activity"]}' if fault
                                                    else '; '.join(checked['errors'])[:200])})
    if not cases:
        return None, findings
    return {'cases': cases[:100]}, findings


# ---------------------------------------------------------------------------
# Requirement coverage and quality score

SYSTEM_KINDS = {'kafka': {'kafka'}, 'pubsub': {'pubsub'}, 'jdbc': {'jdbc'}, 'sftp': {'sftp'}, 'ftp': {'ftp'},
                'amqp': {'amqp'}, 'jms': {'jms'}, 'ems': {'ems'}, 'http': {'http', 'http_listener', 'rest'},
                'soap': {'soap', 'http_listener'}, 'file': {'file'}, 'sap': {'sap'}, 'snowflake': {'snowflake'},
                'email': {'basic'}, 'ldap': {'basic'}, 's3': {'basic'}, 'sqs': {'basic'}, 'mongodb': {'basic', 'http', 'rest'}}


CONNECTOR_SKIP = {'start', 'end', 'log', 'call_task', 'catch', 'throw', 'rethrow', 'confirm', 'json', 'xml', 'mapper', 'timer'}


def connector_kinds(project: dict) -> set[str]:
    kinds = {a['type'] for t in project.get('tasks', []) for a in t.get('activities', [])} - CONNECTOR_SKIP
    return {'http' if kind in ('rest', 'http_listener') else kind for kind in kinds}


def covered_count(rows: list[dict]) -> int:
    return sum(row['covered'] for row in rows)


def requirement_coverage(understood: dict | None, project: dict, requirement: str) -> list[dict]:
    """Each clause the language layer recognised, and the design evidence that covers it.

    When the design was built from the literal wording (``understood`` is None), its sources and
    destinations come from the literal parser itself; only rules, schedules, retries and mappings
    are checked against the plain-English reading, which can misread transports.
    """
    endpoints = understood is not None
    if not understood:
        from .ai_language import understand
        understood = understand(requirement)
    activities = [a for t in project.get('tasks', []) for a in t.get('activities', [])]
    kinds = {a['type'] for a in activities}
    texts = json.dumps([[a.get('config') for a in activities],
                        [t.get('transitions') for t in project.get('tasks', [])],
                        [t.get('input_schema') for t in project.get('tasks', [])]], default=str).lower()
    rows = []
    for role, key in (('Source', 'sources'), ('Destination', 'destinations')):
        for item in (understood.get(key) or []) if endpoints else []:
            wanted = SYSTEM_KINDS.get(item['system'], {'http', 'rest', 'basic'})
            found = sorted(wanted & kinds)
            rows.append({'clause': f'{role}: {item.get("label") or item["system"]}', 'covered': bool(found),
                         'evidence': ', '.join(found) or 'no matching activity'})
    if not endpoints:
        # A literal build may misread a transport, but an endpoint named exactly ("Kafka topic orders.taxed")
        # must still appear somewhere in the design.
        for role, key in (('Source', 'sources'), ('Destination', 'destinations')):
            for item in understood.get(key) or []:
                details = item.get('details') or {}
                field = next((k for k in ('topic', 'queue', 'table', 'bucket', 'collection') if details.get(k)), '')
                name = str(details[field]) if field else ''
                if len(name) < 3:
                    continue
                covered = name.lower() in texts
                # A matching activity whose setting is still empty is a repairable gap, not a dropped endpoint.
                wanted = SYSTEM_KINDS.get(item['system'], {'http', 'rest', 'basic'})
                settings = ('sql', 'table') if field == 'table' else (field,)
                blank = not covered and any(a['type'] in wanted and not any((a.get('config') or {}).get(s) for s in settings)
                                            for a in activities)
                rows.append({'clause': f'{role}: {item.get("label") or item["system"]} {name}', 'covered': covered or blank,
                             'evidence': 'named in the design' if covered else
                             'activity present, setting left for repair' if blank else 'name not found in the design'})
    # A lookup or enrichment call ("look up the customer in SQL Server") must appear as a called activity,
    # never as the event source; the literal parser can drop it without a trace.
    from .ai_build_transports import starter_operation
    called = {a['type'] for a in activities
              if not starter_operation((a['type'], (a.get('config') or {}).get('operation', '')))}
    for item in understood.get('enrichment') or []:
        if not isinstance(item, dict) or not item.get('system'):
            continue
        found = sorted(SYSTEM_KINDS.get(item['system'], {'http', 'rest', 'basic'}) & called)
        rows.append({'clause': f'Enrichment: {item.get("label") or item["system"]}', 'covered': bool(found),
                     'evidence': ', '.join(found) or 'no matching activity'})
    trigger = understood.get('trigger') or {}
    if trigger.get('cron'):
        covered = trigger['cron'].lower() in texts
        rows.append({'clause': f'Schedule {trigger["cron"]}', 'covered': covered,
                     'evidence': 'Scheduler cron' if covered else 'cron not found'})
    conditions = ' '.join(str(e.get('condition') or '') for t in project.get('tasks', []) for e in t.get('transitions', [])).lower()
    # A subtask's own outcome is not the business field "status".
    conditions = re.sub(r'\.output\.status\b', '', conditions)
    # A mapping or schema that merely names the field does not apply the rule.
    deciding = json.dumps([a.get('config') for a in activities if a['type'] not in
                           ('mapper', 'call_task', 'start', 'end', 'log', 'catch', 'rethrow', 'json', 'xml')], default=str).lower()
    for rule in understood.get('rules') or []:
        field = str(rule.get('field') or '').lower()
        # The schema may spell the field differently: orderId is order_id.
        covered = bool(field) and (field in deciding or re.sub(r'[^a-z0-9]', '', field) in re.sub(r'[^a-z0-9]', '', conditions))
        rows.append({'clause': f'Rule on {rule.get("field")}', 'covered': covered,
                     'evidence': 'a condition references the field' if covered else 'field not referenced'})
    if understood.get('retry'):
        covered = '"retryenabled": true' in texts
        rows.append({'clause': 'Retry policy', 'covered': covered, 'evidence': 'retry settings' if covered else 'no retry'})
    schemas = json.dumps(project.get('schemas', []), default=str).lower()
    for mapping in understood.get('mappings') or []:
        target = str(mapping.get('target') or '').lower()
        covered = bool(target) and (target in texts or target in schemas)
        rows.append({'clause': f'Mapping {mapping.get("source")} → {mapping.get("target")}', 'covered': covered,
                     'evidence': 'target field in the design' if covered else 'target field not found'})
    return rows


def scorecard(*, status, tests, ledger: Ledger, hardening: list, options: dict, coverage: list, regressions: list,
              remaining: list, edge_findings: list) -> dict:
    total, passed = (tests or {}).get('total', 0), (tests or {}).get('passed', 0)
    test_score = round(40 * passed / total) if total else 0
    covered = sum(row['covered'] for row in coverage)
    coverage_score = round(20 * covered / len(coverage)) if coverage else 20
    selected = {k for k, v in options.items() if v}
    hardening_score = round(15 * len({h['step'] for h in hardening} & selected) / len(HARDENING_STEPS))
    open_assumptions = ledger.open()
    assumption_score = max(0, 15 - 5 * len(open_assumptions))
    issue_score = 10 if status == 'verified' and not remaining and not regressions and not edge_findings else 0
    reasons = []
    if status != 'verified':
        reasons.append(f'The run is {status}.')
    if not total:
        reasons.append('No generated test ran.')
    elif passed < total:
        reasons.append(f'{total - passed} of {total} test runs fail.')
    if regressions:
        reasons.append(f'{len(regressions)} existing tests regressed.')
    missing = [row['clause'] for row in coverage if not row['covered']]
    if missing:
        reasons.append('Requirement clauses without design evidence: ' + '; '.join(missing[:5]) + '.')
    if open_assumptions:
        names = '; '.join(e['topic'] + (' ' + e['field'] if e.get('field') else '') for e in open_assumptions[:4])
        reasons.append(f'{len(open_assumptions)} low-confidence assumptions need your review: {names}.')
    if edge_findings:
        reasons.append(f'{len(edge_findings)} edge-case inputs make the flow fault.')
    return {'score': min(100, test_score + coverage_score + hardening_score + assumption_score + issue_score),
            'readyToDeploy': not reasons, 'reasons': reasons,
            'dimensions': [
                {'name': 'Tests', 'score': test_score, 'max': 40, 'detail': f'{passed} of {total} Run and Debug test runs pass'},
                {'name': 'Requirement coverage', 'score': coverage_score, 'max': 20,
                 'detail': (f'{covered} of {len(coverage)} recognised clauses have design evidence' if coverage
                            else 'No clause to check')},
                {'name': 'Hardening', 'score': hardening_score, 'max': 15,
                 'detail': ', '.join(sorted({h['step'] for h in hardening})) or 'none applied'},
                {'name': 'Assumptions', 'score': assumption_score, 'max': 15,
                 'detail': f'{len(open_assumptions)} low-confidence open of {len(ledger.entries)} recorded'},
                {'name': 'Open issues', 'score': issue_score, 'max': 10,
                 'detail': f'{len(remaining)} remaining issues, {len(regressions)} regressions, '
                           f'{len(edge_findings)} edge-case faults'},
            ],
            'coverage': coverage}


# ---------------------------------------------------------------------------
# Delivery package


def _markdown_list(lines):
    return '\n'.join(f'- {line}' for line in lines) or '- None'


def runbook(project: dict, result: dict) -> str:
    report = result['report']
    quality = report.get('quality') or {}
    ready = 'yes' if quality.get('readyToDeploy') else 'no'
    lines = [f'# {project.get("name") or "Integration"}: runbook', '',
             f'Generated by the MINA autonomous developer. Status: **{result["status"]}**. '
             f'Quality score {quality.get("score", 0)}/100. Ready to deploy: **{ready}**.',
             '', '## What it does', _markdown_list((report.get('plan') or {}).get('flows') or []), '',
             '## Before deployment', _markdown_list(quality.get('reasons') or ['No blocking reason.']), '',
             '## Environment properties to supply',
             'Every value below is empty in the package. Supply it per environment in Studio (Properties) or the '
             'Control Plane. Password properties are never exported with a value.', '',
             '| Property | Type | Environments |', '|---|---|---|']
    lines += [f'| {row["key"]} | {row["dataType"]} | {", ".join(row["environments"])} |'
              for row in report.get('properties') or []] or ['| none | | |']
    lines += ['', '## Assumptions', '| Confidence | Topic | Decision |', '|---|---|---|']
    for entry in report.get('ledger') or []:
        statement = str(entry['statement']).replace('|', '/')
        lines.append(f'| {entry["confidence"]} | {entry["topic"]} | {statement} |')
    lines += ['', '## Production hardening', _markdown_list([h['detail'] for h in report.get('hardening') or []]), '',
              '## Testing', 'Run the MYPYUnit suites in Studio in Run and Debug. Every connector is mocked.', '',
              '## Operating',
              '- Faults reaching a Router Catch are logged and rethrown so the source redelivers the message.',
              '- Configure a dead-letter or parking destination on the broker for messages that keep failing.',
              '- Check the Python engine archive with `python run.py --check` before starting it.', '']
    return '\n'.join(lines)


def test_report_markdown(report: dict) -> str:
    tests = report.get('finalTests') or {}
    lines = ['# Test report', '', f'{tests.get("passed", 0)} of {tests.get("total", 0)} test runs passed in Run and Debug.',
             '', '| Suite | Passed | Total |', '|---|---|---|']
    lines += [f'| {s["suite"]} | {s["passed"]} | {s["total"]} |' for s in tests.get('suites') or []]
    if tests.get('failures'):
        lines += ['', '## Failures']
        for row in tests['failures']:
            errors = '; '.join(row['errors'])
            lines.append(f'- {row["suite"]} / {row["name"]} ({row["mode"]}): {errors}')
    lines += ['', '## Iterations']
    for iteration in report.get('iterations') or []:
        lines.append(f'- Iteration {iteration["number"]}: {iteration["result"]}, {iteration["tests"]["passed"]}/'
                     f'{iteration["tests"]["total"]} passed, {len(iteration["repairs"])} repairs')
        for repair in iteration['repairs']:
            lines.append(f'  - {repair.get("pattern", repair["strategy"])}: {repair["change"]}')
    if report.get('edgeCaseFindings'):
        lines += ['', '## Edge-case findings'] + [f'- {f["case"]}: {f["detail"]}' for f in report['edgeCaseFindings']]
    return '\n'.join(lines) + '\n'


_SECRET_NAME = re.compile(r'password|passwd|secret|token|private.?key|credential|service.?account|api.?key|access.?key',
                          re.I)
_AUTH_HEADER = re.compile(r'(?:proxy-)?authorization|(?:x[-_])?api[-_]?key|x-auth-token', re.I)
# Settings named like a secret that hold a location or a choice, not a credential (tokenUrl, secretName …).
_NOT_SECRET_SUFFIX = ('url', 'uri', 'endpoint', 'file', 'path', 'type', 'mode', 'name', 'header', 'enabled', 'field',
                      'location', 'property', 'format', 'algorithm', 'seconds', 'ttl', 'expiry')


def _secret_setting(record: dict, key) -> bool:
    name = str(key)
    if _AUTH_HEADER.fullmatch(name.strip()):
        return True
    if name.lower() in ('value', 'headervalue'):
        header = record.get('headerName', record.get('name'))
        return isinstance(header, str) and bool(_AUTH_HEADER.fullmatch(header.strip()))
    return bool(_SECRET_NAME.search(name)) and not name.lower().endswith(_NOT_SECRET_SUFFIX)


def _scrub_settings(value):
    """Blank literal credential values; keep ``${…}`` references (properties, input, activities)."""
    if isinstance(value, list):
        return [_scrub_settings(child) for child in value]
    if not isinstance(value, dict):
        return value
    out = {}
    for key, child in value.items():
        if isinstance(child, str) and child and '${' not in child and _secret_setting(value, key):
            out[key] = ''
        else:
            out[key] = _scrub_settings(child)
    return out


def scrub_credentials(project: dict) -> dict:
    """A copy of the project with no credential value: secret properties and literal secrets in settings are empty."""
    clean = deepcopy(project)
    for rows in (clean.get('properties') or {}).values():
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            if row.get('data_type', row.get('dataType')) == 'password' or (
                    isinstance(row.get('value'), str) and _secret_setting({}, row.get('key', ''))):
                row['value'] = ''
    for section in ('resources', 'tasks'):
        if isinstance(clean.get(section), list):
            clean[section] = _scrub_settings(clean[section])
    if isinstance(clean.get('process'), dict):
        clean['process'] = _scrub_settings(clean['process'])
    return clean


def delivery_package(project: dict, result: dict) -> tuple[bytes, dict]:
    """Zip the deployment artifacts and documents of a finished run. Never contains a credential value."""
    from .main import build_deployment_archive
    from .models import Project
    from .raw_python import validate_export_support
    report = result['report']
    project = scrub_credentials(project)
    item = Project.model_validate({**project, 'id': project.get('id') or 'ai-developer',
                                   'name': project.get('name') or 'Integration'})
    for rows in item.properties.values():
        for row in rows:
            if row.data_type == 'password':
                row.value = ''
    name = re.sub(r'[^A-Za-z0-9_.-]+', '-', item.name).strip('-') or 'integration'
    environment = 'dev' if 'dev' in item.properties else item.active_environment
    checks: dict = {}
    files: dict[str, bytes] = {}
    try:
        body, filename, _, _ = build_deployment_archive(item.model_copy(deep=True), 'on-prem', [environment], None, 'mpkg', None)
        files[f'deploy/{filename}'] = body
        checks['mpackage'] = {'ok': True, 'file': f'deploy/{filename}', 'environment': environment}
    except Exception as exc:  # reported in the package, never fatal
        checks['mpackage'] = {'ok': False, 'error': str(getattr(exc, 'detail', exc))[:400]}
    try:
        validate_export_support(item.model_dump(mode='json'))
        checks['exportSupport'] = {'ok': True}
        try:
            body, filename, _, _ = build_deployment_archive(item.model_copy(deep=True), 'on-prem', [environment], None,
                                                            'python-engine', None)
            files[f'deploy/{filename}'] = body
            checks['pythonEngine'] = {'ok': True, 'file': f'deploy/{filename}'}
        except Exception as exc:
            checks['pythonEngine'] = {'ok': False, 'error': str(getattr(exc, 'detail', exc))[:400]}
    except ValueError as exc:
        checks['exportSupport'] = {'ok': False, 'error': str(exc)[:600]}
        checks['pythonEngine'] = {'ok': False, 'error': 'Skipped: the project uses activities the Python engine cannot export.'}
    clean = item.model_dump(mode='json')
    files['project/project.json'] = json.dumps(clean, indent=2, default=str).encode()
    files['README.md'] = runbook(clean, result).encode()
    files['TEST-REPORT.md'] = test_report_markdown(report).encode()
    files['test-report.json'] = json.dumps({'finalTests': report.get('finalTests'), 'iterations': report.get('iterations'),
                                            'smoke': report.get('smoke'), 'edgeCaseFindings': report.get('edgeCaseFindings')},
                                           indent=2, default=str).encode()
    files['CHANGES.md'] = ('# Change summary\n\n' + _markdown_list((report.get('changeSummary') or {}).get('lines') or [])
                           + '\n').encode()
    files['quality.json'] = json.dumps({'status': result['status'], 'quality': report.get('quality'),
                                        'ledger': report.get('ledger'), 'hardening': report.get('hardening'),
                                        'checks': checks}, indent=2, default=str).encode()
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
        for path, body in sorted(files.items()):
            archive.writestr(f'{name}-delivery/{path}', body)
    return stream.getvalue(), {'name': f'{name}-delivery.zip', 'checks': checks, 'files': sorted(files)}
