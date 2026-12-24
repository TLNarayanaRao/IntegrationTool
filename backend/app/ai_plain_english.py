"""Close the gaps between what a plain-English requirement says and what AI Build drafts.

* ``clarify`` rewrites wording the parsers misread into the wording they read well,
  for example "publish to orders.total" after a Kafka source.
* ``fill_steps`` configures generated steps from values the requirement states.
* ``unbuilt`` lists the instructions that are not in the draft, so none is lost silently.
"""
from __future__ import annotations

import json
import re

BROKER_NOUNS = {'kafka': ('topic', 'Kafka topic'), 'pubsub': ('topic', 'Pub/Sub topic'), 'jms': ('queue', 'JMS queue'),
                'ems': ('queue', 'EMS queue'), 'amqp': ('queue', 'AMQP queue')}
SEND = r'(?:publish|send|forward|route|push|relay|produce|emit)(?:e?s|ing)?'
# File names and host names look like dotted topic names.
NOT_A_TOPIC = re.compile(r'\.(?:json|csv|xml|txt|xlsx?|pdf|zip|gz|edi|dat|log|avro|parquet|com|org|net|io|gov|edu|local|test)$', re.I)
IMPLIED = re.compile(rf'''(\b{SEND}\b(?:\s+(?!to\b|topic\b|queue\b)[\w-]+){{0,6}}?\s+to\s+)(?:the\s+)?(?:(topic|queue)\s+)?'''
                     r'''(["'`]?)([A-Za-z_][\w-]*(?:\.[\w-]+)*)\3(?![\w@/:])''', re.I)
HOSTED = re.compile(r'(^|(?<=[.!?\n]))(\s*)(?:On|When|For)\s+(?:an?\s+|each\s+|every\s+)?(?:HTTP\s+)?(GET|POST|PUT|PATCH|DELETE)\s+'
                    r'(?:requests?\s+(?:to|on|for)\s+)?(/[\w{}./-]*[\w}])(?:\s+is\s+(?:called|received|requested))?\s*,?\s+(?:then\s+)?([a-z])', re.M)
PER_MESSAGE = re.compile(r'(^|(?<=[.!?\n]))(\s*)((?:Call|Invoke)\s[^.!?\n]*?(?:[.!?](?=\S)[^.!?\n]*?)*?)\s+for\s+(?:every|each)\s+'
                         r'(message|order|event|record|request|document|item)\s+(?:arriving\s+|received\s+)?(?:on|in|from)\s+'
                         r'((?:the\s+)?[^!?\n]+?)(?=[.!?]?\s*$|[.!?]\s)', re.M)


def _single_broker(text):
    from .ai_language import find_mentions, normalize
    systems = {mention.system for mention in find_mentions(normalize(text)[0])}
    brokers = systems & set(BROKER_NOUNS)
    return next(iter(brokers)) if len(brokers) == 1 and 'sqs' not in systems else None


def clarify(requirement: str) -> str:
    """Return the requirement with implied brokers, hosted routes and per-message calls stated plainly."""
    if '```' in requirement:
        return requirement
    text = HOSTED.sub(lambda m: f'{m[1]}{m[2]}Expose a REST API {m[3].upper()} {m[4]} endpoint. {m[5].upper()}', requirement)
    text = PER_MESSAGE.sub(lambda m: f'{m[1]}{m[2]}When a {m[4]} arrives on {m[5]}, {m[3][0].lower()}{m[3][1:]}', text)
    broker = _single_broker(text)
    if not broker:
        return text
    noun, label = BROKER_NOUNS[broker]

    def name_broker(match):
        stated, name = match[2], match[4]
        if stated and stated.lower() != noun:
            return match[0]
        if not stated and ('.' not in name or NOT_A_TOPIC.search(name)):
            return match[0]
        following = text[match.end():match.end() + 24]
        if re.match(r'\s+(?:topic|queue|table|folder|bucket|api|endpoint|server|system)\b', following, re.I):
            return match[0]
        return f'{match[1]}{label} {match[3]}{name}{match[3]}'
    return IMPLIED.sub(name_broker, text)


# ---------------------------------------------------------------------------
# Values stated in the text

NAMES = r'((?:[A-Za-z_][\w.]*)(?:\s*(?:,|and|,\s*and|&)\s*(?:the\s+)?[A-Za-z_][\w.]*)*)'
MASK_FIELDS = re.compile(rf'\b(?:mask|redact|obfuscate|anonymi[sz]e)\s+(?:the\s+)?{NAMES}\s*(?:fields?|columns?|values?)\b', re.I)
DEDUPE_KEY = re.compile(r'\bduplicates?\b[^.;]{0,40}?\b(?:by|on|using|based\s+on)\s+(?:the\s+)?([A-Za-z_][\w.]*)', re.I)
TIMEOUT = re.compile(r'\btime\s*-?out\s+(?:of|is|after|=)?\s*(\d+)\s*(seconds?|secs?|s|minutes?|mins?)\b', re.I)
DELETE_ROWS = re.compile(r'\b(?:delete|remove|purge)s?\s+(?!duplicat)[^.;]{0,60}?\bfrom\s+(?:the\s+)?[^.;]{0,30}?\b(?:table|database|postgres\w*|oracle|mysql|sql\s+server)\b', re.I)
UPSERT = re.compile(r'\bupsert\w*|\b(?:insert\s+or\s+update|update\s+or\s+insert|insert\s*/\s*update|merge\s+(?:them|it|into))\b', re.I)
UPDATE_ROWS = re.compile(r'\bupdates?\s+[^.;]{0,60}?\b(?:table|database|postgres\w*|oracle|mysql|sql\s+server)\b', re.I)
INSERT_ROWS = re.compile(r'\b(?:insert|load|save|store|write|add)\w*\b', re.I)


STATUS = re.compile(r'\b(?:status(?:\s+code)?|returns?|respond\s+with|reply\s+with|and|with)\s+(?:an?\s+)?(?:HTTP\s+)?([2-5]\d\d)\b'
                    r'(?!\s+(?:messages?|records?|rows?|items?|orders?|lines?|files?|seconds?|minutes?|days?|times?)\b)', re.I)


def reply_status(text: str) -> int | None:
    """The status of a successful reply. "Return 400 if it is missing" describes a failure, not the normal answer."""
    failure = None
    for match in STATUS.finditer(text):
        code = int(match[1])
        lead = match[0].split()[0].lower()
        if code < 400:
            return code
        before = re.split(r'[.;\n]', text[:match.start()])[-1]
        conditional = re.match(r'\s*,?\s*(?:[\w-]+\s+){0,3}?(?:if|when|unless|for|on)\b', text[match.end():], re.I) or re.search(
            r'\b(?:if|when|unless|otherwise|else|error|errors|fails?|failure|invalid|missing)\b', before, re.I)
        if not conditional and failure is None and lead not in ('and', 'with'):
            failure = code
    return failure


REJECTED = re.compile(r'\b(?:returns?|respond\s+with|reply\s+with|with)\s+(?:an?\s+)?(?:HTTP\s+)?(4\d\d)\s+(?:if|when|for|otherwise)\b(?![^.;]*\b(?:not\s+(?:exist|found)|unauthori[sz]ed)\b)', re.I)


def field_names(text):
    return [name for name in re.split(r'\s*(?:,|\band\b|&)\s*(?:the\s+)?', text.strip()) if re.fullmatch(r'[A-Za-z_][\w.]*', name)]


def _activities(project):
    return [(task, item) for task in project.get('tasks') or [] for item in task.get('activities') or []]


def _rename(project, old, new):
    """Rename a generated activity everywhere it is referenced."""
    if any(item.get('id') == new for _, item in _activities(project)):
        return
    changed = json.loads(re.sub(rf'(?<![\w-]){re.escape(old)}(?![\w-])', new, json.dumps(project)))
    project.clear()
    project.update(changed)


def _unwrap_results(project):
    """Masking and duplicate checks return a report around the message: pass on the message itself."""
    for task in project.get('tasks') or []:
        wrapped = {item['id'] for item in task.get('activities') or [] if (item.get('config') or {}).get('operation') in ('data_mask', 'deduplicate')}
        for item in task.get('activities') or []:
            bindings = (item.get('config') or {}).get('inputMappings')
            for field, value in (bindings or {}).items() if item.get('type') == 'end' and isinstance(bindings, dict) else ():
                if match := re.fullmatch(r'\$\{(?:activities\.)?([\w-]+)(?:\.output)?\}', str(value)):
                    if match[1] in wrapped:
                        bindings[field] = value[:-1] + '.payload}'


def fill_steps(project: dict, requirement: str) -> list[str]:
    """Configure generated steps from the values the requirement states. Existing settings stay."""
    decisions = []
    _unwrap_results(project)
    for _, item in _activities(project):
        config, operation = item.setdefault('config', {}), (item.get('config') or {}).get('operation')
        if operation == 'data_mask' and not config.get('maskPaths') and not config.get('detectors'):
            names = [name for match in MASK_FIELDS.finditer(requirement) for name in field_names(match[1])]
            if names:
                config['maskPaths'] = '\n'.join(dict.fromkeys(names))
                decisions.append('Mask Sensitive Data masks ' + ', '.join(dict.fromkeys(names)) + '.')
        if operation == 'deduplicate' and not config.get('messageKey') and 'messageKey' not in (config.get('inputMappings') or {}):
            if match := DEDUPE_KEY.search(requirement):
                config['messageKey'] = '${input.request.' + match[1] + '}'
                decisions.append(f'Deduplicate Message recognises a repeated message by {match[1]}.')
        if (item.get('type'), operation) in (('http', 'request'), ('rest', 'invoke')) and not config.get('timeout'):
            if match := TIMEOUT.search(requirement):
                config['timeout'] = int(match[1]) * (60 if match[2].lower().startswith('m') else 1)
                decisions.append(f'{item["name"]} times out after {config["timeout"]} seconds.')
    listeners = [item for _, item in _activities(project) if (item.get('config') or {}).get('operation') in ('listen', 'receiver')]
    if len(listeners) == 1 and str(listeners[0]['config'].get('method') or '').upper() == 'GET' \
            and not re.search(r'\b(?:post|put|patch|create|update|submit|send)\w*\b', requirement, re.I):
        for _, item in _activities(project):  # a read-only API reads from the service behind it
            if (item.get('type'), item['config'].get('operation')) in (('http', 'request'), ('rest', 'invoke')) and item['config'].get('method') == 'POST':
                item['config']['method'] = 'GET'
        for task in project.get('tasks') or []:  # its reply is what that service returned, not the empty request
            if listeners[0] in (task.get('activities') or []):
                for item in task['activities']:
                    bindings = item['config'].get('inputMappings') or {}
                    if item.get('type') == 'http_response' and bindings.get('body') in (f'${{{listeners[0]["id"]}.body}}', '${last.body}') \
                            and any(a['id'] == 'Call-Main' for a in task['activities']):
                        bindings['body'] = '${activities.Call-Main.output.value}'
    if (stated := REJECTED.search(requirement)):
        for _, item in _activities(project):
            if item.get('id') == 'validation-failed' and item.get('type') == 'http_response' and item['config'].get('statusCode') != int(stated[1]):
                item['config']['statusCode'] = int(stated[1])
                decisions.append(f'Requests that fail validation are answered with HTTP {stated[1]}.')
    writers = [item for _, item in _activities(project) if item.get('type') == 'jdbc' and item['config'].get('operation') == 'insert']
    if len(writers) == 1 and not writers[0]['config'].get('sql'):
        action = None
        if DELETE_ROWS.search(requirement) and not INSERT_ROWS.search(requirement):
            action = 'delete'
        elif not UPSERT.search(requirement) and UPDATE_ROWS.search(requirement) and not INSERT_ROWS.search(requirement):
            action = 'update'
        if action:
            old = writers[0]['id']
            writers[0]['config']['operation'] = action
            _rename(project, old, old.replace('Create', action.title()))
            decisions.append(f'The database step uses JDBC {action.title()}, as the requirement asks.')
    return decisions


# ---------------------------------------------------------------------------
# What the draft does not contain

def _has(project, *operations):
    return any((item.get('config') or {}).get('operation') in operations for _, item in _activities(project))


def _config_text(project):
    return json.dumps([item.get('config') for _, item in _activities(project)])


def _sql(project, pattern):
    return any(re.search(pattern, str((item.get('config') or {}).get('sql') or ''), re.I) for _, item in _activities(project))


def _loops(project):
    return any(task.get('groups') for task in project.get('tasks') or [])


def _mapped(project):
    def fields(config):  # a draft Transform that only copies the whole document maps nothing yet
        return [row for row in config.get('mappings') or [] if isinstance(row, dict) and row.get('target') not in ('', 'document')]
    return any(item.get('type') == 'mapper' and (fields(item['config']) or item['config'].get('template') or item['config'].get('script'))
               for _, item in _activities(project))


def _methods(requirement):
    return {name.upper() for name in re.findall(r'\b(GET|POST|PUT|PATCH|DELETE)\b', requirement)}


# (pattern in the requirement, test that the draft contains it, what to do instead)
CHECKS = (
    (r'\b(?:batch(?:es)?\s+of\s+\d+|group\s+(?:every\s+)?\d+\s+\w+|\d+\s+\w+\s+(?:in|into)\s+(?:one|a|each)\s+batch)\b',
     lambda p, r: _has(p, 'aggregate_messages', 'split_records') or _loops(p),
     'Add Aggregate Messages before Publication and set how many messages make one batch.'),
    (r'\bsort(?:ed|ing)?\s+(?:\w+\s+){0,3}by\b|\border(?:ed)?\s+by\b', lambda p, r: _has(p, 'query_records') or _sql(p, 'order by'),
     'Add Query Records in Transformation and set Sort by.'),
    (r'\bkeep\s+only\s+(?:the\s+)?(?:records?|rows?|items?|lines?|entries)\b', lambda p, r: _has(p, 'query_records'),
     'The draft checks the file as a whole. To keep only the matching records, add Query Records in Transformation and set Filter.'),
    (r'\b(?:insert\s+or\s+update|update\s+or\s+insert|upsert\w*)\b',
     lambda p, r: _sql(p, r'on conflict|merge\s+into|on duplicate key') or not any(i.get('type') == 'jdbc' for _, i in _activities(p)),
     'Write an insert-or-update statement in the database step, such as INSERT … ON CONFLICT in PostgreSQL or MERGE in Oracle and SQL Server.'),
    (r'\bmove\s+(?:the\s+|each\s+|processed\s+)?files?\s+to\b|\barchive\s+(?:the\s+|each\s+|processed\s+)?files?\b',
     lambda p, r: _has(p, 'rename', 'move'), 'Add a Rename or Move File step after Call-Main, so the file moves only when processing succeeds.'),
    (r'\b(?:create|generate|produce|build)\s+(?:an?\s+)?(?:csv|excel)\b|\bas\s+(?:an?\s+)?csv\b',
     lambda p, r: any(i.get('type') in ('csv', 'flat', 'excel', 'parse_data') for _, i in _activities(p)) or 'csv' in _config_text(p).lower(),
     'Add Render Data (or Write Excel Workbook) in Transformation to create the file content.'),
    (r'\bin\s+parallel\b|\bconcurrently\b|\bat\s+the\s+same\s+time\b',
     lambda p, r: any(g.get('type') == 'parallel' for t in p.get('tasks') or [] for g in t.get('groups') or []),
     'Add the calls as separate branches in Enrichment and join them before the next step.'),
    (r'\b(?:calculate|compute|sum|multipl\w+|times|add\s+\d+\s*%)\b(?!\s+(?:a\s+|the\s+)?(?:hash|checksum|digest))',
     lambda p, r: _mapped(p), 'Add the calculation in the Transformation step, for example ${input.quantity} * ${input.unitPrice}.'),
    (r'\b(?:change|convert|format|reformat)\s+(?:the\s+)?\w*(?:date|time)\w*\s+(?:from|to|as)\b|\bto\s+(?:upper|lower)\s*-?case\b',
     lambda p, r: _mapped(p), 'Map these fields in the Transformation step with a date or text function.'),
    (r'\b(?:choose|pick|select|return)\s+the\s+(?:lowest|highest|cheapest|best|first|latest)\b',
     lambda p, r: _has(p, 'query_records') or _mapped(p), 'Add Query Records (sort and limit 1), or a mapping that compares the values.'),
    (r'\bpaginat\w*|\bpaged\b|\ball\s+pages\b|\bnext\s+page\b',
     lambda p, r: _loops(p) or 'pagination' in _config_text(p).lower(), 'Set up pagination on the REST call, or repeat it in a loop until no page is left.'),
    (r'\breturns?\s+(?:http\s+)?404\b|\b404\s+(?:when|if)\b', lambda p, r: re.search(r'"statusCode": "?404', _config_text(p)),
     'Add a Send Response step with status 404 for the not-found result.'),
    (r'\breturns?\s+(?:http\s+)?50[0-9]\b', lambda p, r: re.search(r'"statusCode": "?50\d', _config_text(p)),
     'Add a Send Response step with this status after Catch-Router-Fault.'),
    (r'\b(?:duplicates?|de-?dup\w*)\b', lambda p, r: _has(p, 'deduplicate') or 'duplicate' in _config_text(p).lower(),
     'Add Deduplicate Message with the field that identifies a message.'),
    (r'\b(?:mask|redact|obfuscat|anonymi[sz])\w*\b', lambda p, r: _has(p, 'data_mask'), 'Add Mask Sensitive Data before Publication.'),
    (r'\bencrypt\w*\b', lambda p, r: _has(p, 'encrypt_payload') or 'encrypt' in _config_text(p).lower(), 'Add Encrypt Payload before Publication.'),
)


def unbuilt(project: dict, requirement: str) -> list[dict]:
    """Instructions in the requirement that the draft does not carry out, with the step that would."""
    text = re.sub(r'```.*?```', ' ', requirement or '', flags=re.S)
    rows = []
    for pattern, built, advice in CHECKS:
        match = re.search(pattern, text, re.I)
        if not match or built(project, text):
            continue
        rows.append({'text': _clause(text, match), 'action': advice})
    sends = len(re.findall(rf'(?:^|[,;.]\s*)(?:and\s+|or\s+)?(?:if|when)\s[^,;.]*?(?:,\s*)?(?:then\s+)?\b{SEND}\s+(?:it\s+|them\s+)?to\b', text, re.I))
    if sends and re.search(r'\b(?:otherwise|else)\b', text, re.I):
        wired = sum(edge.get('type') == 'success_condition' for task in project.get('tasks') or [] if task.get('name') == 'Publication'
                    for edge in task.get('transitions') or [])
        if wired < sends:
            rows.append({'text': f'{sends} conditional destinations', 'action': 'Add one publisher per destination in Publication, with a condition '
                         'on each transition. Put the If … send to …, otherwise send to … sentence on its own line to have it built.'})
    for task in project.get('tasks') or []:
        tested = {edge.get('source') for edge in task.get('transitions') or [] if edge.get('condition')}
        for item in task.get('activities') or []:
            operation = (item.get('config') or {}).get('operation')
            if operation == 'deduplicate' and item['id'] not in tested:
                rows.append({'text': 'Skip messages that were already processed', 'action': f'{item["name"]} recognises repeats but the flow still continues. '
                             'Add a transition with the condition duplicate = true that ends the flow. For queue or topic targets, write '
                             '“Prevent duplicates by <field> for 7 days.” on its own line and AI Build does it for you.'})
            if operation == 'aggregate_messages' and item['id'] not in tested:
                rows.append({'text': 'Continue only with a full batch', 'action': f'Set the batch size and message keys in {item["name"]}, then continue '
                             'only when it reports a complete batch.'})
    placeholders = {name for _, item in _activities(project) if (item.get('config') or {}).get('operation') in ('listen', 'receiver')
                    for name in re.findall(r'\{(\w+)\}', str(item['config'].get('path') or ''))}
    if placeholders and not any(f'pathParameters.{name}' in _config_text(project) for name in placeholders):
        names = ', '.join(sorted(placeholders))
        rows.append({'text': f'Use {names} from the request address', 'action': f'The listener returns it as pathParameters.{sorted(placeholders)[0]}. '
                     'Map it to the step that needs it, such as the SQL parameter or the URL of the next call.'})
    methods = _methods(text)
    if len(methods) > 1 and re.search(r'\b(?:rest\s+)?api\b', text, re.I):
        served = {str((item.get('config') or {}).get('method') or '').upper() for _, item in _activities(project)
                  if item.get('type') in ('http_listener', 'rest') and (item.get('config') or {}).get('operation') in ('listen', 'receiver')}
        if missing := sorted(methods - served):
            rows.append({'text': 'API operations ' + ', '.join(missing),
                         'action': 'This draft handles one operation. Describe each of the others in its own AI Build request and use Add Tasks.'})
    return rows


def _clause(text, match):
    """The part of the sentence that holds the instruction, short enough to show in a list."""
    start = max((m.end() for m in re.finditer(r'[;,\n]\s*|[.!?]\s+', text[:match.start()])), default=0)
    end = re.search(r'[;,\n]|[.!?](?:\s|$)', text[match.end():])
    clause = ' '.join(text[start:match.end() + (end.start() if end else len(text))].split())
    clause = re.sub(r'^(?:and|then|also|but|or)\s+', '', clause, flags=re.I)
    return clause if len(clause) <= 140 else clause[:137].rstrip() + '…'


def complete(proposal: dict, requirement: str) -> dict:
    """Apply stated values and record what is still missing from the draft."""
    from .ai_redaction import redact
    project = proposal.get('project') or {}
    decisions = fill_steps(project, requirement)
    if decisions:
        proposal.setdefault('planningDecisions', []).extend(decisions)
    if rows := unbuilt(project, requirement):
        proposal['unbuilt'] = [{'text': redact(row['text']), 'action': row['action']} for row in rows]
    return proposal
